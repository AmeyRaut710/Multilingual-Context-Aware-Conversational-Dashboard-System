export type VoiceLanguageCode = 'auto' | 'en-IN' | 'en-US' | 'hi-IN' | 'mr-IN';
export type SpeechEngineMode = 'browser' | 'whisper';

export interface AudioCaptureMeta {
  durationMs: number;
  micStartTs: number;
  recordingEndTs: number;
  trimmed: boolean;
}

export interface SpeechRecognitionResultHandler {
  onListeningStart?: () => void;
  onElapsedTick?: (elapsedMs: number) => void;
  onResult: (transcript: string, isFinal: boolean, meta?: { micStartTs: number; recognitionEndTs: number }) => void;
  onAudioCaptured?: (audioBlob: Blob, filename: string, meta?: AudioCaptureMeta) => void;
  onError: (error: string, code?: string) => void;
  onEnd: () => void;
  onAudioLevel?: (level: number) => void;
}

export interface SpeechDiagnostics {
  isSecureContext: boolean;
  mediaDevicesSupported: boolean;
  mediaRecorderSupported: boolean;
  webSpeechSupported: boolean;
  ttsSupported: boolean;
}

export class SpeechService {
  private recognition: any = null;
  private isListening: boolean = false;
  private activeEngine: SpeechEngineMode = 'browser';
  private mediaRecorder: MediaRecorder | null = null;
  private mediaStream: MediaStream | null = null;
  private audioChunks: Blob[] = [];
  private audioContext: AudioContext | null = null;
  private levelRafId: number | null = null;
  private elapsedTimerId: number | null = null;
  private silenceWatchTimerId: number | null = null;
  private maxRecordTimerId: number | null = null;
  private peakAudioLevel: number = 0;
  private recordingStartMs: number = 0;
  private latestTranscript: string = '';
  private emittedFinal: boolean = false;
  private manualStop: boolean = false;
  private hadError: boolean = false;
  private lastFinalIndex: number = -1;
  private speechDetected: boolean = false;
  private firstSpeechOffsetMs: number = 0;
  private lastSpeechOffsetMs: number = 0;

  private getSpeechRecognitionConstructor(): any {
    if (typeof window === 'undefined') return null;
    return (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition || null;
  }

  public isWebSpeechSupported(): boolean {
    return !!this.getSpeechRecognitionConstructor();
  }

  public isMediaRecorderSupported(): boolean {
    return (
      typeof navigator !== 'undefined' &&
      !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia) &&
      typeof MediaRecorder !== 'undefined'
    );
  }

  public isSupported(): boolean {
    return this.isWebSpeechSupported() || this.isMediaRecorderSupported();
  }

  public getDiagnostics(): SpeechDiagnostics {
    return {
      isSecureContext: typeof window !== 'undefined' ? Boolean(window.isSecureContext) : false,
      mediaDevicesSupported:
        typeof navigator !== 'undefined' && Boolean(navigator.mediaDevices?.getUserMedia),
      mediaRecorderSupported: this.isMediaRecorderSupported(),
      webSpeechSupported: this.isWebSpeechSupported(),
      ttsSupported: this.isTTSSupported(),
    };
  }

  public getIsListening(): boolean {
    return this.isListening;
  }

