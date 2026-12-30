import React, { useState, useEffect, useRef } from 'react';
import {
  Mic,
  Square,
  Send,
  Bot,
  User,
  ChevronDown,
  ChevronUp,
  HelpCircle,
  AlertCircle,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { speechService, SpeechEngineMode, VoiceLanguageCode, AudioCaptureMeta } from '../services/speech';
import { api } from '../services/api';
import {
  ClarificationQuestion,
  CommandResponse,
  SpeechStatusResponse,
  VoiceDiagnostics,
} from '../types/dashboard';

export type VoicePhase = 'ready' | 'listening' | 'processing' | 'executing' | 'completed' | 'error';

interface VoiceAudioResult {
  success: boolean;
  transcribed_text: string;
  details: any;
  diagnostics?: VoiceDiagnostics;
  uncertain?: boolean;
  message?: string;
  command_response?: CommandResponse | null;
  timings_ms?: Record<string, number>;
}

interface ChatAssistantProps {
  onSendCommand: (command: string, source?: 'text' | 'voice') => Promise<CommandResponse | undefined>;
  onVoiceAudio?: (audioBlob: Blob, filename: string, language: string) => Promise<VoiceAudioResult | undefined>;
  isLoading: boolean;
  history: {
    user_command: string;
    system_response: string;
    intent: string;
    source?: string;
    detected_language?: string;
  }[];
  pendingClarification?: ClarificationQuestion;
  onResolveClarification: (
    answer: string,
    source?: 'text' | 'voice'
  ) => Promise<CommandResponse | undefined> | void;
}

export const ChatAssistant: React.FC<ChatAssistantProps> = ({
  onSendCommand,
  onVoiceAudio,
  isLoading,
  history,
  pendingClarification,
  onResolveClarification,
}) => {
  const [isOpen, setIsOpen] = useState(true);
  const [inputText, setInputText] = useState('');
  const [isListening, setIsListening] = useState(false);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [voicePhase, setVoicePhase] = useState<VoicePhase>('ready');
  const [elapsedMs, setElapsedMs] = useState<number>(0);
  const [ttsEnabled, setTtsEnabled] = useState(true);
  const [speechError, setSpeechError] = useState<string | null>(null);
  const [speechStatus, setSpeechStatus] = useState<SpeechStatusResponse | null>(null);
  const [voiceLang, setVoiceLang] = useState<VoiceLanguageCode>('auto');
  const [engineMode, setEngineMode] = useState<SpeechEngineMode>(
    speechService.isWebSpeechSupported() ? 'browser' : 'whisper'
  );

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const ttsEnabledRef = useRef(ttsEnabled);
  const speechStatusRef = useRef(speechStatus);
  const voiceLangRef = useRef<VoiceLanguageCode>('auto');
  const phaseResetTimerRef = useRef<number | null>(null);
  const engineModeRef = useRef<SpeechEngineMode>(engineMode);

  useEffect(() => {
    ttsEnabledRef.current = ttsEnabled;
  }, [ttsEnabled]);

  useEffect(() => {
    speechStatusRef.current = speechStatus;
  }, [speechStatus]);

  useEffect(() => {
    voiceLangRef.current = voiceLang;
  }, [voiceLang]);

  useEffect(() => {
    engineModeRef.current = engineMode;
  }, [engineMode]);

  const schedulePhaseReady = () => {
    if (phaseResetTimerRef.current !== null) {
      window.clearTimeout(phaseResetTimerRef.current);
    }
    phaseResetTimerRef.current = window.setTimeout(() => {
      setVoicePhase((prev) => (prev === 'completed' ? 'ready' : prev));
    }, 2200);
  };

  useEffect(() => {
    let mounted = true;
    api
      .getSpeechStatus()
      .then((status) => {
        if (!mounted) return;
        setSpeechStatus(status);
        if (
          status.gemini_configured ||
          status.ready_offline ||
          status.ready_server_asr ||
          (!speechService.isWebSpeechSupported() && status.available)
        ) {
          engineModeRef.current = 'whisper';
          setEngineMode('whisper');
        }
      })
      .catch(() => {
        // Browser Web Speech remains available if supported
      });

    return () => {
      mounted = false;
      if (phaseResetTimerRef.current !== null) {
        window.clearTimeout(phaseResetTimerRef.current);
      }
      speechService.stopListening();
      speechService.stopSpeaking();
    };
  }, []);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    scrollToBottom();
  }, [history, pendingClarification, isLoading, isTranscribing]);

  const speakIfVoice = (res: CommandResponse | undefined, source: 'text' | 'voice') => {
    if (source !== 'voice' || !res || !res.success) return;
    const spokenText =
      res.tts_summary || (res.message && res.message.length <= 120 ? res.message : '');
    if (spokenText) {
      speechService.speakConfirmation(spokenText, res.detected_language, ttsEnabledRef.current);
    }
  };

  const executeCommand = async (cmdText: string, source: 'text' | 'voice'): Promise<CommandResponse | undefined> => {
    const trimmed = cmdText.trim();
    if (!trimmed || isLoading) return undefined;
    setInputText('');
    setSpeechError(null);
    const res = await onSendCommand(trimmed, source);
    if (source === 'voice' && res && !res.success && res.intent === 'UNRECOGNIZED') {
      setInputText(trimmed);
    }
    speakIfVoice(res, source);
    return res;
  };

  const handleSend = async () => {
    await executeCommand(inputText, 'text');
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      handleSend();
    }
  };

  const startVoiceCapture = async (modeOverride?: SpeechEngineMode) => {
    const mode = modeOverride || engineModeRef.current;
    const clickTs = Date.now();
    setSpeechError(null);
    setElapsedMs(0);
    setVoicePhase('processing');
    speechService.stopSpeaking();

    const started = await speechService.startListening(voiceLangRef.current, mode, {
      onListeningStart: () => {
        setIsListening(true);
        setVoicePhase('listening');
      },
      onElapsedTick: (ms) => {
        setElapsedMs(ms);
      },
      onResult: async (transcript, isFinal, meta) => {
        if (typeof window !== 'undefined' && window.speechSynthesis?.speaking) {
          return;
        }
        setInputText(transcript);
        if (isFinal && transcript.trim()) {
          setIsListening(false);
          setVoicePhase('executing');
          const execStartTs = Date.now();
          const res = await executeCommand(transcript, 'voice');
          const doneTs = Date.now();
          console.info('[VoiceAssistant Timing]', {
            engine: 'browser-webspeech',
            languageHint: voiceLangRef.current,
            micStartMsFromClick: meta ? meta.micStartTs - clickTs : undefined,
            recognitionMs: meta ? meta.recognitionEndTs - meta.micStartTs : undefined,
            commandExecRoundTripMs: doneTs - execStartTs,
            backendTimingsMs: res?.timings_ms,
            totalVoiceToDashboardMs: doneTs - clickTs,
            intent: res?.intent,
            success: res?.success,
          });
          if (res?.success) {
            setVoicePhase('completed');
            schedulePhaseReady();
          } else if (res) {
            setSpeechError(res.message || 'Command execution failed.');
            setVoicePhase('error');
          } else {
            setVoicePhase('ready');
          }
        }
      },
      onAudioCaptured: async (audioBlob, filename, captureMeta?: AudioCaptureMeta) => {
        setIsTranscribing(true);
        setVoicePhase('processing');
        const uploadStartTs = Date.now();
        try {
          if (onVoiceAudio) {
            const res = await onVoiceAudio(audioBlob, filename, voiceLangRef.current);
            const doneTs = Date.now();
            if (!res) {
              setVoicePhase('error');
              return;
            }
            console.info('[VoiceAssistant Timing]', {
              engine: res.details?.engine || 'server-asr',
              fallbackUsed: Boolean(res.details?.fallback_used),
              audioBytes: audioBlob.size,
              trimmedWav: captureMeta?.trimmed,
              recordingDurationMs: captureMeta?.durationMs,
              uploadAndPipelineClientMs: doneTs - uploadStartTs,
              backendTimingsMs: res.timings_ms,
              totalVoiceToDashboardMs: captureMeta ? doneTs - captureMeta.micStartTs : doneTs - clickTs,
              transcribedText: res.transcribed_text,
              intent: res.command_response?.intent,
              success: res.command_response?.success,
            });

            if (res.success && res.transcribed_text?.trim()) {
              const recognized = res.transcribed_text.trim();
              if (res.uncertain) {
                setInputText(recognized);
                setSpeechError(
                  'Low-confidence transcription — review or edit the text and press Send, or retry.'
                );
                setVoicePhase('error');
                return;
              }
              const cmdRes = res.command_response;
              if (cmdRes) {
                if (cmdRes.success) {
                  setInputText('');
                  speakIfVoice(cmdRes, 'voice');
                  setVoicePhase('completed');
                  schedulePhaseReady();
                } else {
                  if (cmdRes.intent === 'UNRECOGNIZED') {
                    setInputText(recognized);
                  }
                  setSpeechError(cmdRes.message || 'Command execution failed.');
                  setVoicePhase('error');
                }
              } else {
                setInputText(recognized);
                setVoicePhase('ready');
              }
            } else if (
              res.details?.error === 'model_unavailable' &&
              speechService.isWebSpeechSupported()
            ) {
              engineModeRef.current = 'browser';
              setEngineMode('browser');
              setSpeechError(
                'Offline Whisper model is not cached yet. Switched to Browser Web Speech — click Mic again.'
              );
              setVoicePhase('error');
            } else {
              setSpeechError(
                res.details?.message || res.message || 'Could not detect clear speech. Please retry.'
              );
              setVoicePhase('error');
            }
            return;
          }

          // Fallback two-step path when onVoiceAudio is not supplied
          const res = await api.transcribeAudio(audioBlob, filename, voiceLangRef.current);
          if (res.success && res.text?.trim()) {
            const recognized = res.text.trim();
            setInputText(recognized);
            if (res.details?.is_uncertain) {
              setSpeechError(
                'Low-confidence transcription — edit/confirm in chat and press Send, or retry.'
              );
              setVoicePhase('error');
              return;
            }
            setVoicePhase('executing');
            const cmdRes = await executeCommand(recognized, 'voice');
            setVoicePhase(cmdRes?.success ? 'completed' : 'error');
            if (cmdRes?.success) schedulePhaseReady();
          } else {
            setSpeechError(
              res.details?.message || 'Could not detect clear speech. Please try again.'
            );
            setVoicePhase('error');
          }
        } catch (err: any) {
          setSpeechError(err?.message || 'Failed to transcribe recorded audio.');
          setVoicePhase('error');
        } finally {
          setIsTranscribing(false);
        }
      },
      onError: (errMsg, code) => {
        setIsListening(false);
        if (
          code === 'network' &&
          mode === 'browser' &&
          speechStatusRef.current?.ready_offline
        ) {
          engineModeRef.current = 'whisper';
          setEngineMode('whisper');
          setSpeechError(
            'Browser speech service is offline. Switched to Offline Whisper — click the mic again.'
          );
          setVoicePhase('error');
          return;
        }
        if (code === 'network' && mode === 'browser') {
          setSpeechError(
            'Voice recognition needs an internet connection (or a cached Whisper model).'
          );
          setVoicePhase('error');
          return;
        }
        setSpeechError(errMsg);
        setVoicePhase('error');
      },
      onEnd: () => {
        setIsListening(false);
        setVoicePhase((prev) => (prev === 'listening' ? 'ready' : prev));
      },
    });

    if (!started) {
      setIsListening(false);
      setVoicePhase((prev) => (prev === 'processing' ? 'error' : prev));
    }
  };

  const toggleMic = () => {
    if (isListening) {
      setVoicePhase('processing');
      speechService.stopListening();
      setIsListening(false);
      return;
    }
    if (isLoading || isTranscribing) return;
    startVoiceCapture();
  };

  const handleClarificationClick = async (opt: string) => {
    const lastTurn = history[history.length - 1];
    const source: 'text' | 'voice' = lastTurn?.source === 'voice' ? 'voice' : 'text';
    const res = await onResolveClarification(opt, source);
    if (res) {
      speakIfVoice(res, source);
    }
  };

  const samplePrompts = [
    { label: 'Monthly sales bar chart', cmd: 'Create a bar chart of monthly sales' },
    { label: 'Ekun revenue dakhva', cmd: 'Ekun revenue dakhva' },
    { label: 'Sales ka bar chart banao', cmd: 'Monthly sales ka bar chart banao' },
    { label: 'Top 5 products by profit', cmd: 'Top 5 products by profit dikhao' },
    { label: 'Change it to pie chart', cmd: 'Change it to a pie chart' },
  ];

  return (
    <div className="fixed bottom-4 right-4 z-40 flex items-end gap-3 max-w-[calc(100vw-2rem)]">
      {/* One-Click Mic Button Always Visible Beside Chat */}
      <div className="relative flex flex-col items-center shrink-0">
        {(voicePhase !== 'ready' || speechError) && (
          <div
            className={`mb-2 px-3 py-1.5 rounded-xl text-[11px] font-semibold shadow-lg border whitespace-nowrap max-w-[260px] truncate ${
              speechError || voicePhase === 'error'
                ? 'bg-rose-50 dark:bg-rose-950 border-rose-200 dark:border-rose-800 text-rose-600 dark:text-rose-300'
                : voicePhase === 'completed'
                ? 'bg-emerald-50 dark:bg-emerald-950 border-emerald-200 dark:border-emerald-800 text-emerald-700 dark:text-emerald-300'
                : 'bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200'
            }`}
            title={speechError || undefined}
          >
            {speechError || voicePhase === 'error' ? (
              <span className="flex items-center gap-1.5">
                <AlertCircle className="w-3.5 h-3.5 shrink-0 text-rose-500" />
                <span className="truncate">{speechError || 'Error'}</span>
              </span>
            ) : voicePhase === 'completed' ? (
              <span className="text-emerald-600 dark:text-emerald-400">Completed</span>
            ) : voicePhase === 'executing' || isLoading ? (
              <span>Executing...</span>
            ) : voicePhase === 'processing' || isTranscribing ? (
              <span>Processing...</span>
            ) : (
              <span className="flex items-center gap-1.5 text-rose-600 dark:text-rose-400">
                <span className="w-2 h-2 rounded-full bg-rose-500 animate-ping" />
                Listening • {(elapsedMs / 1000).toFixed(1)}s
              </span>
            )}
          </div>
        )}

        <button
          type="button"
          onClick={toggleMic}
          disabled={!isListening && (isLoading || isTranscribing)}
          className={`w-14 h-14 rounded-2xl flex items-center justify-center transition-all shadow-xl border ${
            isListening
              ? 'bg-rose-500 hover:bg-rose-600 border-rose-400 text-white ring-4 ring-rose-500/30 animate-pulse'
              : 'bg-white dark:bg-slate-900 hover:bg-brand-50 dark:hover:bg-slate-800 border-slate-200 dark:border-slate-700 text-brand-600 dark:text-brand-400 disabled:opacity-40'
          }`}
          title={
            isListening
              ? 'Listening (auto-stops on silence, or click to stop)'
              : `Voice Assistant Ready (${
                  engineMode === 'whisper'
                    ? speechStatus?.gemini_configured
                      ? 'Gemini AI + Whisper fallback'
                      : 'Offline Whisper'
                    : 'Web Speech'
                })`
          }
          aria-label={isListening ? 'Stop listening' : 'Start voice command'}
        >
          {isListening ? <Square className="w-5 h-5 fill-current" /> : <Mic className="w-6 h-6" />}
        </button>
        <span className="mt-1 text-[10px] font-semibold text-slate-500 dark:text-slate-400 bg-white/80 dark:bg-slate-900/80 px-1.5 py-0.5 rounded-md border border-slate-200/70 dark:border-slate-800 shadow-sm">
          {voicePhase === 'listening'
            ? `${(elapsedMs / 1000).toFixed(1)}s`
            : voicePhase === 'processing'
            ? 'Processing'
            : voicePhase === 'executing'
            ? 'Executing'
            : voicePhase === 'completed'
            ? 'Completed'
            : voicePhase === 'error'
            ? 'Error'
            : 'Ready'}
        </span>
      </div>

      {/* Chat Panel */}
      <div
        className={`w-[calc(100vw-6.5rem)] sm:w-[430px] transition-all duration-300 ${
          isOpen ? 'h-[500px]' : 'h-14'
        } flex flex-col bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-2xl overflow-hidden`}
      >
        {/* Header */}
        <div
          onClick={() => setIsOpen(!isOpen)}
          className="min-h-[3.5rem] py-2 px-3.5 bg-gradient-to-r from-brand-600 to-indigo-600 text-white flex items-center justify-between gap-2 cursor-pointer select-none shrink-0"
        >
          <div className="flex items-center space-x-2.5 min-w-0 flex-1">
            <div className="w-8 h-8 rounded-lg bg-white/20 flex items-center justify-center shrink-0">
              <Bot className="w-4 h-4" />
            </div>
            <div className="min-w-0 flex-1">
              <h3 className="text-[13px] font-bold leading-snug truncate">
                AI Dashboard Assistant
              </h3>
              <p className="text-[10px] leading-snug text-white/80 truncate">
                English • Hindi • Marathi • Code-mixed
              </p>
            </div>
          </div>

          <div className="flex items-center space-x-1 shrink-0">
            {speechService.isWebSpeechSupported() && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  const nextEngine: SpeechEngineMode =
                    engineMode === 'whisper' ? 'browser' : 'whisper';
                  setEngineMode(nextEngine);
                  engineModeRef.current = nextEngine;
                  setSpeechError(null);
                  setVoicePhase('ready');
                }}
                title={
                  engineMode === 'whisper'
                    ? speechStatus?.gemini_configured
                      ? 'Engine: Gemini Speech Recognition + Faster-Whisper fallback (click to switch to Browser Web Speech)'
                      : 'Engine: Offline Whisper (click to switch to fast Browser Web Speech)'
                    : speechStatus?.gemini_configured
                    ? 'Engine: Browser Web Speech (click to switch to Gemini Speech Recognition)'
                    : 'Engine: Browser Web Speech (click to switch to Offline Whisper)'
                }
                className="px-1.5 py-1 rounded-lg bg-white/15 hover:bg-white/25 text-white text-[10px] font-semibold cursor-pointer border border-white/20"
              >
                {engineMode === 'whisper'
                  ? speechStatus?.gemini_configured
                    ? 'Gemini'
                    : 'Whisper'
                  : 'Web'}
              </button>
            )}
            <select
              value={voiceLang}
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => {
                e.stopPropagation();
                const nextLang = e.target.value as VoiceLanguageCode;
                setVoiceLang(nextLang);
                voiceLangRef.current = nextLang;
              }}
              aria-label="Voice recognition language"
              title="Voice recognition language (Auto detects EN/HI/MR)"
              className="px-1.5 py-1 rounded-lg bg-white/15 hover:bg-white/25 text-white text-[10px] font-semibold outline-none cursor-pointer border border-white/20"
            >
              <option value="auto" className="text-slate-900">Auto</option>
              <option value="en-IN" className="text-slate-900">EN</option>
              <option value="hi-IN" className="text-slate-900">HI</option>
              <option value="mr-IN" className="text-slate-900">MR</option>
            </select>
            {speechService.isTTSSupported() && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  const next = !ttsEnabled;
                  setTtsEnabled(next);
                  if (!next) speechService.stopSpeaking();
                }}
                className="p-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white transition-colors"
                title={ttsEnabled ? 'Voice confirmation ON (click to mute)' : 'Voice confirmation MUTED'}
                aria-label={ttsEnabled ? 'Mute voice confirmation' : 'Unmute voice confirmation'}
              >
                {ttsEnabled ? <Volume2 className="w-3.5 h-3.5" /> : <VolumeX className="w-3.5 h-3.5 opacity-75" />}
              </button>
            )}
            <div className="p-1">
              {isOpen ? <ChevronDown className="w-4 h-4" /> : <ChevronUp className="w-4 h-4" />}
            </div>
          </div>
        </div>

        {isOpen && (
          <>
            {/* Messages Area */}
            <div className="flex-1 overflow-y-auto p-4 space-y-3.5 bg-slate-50/60 dark:bg-slate-950/40 text-xs">
              {/* Intro Welcome */}
              <div className="flex items-start space-x-2.5">
                <div className="w-6 h-6 rounded-full bg-brand-100 dark:bg-brand-900 flex items-center justify-center text-brand-600 dark:text-brand-300 shrink-0 mt-0.5">
                  <Bot className="w-3.5 h-3.5" />
                </div>
                <div className="bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-2xl rounded-tl-sm p-3 shadow-sm max-w-[85%] text-slate-800 dark:text-slate-200">
                  <p className="font-semibold text-brand-600 dark:text-brand-400 mb-1">
                    Namaste & Welcome!
                  </p>
                  <p>
                    Type below or tap the Mic button beside chat to speak in English, Hindi, or Marathi — your command will automatically be detected and executed.
                  </p>
                </div>
              </div>

              {/* Conversation History */}
              {history.map((turn, idx) => (
                <React.Fragment key={idx}>
                  {/* User Message */}
                  <div className="flex items-start justify-end space-x-2">
                    <div className="bg-brand-600 text-white rounded-2xl rounded-tr-sm p-3 shadow-sm max-w-[85%]">
                      <div className="flex items-start space-x-1.5">
                        {turn.source === 'voice' && (
                          <Mic className="w-3 h-3 shrink-0 mt-0.5 opacity-80" aria-label="Voice command" />
                        )}
                        <p>{turn.user_command}</p>
                      </div>
                    </div>
                    <div className="w-6 h-6 rounded-full bg-slate-200 dark:bg-slate-700 flex items-center justify-center text-slate-600 dark:text-slate-300 shrink-0 mt-0.5">
                      <User className="w-3.5 h-3.5" />
                    </div>
                  </div>

                  {/* System Response */}
                  <div className="flex items-start space-x-2">
                    <div className="w-6 h-6 rounded-full bg-brand-100 dark:bg-brand-900 flex items-center justify-center text-brand-600 dark:text-brand-300 shrink-0 mt-0.5">
                      <Bot className="w-3.5 h-3.5" />
                    </div>
                    <div className="bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-2xl rounded-tl-sm p-3 shadow-sm max-w-[85%] text-slate-800 dark:text-slate-200">
                      {turn.detected_language && (
                        <div className="mb-1">
                          <span className="inline-block text-[9px] font-bold uppercase tracking-wide px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-700 text-slate-500 dark:text-slate-300">
                            {turn.detected_language}
                          </span>
                        </div>
                      )}
                      <p>{turn.system_response}</p>
                    </div>
                  </div>
                </React.Fragment>
              ))}

              {/* Processing Indicator */}
              {(isTranscribing || isLoading) && (
                <div className="flex items-center space-x-2 text-slate-500 dark:text-slate-400 italic">
                  <div className="w-2 h-2 rounded-full bg-brand-500 animate-pulse" />
                  <span>
                    {isTranscribing ? 'Transcribing voice...' : 'Executing command...'}
                  </span>
                </div>
              )}

              {/* Pending Clarification Prompt */}
              {pendingClarification && (
                <div className="bg-amber-50 dark:bg-amber-950/50 border border-amber-200 dark:border-amber-800 rounded-xl p-3.5 shadow-sm">
                  <div className="flex items-center space-x-1.5 text-amber-700 dark:text-amber-400 font-bold mb-1.5">
                    <HelpCircle className="w-4 h-4 shrink-0" />
                    <span>Clarification Required</span>
                  </div>
                  <p className="text-amber-900 dark:text-amber-200 mb-2.5">
                    {pendingClarification.question}
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {pendingClarification.options.map((opt) => (
                      <button
                        key={opt}
                        onClick={() => handleClarificationClick(opt)}
                        className="px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-700 text-white font-semibold transition-colors shadow-sm"
                      >
                        {opt}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Speech Error Banner */}
              {speechError && (
                <div className="p-2.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-900/60 text-rose-600 dark:text-rose-400 text-[11px] flex items-start justify-between space-x-2">
                  <div className="flex items-start space-x-1.5">
                    <AlertCircle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                    <span>{speechError}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSpeechError(null)}
                    className="text-rose-400 hover:text-rose-600 font-bold shrink-0"
                    aria-label="Dismiss speech error"
                  >
                    ✕
                  </button>
                </div>
              )}

              <div ref={messagesEndRef} />
            </div>

            {/* Quick Prompts Carousel */}
            <div className="px-3 py-1.5 bg-slate-100/70 dark:bg-slate-800/50 border-t border-slate-200 dark:border-slate-800 flex items-center gap-1.5 overflow-x-auto no-scrollbar text-[11px]">
              <span className="text-slate-400 font-semibold shrink-0">Try:</span>
              {samplePrompts.map((p, idx) => (
                <button
                  key={idx}
                  onClick={() => setInputText(p.cmd)}
                  className="shrink-0 px-2 py-0.5 rounded-full bg-white dark:bg-slate-700 hover:bg-brand-50 dark:hover:bg-brand-950 text-slate-700 dark:text-slate-300 hover:text-brand-600 border border-slate-200 dark:border-slate-600 transition-colors"
                >
                  {p.label}
                </button>
              ))}
            </div>

            {/* Text Input & Send */}
            <div className="p-3 bg-white dark:bg-slate-900 border-t border-slate-200 dark:border-slate-800">
              <div className="flex items-center space-x-2">
                <input
                  type="text"
                  value={inputText}
                  onChange={(e) => setInputText(e.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder={
                    isListening
                      ? 'Listening... speak your command'
                      : isTranscribing
                      ? 'Transcribing...'
                      : 'Type or tap the mic beside chat...'
                  }
                  disabled={isLoading || isTranscribing}
                  className="flex-1 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl px-3.5 py-2 text-xs text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-brand-500/30"
                />

                <button
                  type="button"
                  onClick={handleSend}
                  disabled={!inputText.trim() || isLoading || isTranscribing}
                  className="p-2.5 rounded-xl bg-brand-600 hover:bg-brand-700 disabled:opacity-40 disabled:cursor-not-allowed text-white transition-colors shadow-sm shrink-0"
                  title="Send command"
                  aria-label="Send command"
                >
                  <Send className="w-4 h-4" />
                </button>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
