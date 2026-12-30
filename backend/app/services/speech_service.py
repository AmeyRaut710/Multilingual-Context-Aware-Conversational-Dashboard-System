import io
import os
import time
import wave
import logging
import importlib
import importlib.util
import tempfile
from typing import Dict, Any, Tuple, Optional, List
import numpy as np
from app.core.config import settings
from app.services.gemini_transcription import gemini_transcription_service


def _build_voice_logger() -> logging.Logger:
    logger = logging.getLogger("voice_assistant")
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        logger.addHandler(sh)
        try:
            log_path = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "..", "voice_assistant.log")
            )
            fh = logging.FileHandler(log_path, encoding="utf-8")
            fh.setFormatter(fmt)
            logger.addHandler(fh)
        except Exception:
            pass
    return logger


voice_logger = _build_voice_logger()


class SpeechService:
    """
    Offline multilingual speech recognition service backed by Faster-Whisper,
    with clean status reporting and Web Speech API compatibility metadata.
    """

    LANG_HINT_MAP = {
        "en": "en",
        "en-us": "en",
        "en-in": None,  # Never force English on Indian/code-mixed speech
        "hi": "hi",
        "hi-in": "hi",
        "mr": "mr",
        "mr-in": "mr",
        "auto": None,
    }

    DEFAULT_BI_PROMPT = (
        "Dashboard vocabulary: Chart, Pie chart, Bar chart, Line chart, Region, State, Sales, Profit, Category, "
        "Dashboard, Filter, KPI, Count, Sum, Average, Sort, Ascending, Descending. "
        "Create a pie chart, Add a Region filter, Create a KPI for total sales, Change this chart to a bar chart. "
        "Marathi-English mixed: Ek pie chart banav, Region cha pie chart banav, Region nusar sales dakhav, "
        "Sales cha bar chart banav, Ata pie chart kar, Total sales cha KPI banav, Region cha filter lav, "
        "Chart la line chart madhe badal. "
        "मराठी डॅशबोर्ड: रीजन नुसार पाय चार्ट बनवा, सेल्स चा बार चार्ट बनव, रीजन चा फिल्टर लाव, लाईन चार्ट मध्ये बदल, "
        "एकूण विक्रीचा KPI तयार करा, स्टेट, प्रॉफिट, कॅटेगरी, काउंट, सम, एव्हरेज, सॉर्ट, असेंडिंग, डिसेंडिंग."
    )

    def __init__(self):
        self._model: Any = None
        self._model_name: str = settings.WHISPER_MODEL_SIZE or "small"
        self._device: str = "cpu"
        self._compute_type: str = "int8"
        self._cpu_threads: int = min(4, os.cpu_count() or 4)
        self._whisper_available: bool = False
        self._check_availability()

    def _detect_runtime_device(self) -> Tuple[str, str]:
        try:
            ct2 = importlib.import_module("ctranslate2")
            if getattr(ct2, "get_cuda_device_count", None) and ct2.get_cuda_device_count() > 0:
                return "cuda", "float16"
        except Exception:
            pass
        return "cpu", "int8"

    def preload_if_cached(self) -> bool:
        """Warm-loads locally cached Whisper weights at startup without triggering network downloads."""
        if self._model is not None or not self.is_model_cached():
            return self._model is not None
        t0 = time.perf_counter()
        try:
            self._load_model()
            voice_logger.info(
                "Preloaded Faster-Whisper model='%s' device=%s compute=%s threads=%d in %.1fms",
                self._model_name,
                self._device,
                self._compute_type,
                self._cpu_threads,
                (time.perf_counter() - t0) * 1000,
            )
            return True
        except Exception as exc:
            voice_logger.warning("Startup Whisper preload skipped: %s", exc)
            return False

    def _check_availability(self):
        self._whisper_available = importlib.util.find_spec("faster_whisper") is not None

    def is_available(self) -> bool:
        self._check_availability()
        return self._whisper_available

    def _has_cached_snapshot(self, model_size: str) -> bool:
        snapshots_dir = os.path.join(
            os.path.expanduser("~"),
            ".cache",
            "huggingface",
            "hub",
            f"models--Systran--faster-whisper-{model_size}",
            "snapshots",
        )
        if os.path.isdir(snapshots_dir):
            for snap in os.listdir(snapshots_dir):
                snap_path = os.path.join(snapshots_dir, snap)
                if os.path.isfile(os.path.join(snap_path, "model.bin")) and os.path.isfile(
                    os.path.join(snap_path, "config.json")
                ):
                    return True
        return False

    def is_model_cached(self) -> bool:
        if self._model is not None:
            return True
        if not self.is_available():
            return False
        # Check configured model first, then fallback sizes if cached locally
        for candidate in (self._model_name, "small", "base"):
            if self._has_cached_snapshot(candidate):
                return True
        return False

    def get_status(self) -> Dict[str, Any]:
        available = self.is_available()
        model_cached = self.is_model_cached() if available else False
        gemini_configured = gemini_transcription_service.is_configured()
        ready_server_asr = gemini_configured or (available and model_cached)
        primary_engine = "gemini" if gemini_configured else ("faster-whisper" if available else "web-speech-api-fallback")
        if gemini_configured:
            msg = (
                f"Gemini speech recognition ({settings.GEMINI_TRANSCRIPTION_MODEL}) is active"
                + (f" with offline Faster-Whisper ({self._model_name}) fallback." if available else ".")
            )
        elif available and model_cached:
            msg = f"Offline Faster-Whisper ({self._model_name}) is cached and ready."
        elif available:
            msg = (
                f"Faster-Whisper ({self._model_name}) is installed; model weights download on first offline recording. "
                "Add GEMINI_API_KEY in backend/.env to enable Gemini speech recognition."
            )
        else:
            msg = (
                "No server ASR configured. Browser Web Speech API is active, or set GEMINI_API_KEY in backend/.env."
            )
        return {
            "available": available or gemini_configured,
            "gemini_configured": gemini_configured,
            "gemini_model": settings.GEMINI_TRANSCRIPTION_MODEL if gemini_configured else None,
            "primary_engine": primary_engine,
            "fallback_engine": "faster-whisper" if available else None,
            "model_cached": model_cached,
            "ready_offline": available and model_cached,
            "ready_server_asr": ready_server_asr,
            "engine": primary_engine,
            "model_size": self._model_name,
            "model_loaded": self._model is not None,
            "browser_fallback": True,
            "supported_languages": ["en", "hi", "mr", "hinglish", "roman-hindi", "roman-marathi", "marathi-english"],
            "message": msg,
        }

    def _normalize_language_hint(self, language: Optional[str]) -> Optional[str]:
        if not language:
            return None
        key = language.strip().lower()
        if key in ("auto", "detect", ""):
            return None
        return self.LANG_HINT_MAP.get(key)

    def _load_model(self) -> Any:
        faster_whisper = importlib.import_module("faster_whisper")
        if self._model is None:
            self._device, self._compute_type = self._detect_runtime_device()
            kwargs: Dict[str, Any] = {
                "device": self._device,
                "compute_type": self._compute_type,
            }
            if self._device == "cpu":
                kwargs["cpu_threads"] = self._cpu_threads

            for candidate in (self._model_name, "small", "base"):
                if self._has_cached_snapshot(candidate):
                    self._model_name = candidate
                    self._model = faster_whisper.WhisperModel(
                        candidate,
                        local_files_only=True,
                        **kwargs,
                    )
                    return self._model
            self._model = faster_whisper.WhisperModel(
                self._model_name,
                **kwargs,
            )
        return self._model

    @staticmethod
    def _trim_silence_16k(
        samples: np.ndarray,
        threshold: float = 0.008,
        pad_samples: int = 2400,
    ) -> np.ndarray:
        """Trim leading/trailing near-silence windows to minimize Whisper CPU frames."""
        if len(samples) <= pad_samples * 2:
            return samples
        abs_s = np.abs(samples)
        active = np.where(abs_s >= threshold)[0]
        if len(active) == 0:
            return samples
        start = max(0, int(active[0]) - pad_samples)
        end = min(len(samples), int(active[-1]) + pad_samples)
        return samples[start:end]

    def _decode_wav_to_16k_float(self, audio_bytes: bytes) -> Optional[np.ndarray]:
        """
        Decodes standard PCM WAV bytes directly using Python's wave module + numpy,
        resampling to 16 kHz mono float32 in [-1.0, 1.0]. Returns None if not a PCM WAV.
        """
        try:
            with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
                n_channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                framerate = wf.getframerate()
                n_frames = wf.getnframes()
                if n_frames <= 0 or framerate <= 0:
                    return np.array([], dtype=np.float32)
                raw = wf.readframes(n_frames)

            if sampwidth == 2:
                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            elif sampwidth == 1:
                samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
            elif sampwidth == 4:
                samples = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
            else:
                return None

            if n_channels > 1:
                samples = samples.reshape(-1, n_channels).mean(axis=1)

            if framerate != 16000 and len(samples) > 0:
                target_len = max(1, int(round(len(samples) * 16000.0 / framerate)))
                old_idx = np.linspace(0, len(samples) - 1, num=len(samples))
                new_idx = np.linspace(0, len(samples) - 1, num=target_len)
                samples = np.interp(new_idx, old_idx, samples).astype(np.float32)

            return samples.astype(np.float32)
        except Exception:
            return None

    def transcribe_with_fallback(
        self,
        audio_bytes: bytes,
        filename: str = "audio.wav",
        language: Optional[str] = None,
        column_names: Optional[List[str]] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Primary: Google Gemini dedicated speech-to-text (`gemini-transcribe-1`).
        Fallback: Local Faster-Whisper when Gemini is unconfigured, errors,
        times out, or hits rate/quota limits. Always logs fallback reasons explicitly.
        """
        t_start = time.perf_counter()
        fallback_reason: Optional[str] = None
        gemini_err_msg: Optional[str] = None
        gemini_called: bool = False
        gemini_status: Optional[int] = None
        gemini_ms: float = 0.0

        if gemini_transcription_service.is_configured():
            # Pre-check empty/silent WAV before calling Gemini API to avoid wasted cost/quota
            if not audio_bytes or len(audio_bytes) < 100:
                return False, "", {
                    "error": "empty_audio",
                    "gemini_called": False,
                    "message": "No audio was captured (recording was empty or too short). Please speak clearly and try again.",
                }
            ext = os.path.splitext(filename)[1].lower() or ".wav"
            if ext == ".wav" or audio_bytes[:4] == b"RIFF":
                wav_audio = self._decode_wav_to_16k_float(audio_bytes)
                if wav_audio is not None:
                    if len(wav_audio) < 3200:
                        return False, "", {
                            "error": "empty_audio",
                            "gemini_called": False,
                            "message": "Recording was too short. Please hold recording slightly longer while speaking.",
                        }
                    rms = float(np.sqrt(np.mean(wav_audio ** 2)))
                    if rms < 0.0015:
                        return False, "", {
                            "error": "no_speech",
                            "gemini_called": False,
                            "message": "No speech detected (silence or muted microphone). Please check your microphone and speak clearly.",
                        }

            t_gem = time.perf_counter()
            ok, text, g_details = gemini_transcription_service.transcribe_audio_bytes(
                audio_bytes=audio_bytes,
                filename=filename,
                language=language,
                column_names=column_names,
            )
            gemini_ms = round((time.perf_counter() - t_gem) * 1000, 2)
            gemini_called = bool(g_details.get("gemini_called", True))
            gemini_status = g_details.get("gemini_status")
            if ok and text:
                voice_logger.info(
                    "ASR file=%s bytes=%d engine=gemini(%s/%s) lang=%s text=%r timings=%s",
                    filename,
                    len(audio_bytes),
                    g_details.get("model_size"),
                    g_details.get("method"),
                    language or "auto",
                    text,
                    g_details.get("timings_ms"),
                )
                return True, text, {
                    **g_details,
                    "primary_engine": "gemini",
                    "fallback_used": False,
                }

            fallback_reason = g_details.get("error") or "gemini_failed"
            gemini_err_msg = g_details.get("message") or "Gemini transcription failed."
            if not g_details.get("fallback_recommended", True):
                voice_logger.warning(
                    "ASR_REJECTED engine=gemini reason=%s msg=%s",
                    fallback_reason,
                    gemini_err_msg,
                )
                return False, "", g_details

            voice_logger.warning(
                "ASR_FALLBACK primary=gemini failed reason=%s gemini_ms=%.2f detail=%s -> falling back to faster-whisper",
                fallback_reason,
                gemini_ms,
                gemini_err_msg,
            )
        else:
            fallback_reason = "gemini_unconfigured"
            voice_logger.info(
                "ASR_FALLBACK primary=gemini reason=gemini_unconfigured -> using faster-whisper"
            )

        # Fallback to existing Faster-Whisper transcription
        w_ok, w_text, w_details = self.transcribe_audio_bytes(
            audio_bytes=audio_bytes,
            filename=filename,
            language=language,
        )
        total_asr_ms = round((time.perf_counter() - t_start) * 1000, 2)
        if w_ok:
            w_timings = dict(w_details.get("timings_ms") or {})
            w_timings["gemini_ms"] = gemini_ms
            w_timings["total_asr_ms"] = total_asr_ms
            w_details["timings_ms"] = w_timings
            w_details["primary_engine"] = "gemini"
            w_details["fallback_used"] = True
            w_details["fallback_reason"] = fallback_reason
            w_details["gemini_called"] = gemini_called
            w_details["gemini_status"] = gemini_status
            if gemini_err_msg:
                w_details["primary_error"] = gemini_err_msg
            return True, w_text, w_details

        # Both Gemini and Faster-Whisper failed: surface actionable combined message
        if gemini_err_msg and fallback_reason not in ("gemini_unconfigured", "no_speech"):
            w_details = dict(w_details)
            w_details["primary_error"] = gemini_err_msg
            w_details["fallback_reason"] = fallback_reason
            w_details["gemini_called"] = gemini_called
            w_details["gemini_status"] = gemini_status
            if w_details.get("error") == "model_unavailable":
                w_details["message"] = f"{gemini_err_msg} Fallback error: {w_details.get('message', '')}".strip()
        return False, "", w_details

    def transcribe_audio_bytes(
        self,
        audio_bytes: bytes,
        filename: str = "audio.wav",
        language: Optional[str] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Transcribes audio bytes to text using local Faster-Whisper if installed.
        Handles empty/silent recordings, noise, and missing model dependencies cleanly.
        """
        t_asr_start = time.perf_counter()
        if not audio_bytes or len(audio_bytes) < 100:
            return False, "", {
                "error": "empty_audio",
                "message": "No audio was captured (recording was empty or too short). Please speak clearly and try again.",
            }

        # Pre-check PCM WAV recordings for pure silence before touching model weights
        ext = os.path.splitext(filename)[1].lower() or ".wav"
        t_dec_start = time.perf_counter()
        wav_audio = self._decode_wav_to_16k_float(audio_bytes) if (ext == ".wav" or audio_bytes[:4] == b"RIFF") else None
        decode_ms = round((time.perf_counter() - t_dec_start) * 1000, 2)
        if wav_audio is not None:
            if len(wav_audio) < 3200:  # < 0.2s at 16 kHz
                return False, "", {
                    "error": "empty_audio",
                    "message": "Recording was too short. Please hold recording slightly longer while speaking.",
                }
            rms = float(np.sqrt(np.mean(wav_audio ** 2)))
            if rms < 0.0015:
                return False, "", {
                    "error": "no_speech",
                    "message": "No speech detected (silence or muted microphone). Please check your microphone and speak clearly.",
                }
            wav_audio = self._trim_silence_16k(wav_audio)

        if not self.is_available():
            return False, "", {
                "error": "faster-whisper not installed",
                "message": (
                    "Server-side Faster-Whisper is not installed. "
                    "Use Browser Web Speech API in Chrome/Edge or install faster-whisper with: pip install faster-whisper"
                ),
            }

        temp_path = None
        try:
            t_load_start = time.perf_counter()
            model = self._load_model()
            model_load_ms = round((time.perf_counter() - t_load_start) * 1000, 2)
            audio_input: Any
            if wav_audio is not None:
                audio_input = wav_audio
            else:
                with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as temp_audio:
                    temp_audio.write(audio_bytes)
                    temp_path = temp_audio.name
                audio_input = temp_path

            lang_code = self._normalize_language_hint(language)
            transcribe_kwargs: Dict[str, Any] = {
                "beam_size": 2,
                "best_of": 2,
                "condition_on_previous_text": False,
                "without_timestamps": True,
                "vad_filter": True,
                "vad_parameters": {"min_silence_duration_ms": 350, "speech_pad_ms": 150},
                "initial_prompt": self.DEFAULT_BI_PROMPT,
            }
            if lang_code:
                transcribe_kwargs["language"] = lang_code

            t_inf_start = time.perf_counter()
            try:
                segments, info = model.transcribe(audio_input, **transcribe_kwargs)
                segment_list = list(segments)
            except Exception as vad_err:
                if "vad" in str(vad_err).lower():
                    transcribe_kwargs.pop("vad_filter", None)
                    transcribe_kwargs.pop("vad_parameters", None)
                    segments, info = model.transcribe(audio_input, **transcribe_kwargs)
                    segment_list = list(segments)
                else:
                    raise
            infer_ms = round((time.perf_counter() - t_inf_start) * 1000, 2)

            # Filter out segments that Whisper flags as silence/background noise
            speech_segments = [
                seg for seg in segment_list
                if seg.text and seg.text.strip() and getattr(seg, "no_speech_prob", 0.0) <= 0.85
            ]
            transcribed_text = " ".join(seg.text.strip() for seg in speech_segments).strip()
            if not transcribed_text:
                return False, "", {
                    "error": "no_speech",
                    "message": "No clear speech was detected (silence or background noise). Please speak closer to the microphone and try again.",
                }

            raw_prob = getattr(info, "language_probability", 1.0)
            lang_prob = round(float(raw_prob if raw_prob is not None else 1.0), 3)
            avg_no_speech = (
                sum(getattr(seg, "no_speech_prob", 0.0) for seg in speech_segments) / len(speech_segments)
                if speech_segments
                else 1.0
            )
            logprobs = [
                float(getattr(seg, "avg_logprob", 0.0))
                for seg in speech_segments
                if getattr(seg, "avg_logprob", None) is not None
            ]
            avg_logprob = round(sum(logprobs) / len(logprobs), 3) if logprobs else 0.0
            is_uncertain = bool(
                (lang_prob < 0.35 and avg_no_speech > 0.6)
                or (logprobs and avg_logprob < -1.15)
            )
            total_asr_ms = round((time.perf_counter() - t_asr_start) * 1000, 2)
            detected_lang = getattr(info, "language", lang_code or "unknown")
            timings_ms = {
                "decode_ms": decode_ms,
                "model_load_ms": model_load_ms,
                "infer_ms": infer_ms,
                "total_asr_ms": total_asr_ms,
            }
            voice_logger.info(
                "ASR file=%s bytes=%d engine=faster-whisper(%s/%s) lang=%s prob=%.3f avg_logprob=%.3f uncertain=%s text=%r timings=%s",
                filename,
                len(audio_bytes),
                self._model_name,
                self._device,
                detected_lang,
                lang_prob,
                avg_logprob,
                is_uncertain,
                transcribed_text,
                timings_ms,
            )
            return True, transcribed_text, {
                "engine": "faster-whisper",
                "model_size": self._model_name,
                "device": self._device,
                "language": detected_lang,
                "probability": lang_prob,
                "avg_logprob": avg_logprob,
                "is_uncertain": is_uncertain,
                "timings_ms": timings_ms,
            }

        except Exception as e:
            err_str = str(e)
            err_lower = err_str.lower()
            err_type = type(e).__name__
            if (
                err_type in ("LocalEntryNotFoundError", "IncompleteSnapshotError", "ConnectError")
                or any(
                    tok in err_lower
                    for tok in (
                        "localentrynotfounderror",
                        "incompletesnapshoterror",
                        "huggingface",
                        "connecterror",
                        "getaddrinfo",
                        "hub could not be reached",
                        "connection",
                        "timed out",
                    )
                )
            ):
                return False, "", {
                    "error": "model_unavailable",
                    "message": (
                        f"Offline Whisper model '{self._model_name}' is not cached locally and could not be downloaded. "
                        "Switch to Browser Web Speech or connect to the internet once to download model.bin."
                    ),
                }
            return False, "", {
                "error": "transcription_failed",
                "message": f"Speech transcription failed: {err_str}",
            }
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass


speech_service = SpeechService()