  private mapMicPermissionError(err: any): { message: string; code: string } {
    const name = err?.name || '';
    if (name === 'NotAllowedError' || name === 'PermissionDeniedError' || name === 'SecurityError') {
      return {
        code: 'permission-denied',
        message:
          'Microphone permission denied. Please allow microphone access in your browser site settings and try again.',
      };
    }
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
      return {
        code: 'no-microphone',
        message:
          'No microphone device was detected. Please connect a microphone or check your system audio input settings.',
      };
    }
    if (name === 'NotReadableError' || name === 'TrackStartError') {
      return {
        code: 'mic-busy',
        message: 'Your microphone is busy or locked by another application.',
      };
    }
    if (name === 'AbortError') {
      return {
        code: 'mic-aborted',
        message: 'Microphone initialization was interrupted. Please try again.',
      };
    }
    return {
      code: 'mic-error',
      message: err?.message || 'Unable to access microphone.',
    };
  }

  private async checkWebSpeechEnvironment(): Promise<{ ok: boolean; error?: string; code?: string }> {
    if (typeof window !== 'undefined' && !window.isSecureContext) {
      return {
        ok: false,
        code: 'insecure-context',
        error:
          'Microphone access requires a secure context (HTTPS, http://localhost, or http://127.0.0.1).',
      };
    }

    if (typeof navigator !== 'undefined' && navigator.mediaDevices?.enumerateDevices) {
      try {
        const devices = await navigator.mediaDevices.enumerateDevices();
        const audioInputs = devices.filter((d) => d.kind === 'audioinput');
        if (devices.length > 0 && audioInputs.length === 0) {
          return {
            ok: false,
            code: 'no-microphone',
            error: 'No microphone was detected on this device. Please connect a microphone.',
          };
        }
      } catch {
        // Proceed and let SpeechRecognition handle permission prompt
      }
    }

    return { ok: true };
  }

  public async startListening(
    lang: VoiceLanguageCode,
    engine: SpeechEngineMode,
    handlers: SpeechRecognitionResultHandler
  ): Promise<boolean> {
    if (this.isListening) {
      this.stopListening();
    }

    this.manualStop = false;
    this.hadError = false;
    this.latestTranscript = '';
    this.emittedFinal = false;

    if (engine === 'browser') {
      if (!this.isWebSpeechSupported()) {
        if (this.isMediaRecorderSupported()) {
          return this.startMediaRecording(handlers);
        }
        handlers.onError(
          'Browser Speech Recognition is not supported in this browser. Use Chrome/Edge or switch to Offline Whisper.',
          'unsupported'
        );
        return false;
      }
      return this.startBrowserWebSpeech(lang, handlers);
    }

    if (this.isMediaRecorderSupported()) {
      return this.startMediaRecording(handlers);
    }

    handlers.onError(
      'Audio recording (MediaRecorder) is not supported in this browser.',
      'unsupported'
    );
    return false;
  }

  private clearTimers() {
    if (this.elapsedTimerId !== null) {
      window.clearInterval(this.elapsedTimerId);
      this.elapsedTimerId = null;
    }
    if (this.silenceWatchTimerId !== null) {
      window.clearTimeout(this.silenceWatchTimerId);
      this.silenceWatchTimerId = null;
    }
    if (this.maxRecordTimerId !== null) {
      window.clearTimeout(this.maxRecordTimerId);
      this.maxRecordTimerId = null;
    }
  }

  private startElapsedClock(onTick?: (elapsedMs: number) => void) {
    this.recordingStartMs = Date.now();
    onTick?.(0);
    if (this.elapsedTimerId !== null) {
      window.clearInterval(this.elapsedTimerId);
    }
    this.elapsedTimerId = window.setInterval(() => {
      if (this.isListening) {
        onTick?.(Date.now() - this.recordingStartMs);
      }
    }, 100);
  }

  private async startBrowserWebSpeech(
    lang: VoiceLanguageCode,
    handlers: SpeechRecognitionResultHandler
  ): Promise<boolean> {
    const SpeechRecognition = this.getSpeechRecognitionConstructor();
    if (!SpeechRecognition) {
      handlers.onError('Browser Speech Recognition is unavailable.', 'unsupported');
      return false;
    }

    const envCheck = await this.checkWebSpeechEnvironment();
    if (!envCheck.ok) {
      handlers.onError(envCheck.error || 'Microphone access unavailable.', envCheck.code);
      return false;
    }

    try {
      const recognition = new SpeechRecognition();
      // Single-utterance capture stops automatically on natural speech pause without stuck loops
      recognition.continuous = false;
      recognition.interimResults = true;
      recognition.maxAlternatives = 1;
      recognition.lang = lang === 'auto' ? 'en-IN' : lang;

      this.recognition = recognition;
      this.activeEngine = 'browser';
      this.isListening = false;
      this.lastFinalIndex = -1;
      this.speechDetected = false;

      recognition.onstart = () => {
        this.isListening = true;
        this.startElapsedClock(handlers.onElapsedTick);
        handlers.onListeningStart?.();

        // Guard against hanging forever if no speech arrives
        this.silenceWatchTimerId = window.setTimeout(() => {
          if (this.isListening && !this.speechDetected && !this.emittedFinal) {
            this.hadError = true;
            this.isListening = false;
            this.clearTimers();
            try {
              recognition.stop();
            } catch {
              // ignore
            }
            handlers.onError('No speech was detected. Click Mic and speak clearly.', 'no-speech');
            handlers.onEnd();
          }
        }, 7000);
      };

      recognition.onresult = (event: any) => {
        this.speechDetected = true;
        if (this.silenceWatchTimerId !== null) {
          window.clearTimeout(this.silenceWatchTimerId);
          this.silenceWatchTimerId = null;
        }
        let interimTranscript = '';
        let newFinalTranscript = '';

        for (let i = 0; i < event.results.length; ++i) {
          const piece = event.results[i][0]?.transcript || '';
          if (event.results[i].isFinal) {
            if (i > this.lastFinalIndex) {
              newFinalTranscript += (newFinalTranscript ? ' ' : '') + piece;
              this.lastFinalIndex = i;
            }
          } else {
            interimTranscript += piece;
          }
        }

        const nowTs = Date.now();
        if (newFinalTranscript.trim()) {
          this.emittedFinal = true;
          this.latestTranscript = '';
          this.clearTimers();
          this.isListening = false;
          try {
            recognition.stop();
          } catch {
            // ignore
          }
          handlers.onResult(newFinalTranscript.trim(), true, {
            micStartTs: this.recordingStartMs,
            recognitionEndTs: nowTs,
          });
        } else if (interimTranscript.trim()) {
          this.latestTranscript = interimTranscript.trim();
          handlers.onResult(interimTranscript.trim(), false);
        }
      };

      recognition.onnomatch = () => {
        this.isListening = false;
        this.clearTimers();
        handlers.onError('Speech was unclear. Please speak again.', 'no-speech');
        handlers.onEnd();
      };

      recognition.onerror = (event: any) => {
        const errCode = event?.error || 'unknown';
        if (errCode === 'aborted' && (this.manualStop || this.emittedFinal)) {
          return;
        }

        this.isListening = false;
        this.hadError = true;
        this.clearTimers();

        let friendly = `Speech recognition error (${errCode}).`;
        if (errCode === 'no-speech') {
          friendly = 'No speech detected before timeout. Click Mic and speak clearly.';
        } else if (errCode === 'not-allowed' || errCode === 'service-not-allowed') {
          friendly = 'Microphone permission denied. Please allow microphone access in browser settings.';
        } else if (errCode === 'audio-capture') {
          friendly = 'No microphone detected or audio capture failed.';
        } else if (errCode === 'network') {
          friendly =
            'Browser Web Speech service could not reach the network. Switch to Offline Whisper or check connectivity.';
        } else if (errCode === 'language-not-supported') {
          friendly = `Selected speech language (${recognition.lang}) is not supported by this browser.`;
        }

        handlers.onError(friendly, errCode);
        handlers.onEnd();
      };

      recognition.onend = () => {
        this.clearTimers();
        const wasListening = this.isListening;
        this.isListening = false;
        // Promote any pending interim speech cleanly on manual/natural end
        if (!this.emittedFinal && this.latestTranscript.trim() && !this.hadError) {
          const pending = this.latestTranscript.trim();
          this.latestTranscript = '';
          this.emittedFinal = true;
          handlers.onResult(pending, true, {
            micStartTs: this.recordingStartMs,
            recognitionEndTs: Date.now(),
          });
        } else if (wasListening && !this.emittedFinal && !this.hadError && !this.manualStop) {
          handlers.onError('No speech detected. Click Mic and try again.', 'no-speech');
        }
        handlers.onEnd();
      };

      recognition.start();
      return true;
    } catch (err: any) {
      this.isListening = false;
      this.clearTimers();
      handlers.onError(err?.message || 'Failed to start browser speech recognition.', 'start-failed');
      return false;
    }
  }

  private async encodeBlobToWav16k(
    blob: Blob,
    trimStartSec?: number,
    trimEndSec?: number
  ): Promise<{ wavBlob: Blob; trimmed: boolean } | null> {
    if (typeof window === 'undefined') return null;
    const AudioCtx = (window as any).AudioContext || (window as any).webkitAudioContext;
    const OfflineCtx =
      (window as any).OfflineAudioContext || (window as any).webkitOfflineAudioContext;
    if (!AudioCtx || !OfflineCtx) return null;

    let decodeCtx: AudioContext | null = null;
    try {
      const arrayBuf = await blob.arrayBuffer();
      decodeCtx = new AudioCtx();
      const decoded: AudioBuffer = await decodeCtx!.decodeAudioData(arrayBuf);
      const startSec =
        trimStartSec !== undefined && trimStartSec >= 0 && trimStartSec < decoded.duration - 0.25
          ? trimStartSec
          : 0;
      const endSec =
        trimEndSec !== undefined && trimEndSec > startSec + 0.25 && trimEndSec <= decoded.duration
          ? trimEndSec
          : decoded.duration;
      const trimmed = startSec > 0.05 || endSec < decoded.duration - 0.1;
      const activeDuration = Math.max(0.25, endSec - startSec);
      const targetSampleRate = 16000;
      const frameCount = Math.max(1, Math.ceil(activeDuration * targetSampleRate));
      const offline = new OfflineCtx(1, frameCount, targetSampleRate);
      const src = offline.createBufferSource();
      src.buffer = decoded;
      src.connect(offline.destination);
      src.start(0, startSec, activeDuration);
      const rendered: AudioBuffer = await offline.startRendering();
      const channelData = rendered.getChannelData(0);

      // Build 16-bit PCM RIFF WAV
      const dataLen = channelData.length * 2;
      const buffer = new ArrayBuffer(44 + dataLen);
      const view = new DataView(buffer);

      const writeStr = (offset: number, s: string) => {
        for (let i = 0; i < s.length; i++) {
          view.setUint8(offset + i, s.charCodeAt(i));
        }
      };

      writeStr(0, 'RIFF');
      view.setUint32(4, 36 + dataLen, true);
      writeStr(8, 'WAVE');
      writeStr(12, 'fmt ');
      view.setUint32(16, 16, true);
      view.setUint16(20, 1, true);
      view.setUint16(22, 1, true);
      view.setUint32(24, targetSampleRate, true);
      view.setUint32(28, targetSampleRate * 2, true);
      view.setUint16(32, 2, true);
      view.setUint16(34, 16, true);
      writeStr(36, 'data');
      view.setUint32(40, dataLen, true);

      let offset = 44;
      for (let i = 0; i < channelData.length; i++) {
        const clamped = Math.max(-1, Math.min(1, channelData[i]));
        view.setInt16(offset, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
        offset += 2;
      }

      return { wavBlob: new Blob([buffer], { type: 'audio/wav' }), trimmed };
    } catch {
      return null;
    } finally {
      if (decodeCtx) {
        decodeCtx.close().catch(() => {});
      }
    }
  }

  private async startMediaRecording(handlers: SpeechRecognitionResultHandler): Promise<boolean> {
    if (typeof window !== 'undefined' && !window.isSecureContext) {
      handlers.onError(
        'Microphone access requires HTTPS, http://localhost, or http://127.0.0.1.',
        'insecure-context'
      );
      return false;
    }

    if (!this.isMediaRecorderSupported()) {
      handlers.onError('Audio recording is not supported in this browser.', 'unsupported');
      return false;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      this.mediaStream = stream;
      this.audioChunks = [];
      this.peakAudioLevel = 0;
      this.speechDetected = false;
      this.firstSpeechOffsetMs = 0;
      this.lastSpeechOffsetMs = 0;
      this.activeEngine = 'whisper';

      const preferredTypes = [
        'audio/webm;codecs=opus',
        'audio/webm',
        'audio/ogg;codecs=opus',
        'audio/mp4',
      ];
      const mimeType = preferredTypes.find((t) => MediaRecorder.isTypeSupported(t)) || '';
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      this.mediaRecorder = recorder;

      recorder.ondataavailable = (event: BlobEvent) => {
        if (event.data && event.data.size > 0) {
          this.audioChunks.push(event.data);
        }
      };

      recorder.onerror = () => {
        this.clearTimers();
        this.cleanupMedia();
        this.isListening = false;
        handlers.onError('Audio recording failed. Check microphone permissions.', 'recording-error');
        handlers.onEnd();
      };

      recorder.onstop = async () => {
        const recordingEndTs = Date.now();
        const elapsedMs = recordingEndTs - this.recordingStartMs;
        const peak = this.peakAudioLevel;
        const hadAnalyser = this.audioContext !== null;
        const sawSpeech = this.speechDetected;
        const firstSpeechMs = this.firstSpeechOffsetMs;
        const lastSpeechMs = this.lastSpeechOffsetMs;
        const recordedMime = recorder.mimeType || mimeType || 'audio/webm';
        const fallbackExt = recordedMime.includes('ogg')
          ? 'ogg'
          : recordedMime.includes('mp4')
          ? 'm4a'
          : 'webm';
        const rawBlob = new Blob(this.audioChunks, { type: recordedMime });

        this.clearTimers();
        this.cleanupMedia();
        this.isListening = false;

        if (elapsedMs < 300 || rawBlob.size < 200) {
          handlers.onError(
            'Recording was too short (silence). Speak clearly or hold recording slightly longer.',
            'no-speech'
          );
          handlers.onEnd();
          return;
        }

        if (hadAnalyser && !sawSpeech && peak < 0.008) {
          handlers.onError(
            'No speech audio detected (silence or muted microphone).',
            'no-speech'
          );
          handlers.onEnd();
          return;
        }

        // Trim leading/trailing silence before encoding 16 kHz mono WAV for fast Whisper inference
        const trimStartSec = sawSpeech ? Math.max(0, (firstSpeechMs - 200) / 1000) : undefined;
        const trimEndSec = sawSpeech ? (lastSpeechMs + 250) / 1000 : undefined;
        const encoded = await this.encodeBlobToWav16k(rawBlob, trimStartSec, trimEndSec);
        if (handlers.onAudioCaptured) {
          const captureMeta: AudioCaptureMeta = {
            durationMs: elapsedMs,
            micStartTs: this.recordingStartMs,
            recordingEndTs,
            trimmed: Boolean(encoded?.trimmed),
          };
          if (encoded?.wavBlob) {
            handlers.onAudioCaptured(encoded.wavBlob, 'voice_command.wav', captureMeta);
          } else {
            handlers.onAudioCaptured(rawBlob, `voice_command.${fallbackExt}`, captureMeta);
          }
        }
        handlers.onEnd();
      };

      this.isListening = true;
      this.startElapsedClock(handlers.onElapsedTick);
      handlers.onListeningStart?.();
      recorder.start(200);

      // Safety cap (18s) prevents runaway memory buffering
      this.maxRecordTimerId = window.setTimeout(() => {
        if (this.isListening && this.mediaRecorder && this.mediaRecorder.state !== 'inactive') {
          this.stopListening();
        }
      }, 18000);

      // Live RMS Voice Activity Detection (VAD) + auto-stop after 1.15s trailing silence
      try {
        const AudioCtx = (window as any).AudioContext || (window as any).webkitAudioContext;
        if (AudioCtx) {
          this.audioContext = new AudioCtx();
          const source = this.audioContext.createMediaStreamSource(stream);
          const analyser = this.audioContext.createAnalyser();
          analyser.fftSize = 512;
          source.connect(analyser);

          const buffer = new Uint8Array(analyser.fftSize);
          let noiseSamplesSum = 0;
          let noiseSamplesCount = 0;
          let noiseFloor = 0.008;

          const updateLevel = () => {
            if (!this.isListening) return;
            analyser.getByteTimeDomainData(buffer);
            let sumSq = 0;
            for (let i = 0; i < buffer.length; i++) {
              const norm = (buffer[i] - 128) / 128;
              sumSq += norm * norm;
            }
            const rms = Math.sqrt(sumSq / buffer.length);
            const offsetMs = Date.now() - this.recordingStartMs;

            // Calibrate ambient noise floor over first 250ms
            if (offsetMs < 250) {
              noiseSamplesSum += rms;
              noiseSamplesCount += 1;
              noiseFloor = Math.max(0.006, noiseSamplesSum / noiseSamplesCount);
            }

            if (rms > this.peakAudioLevel) {
              this.peakAudioLevel = rms;
            }
            handlers.onAudioLevel?.(Math.min(1, rms * 5));

            const speechThreshold = Math.max(0.015, noiseFloor * 2.4);
            if (rms >= speechThreshold && offsetMs >= 150) {
              if (!this.speechDetected) {
                this.speechDetected = true;
                this.firstSpeechOffsetMs = offsetMs;
              }
              this.lastSpeechOffsetMs = offsetMs;
            } else if (this.speechDetected && offsetMs - this.lastSpeechOffsetMs >= 1150) {
              // Auto-stop shortly after user finishes speaking
              this.stopListening();
              return;
            } else if (!this.speechDetected && offsetMs >= 6000) {
              // Auto-stop if user stays silent for 6 seconds
              this.stopListening();
              return;
            }

            this.levelRafId = requestAnimationFrame(updateLevel);
          };
          this.levelRafId = requestAnimationFrame(updateLevel);
        }
      } catch {
        // Fallback manual stop still works even without AnalyserNode
      }

      return true;
    } catch (err: any) {
      this.clearTimers();
      this.cleanupMedia();
      this.isListening = false;
      const mapped = this.mapMicPermissionError(err);
      handlers.onError(mapped.message, mapped.code);
      return false;
    }
  }

  private cleanupMedia() {
    if (this.levelRafId !== null) {
      cancelAnimationFrame(this.levelRafId);
      this.levelRafId = null;
    }
    if (this.audioContext) {
      this.audioContext.close().catch(() => {});
      this.audioContext = null;
    }
    if (this.mediaStream) {
      this.mediaStream.getTracks().forEach((track) => track.stop());
      this.mediaStream = null;
    }
    this.mediaRecorder = null;
  }

  public stopListening() {
    this.manualStop = true;
    this.clearTimers();
    if (this.activeEngine === 'browser' && this.recognition) {
      this.isListening = false;
      try {
        this.recognition.stop();
      } catch {
        // ignore
      }
      return;
    }

    if (this.activeEngine === 'whisper' && this.mediaRecorder && this.mediaRecorder.state !== 'inactive') {
      try {
        this.mediaRecorder.stop();
      } catch {
        this.cleanupMedia();
        this.isListening = false;
      }
    }
  }

  // ---- Optional Text-to-Speech (TTS) Confirmation ----

  public isTTSSupported(): boolean {
    return typeof window !== 'undefined' && 'speechSynthesis' in window;
  }

  public stopSpeaking() {
    if (this.isTTSSupported()) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
    }
  }

  public speakConfirmation(text: string, detectedLanguage?: string, enabled: boolean = true) {
    if (!enabled || !text || !this.isTTSSupported()) return;

    const clean = text.trim();
    if (!clean) return;
    const spoken = clean.length > 160 ? `${clean.slice(0, 157)}...` : clean;

    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(spoken);

      const langLower = (detectedLanguage || 'English').toLowerCase();
      const hasDevanagari = /[\u0900-\u097F]/.test(spoken);
      let targetLocale = 'en-IN';
      if (hasDevanagari) {
        if (langLower === 'marathi' || langLower === 'marathi-english') {
          targetLocale = 'mr-IN';
        } else {
          targetLocale = 'hi-IN';
        }
      }

      utterance.lang = targetLocale;
      utterance.rate = 1.02;
      utterance.pitch = 1.0;

      const voices = window.speechSynthesis.getVoices();
      if (voices.length > 0) {
        const exact = voices.find((v) => v.lang.toLowerCase() === targetLocale.toLowerCase());
        const prefix = voices.find((v) =>
          v.lang.toLowerCase().startsWith(targetLocale.split('-')[0].toLowerCase())
        );
        const fallbackEn = voices.find((v) => v.lang.toLowerCase().startsWith('en'));
        if (exact) utterance.voice = exact;
        else if (prefix) utterance.voice = prefix;
        else if (fallbackEn) utterance.voice = fallbackEn;
      }

      window.speechSynthesis.speak(utterance);
    } catch {
      // Fail silently if speechSynthesis is blocked by browser autoplay policy
    }
  }
}

export const speechService = new SpeechService();
