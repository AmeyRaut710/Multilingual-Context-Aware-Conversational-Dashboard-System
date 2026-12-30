import os
import re
import io
import wave
import time
import inspect
import tempfile
import importlib
from typing import Dict, Any, Tuple, Optional, List
import requests
from app.core.config import settings


SUPPORTED_AUDIO_MIMES: Dict[str, str] = {
    ".wav": "audio/wav",
    ".webm": "audio/webm",
    ".mp3": "audio/mp3",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
}

CORE_BI_VOCABULARY: List[str] = [
    "Chart", "Pie chart", "Bar chart", "Line chart", "Donut chart",
    "Area chart", "Histogram", "Scatter", "Box plot", "Horizontal bar",
    "KPI", "Slicer", "Filter", "Dashboard", "Aggregation",
    "Sum", "Average", "Count", "Minimum", "Maximum", "Median",
    "Sort", "Ascending", "Descending", "Top", "Bottom",
    "Rename", "Title", "X-axis", "Y-axis", "Rotate labels",
    "Ek pie chart banav", "Region cha pie chart banav", "ch nav", "ka naam", "चे नाव",
]


def _sanitize_error(err_text: str, api_key: str) -> str:
    msg = str(err_text or "")
    if api_key:
        msg = msg.replace(api_key, "[REDACTED]")
    msg = re.sub(r"AIza[0-9A-Za-z\-_]{20,}", "[REDACTED]", msg)
    msg = re.sub(r"(key=)[^&\s]+", r"\1[REDACTED]", msg)
    return msg


class GeminiTranscriptionService:
    """
    Google Gemini speech-to-text service supporting multilingual & code-mixed
    dashboard commands (English, Hindi, Marathi, Hinglish, Roman Marathi).

    Uses Google's dedicated batch ASR model (`gemini-transcribe-1` via `/v1beta/interactions`)
    with dynamic dataset-column `custom_vocabulary` biasing, and falls back to
    `gemini-3.5-flash-lite` native audio understanding if `gemini-transcribe-1` is
    unavailable for the caller's API tier.
    """

    INTERACTIONS_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"

    def __init__(self):
        self._client: Any = None
        self._cached_key: str = ""

    @staticmethod
    def get_api_key() -> str:
        return (os.environ.get("GEMINI_API_KEY") or getattr(settings, "GEMINI_API_KEY", "") or "").strip()

    def is_configured(self) -> bool:
        key = self.get_api_key()
        return bool(key and key != "your_gemini_api_key_here")

    def _get_client(self, api_key: str) -> Any:
        genai = importlib.import_module("google.genai")
        if self._client is None or self._cached_key != api_key:
            self._client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
            self._cached_key = api_key
        return self._client

    @staticmethod
    def detect_mime_type(filename: str, audio_bytes: bytes) -> Optional[str]:
        ext = os.path.splitext(filename or "")[1].lower()
        if ext in SUPPORTED_AUDIO_MIMES:
            return SUPPORTED_AUDIO_MIMES[ext]
        if audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
            return "audio/wav"
        if audio_bytes[:4] == b"\x1a\x45\xdf\xa3":
            return "audio/webm"
        if audio_bytes[:4] == b"OggS":
            return "audio/ogg"
        if audio_bytes[:4] == b"fLaC":
            return "audio/flac"
        if audio_bytes[:3] == b"ID3" or (len(audio_bytes) >= 2 and audio_bytes[0] == 0xFF and (audio_bytes[1] & 0xE0) == 0xE0):
            return "audio/mp3"
        return None

    @staticmethod
    def build_custom_vocabulary(column_names: Optional[List[str]] = None) -> List[str]:
        terms: List[str] = []
        seen = set()
        for col in column_names or []:
            c = str(col).strip()
            if c and c.lower() not in seen:
                seen.add(c.lower())
                terms.append(c)
            spaced = c.replace("_", " ").strip()
            if spaced and spaced.lower() not in seen:
                seen.add(spaced.lower())
                terms.append(spaced)
        for item in CORE_BI_VOCABULARY:
            if item.lower() not in seen:
                seen.add(item.lower())
                terms.append(item)
        return terms[:100]

    @staticmethod
    def _build_verbatim_prompt(language: Optional[str], vocab: List[str]) -> str:
        lang_note = ""
        if language and language.lower() not in ("auto", "detect", "en-in"):
            lang_note = f"Expected language hint: {language}. "
        cols_hint = ", ".join(vocab[:35])
        return (
            "Transcribe the spoken audio verbatim into a single clean text string. "
            "The speaker may use English, Hindi, Marathi, Hinglish, Roman Hindi, Roman Marathi, "
            "or code-mixed Marathi/Hindi containing English analytics terms. "
            f"{lang_note}"
            "Do NOT translate non-English speech into English, and do NOT answer or execute the command. "
            "Preserve English technical words and dataset column names accurately "
            f"(relevant terms: {cols_hint}). "
            "Return ONLY the raw spoken transcript text with no quotes, labels, or commentary."
        )

    @staticmethod
    def _extract_interaction_text(payload: Any) -> str:
        if payload is None:
            return ""
        if hasattr(payload, "output_text") and payload.output_text:
            return str(payload.output_text).strip()
        if isinstance(payload, dict):
            if payload.get("output_text"):
                return str(payload["output_text"]).strip()
            parts: List[str] = []
            # v1beta/interactions dedicated ASR returns outputs inside `steps[*].content[*].text`
            for container_key in ("steps", "outputs", "output"):
                items = payload.get(container_key) or []
                if not isinstance(items, list):
                    continue
                for item in items:
                    if isinstance(item, dict):
                        if item.get("text"):
                            parts.append(str(item["text"]))
                        elif isinstance(item.get("content"), str) and item.get("content"):
                            parts.append(str(item["content"]))
                        elif isinstance(item.get("content"), dict):
                            for sub in item["content"].get("parts") or []:
                                if isinstance(sub, dict) and sub.get("text"):
                                    parts.append(str(sub["text"]))
                        elif isinstance(item.get("content"), list):
                            for sub in item["content"]:
                                if isinstance(sub, dict) and sub.get("text"):
                                    parts.append(str(sub["text"]))
                        elif item.get("transcript"):
                            parts.append(str(item["transcript"]))
            if parts:
                return " ".join(parts).strip()
        return ""

    @staticmethod
    def _upload_audio_file(client: Any, temp_path: str) -> Any:
        upload_fn = client.files.upload
        try:
            params = inspect.signature(upload_fn).parameters
        except (TypeError, ValueError):
            params = {}
        if "path" in params and "file" not in params:
            return upload_fn(path=temp_path)
        if "file" in params:
            return upload_fn(file=temp_path)
        try:
            return upload_fn(path=temp_path)
        except TypeError:
            return upload_fn(file=temp_path)

    @staticmethod
    def _classify_exception(err_str: str, status_code: Optional[int] = None) -> Tuple[str, str]:
        lower = err_str.lower()
        if status_code == 429 or "429" in lower or "resource_exhausted" in lower or "quota" in lower or "rate limit" in lower:
            return "rate_limit", "Gemini API quota or rate limit exceeded."
        if status_code in (401, 403) or "api_key_invalid" in lower or "permission_denied" in lower or "unauthorized" in lower:
            return "auth_error", "Gemini API key was rejected or lacks permission."
        if "timed out" in lower or "timeout" in lower:
            return "timeout", "Gemini transcription request timed out."
        return "api_error", f"Gemini transcription error: {err_str}"

    def _transcribe_via_dedicated_asr(
        self,
        client: Any,
        api_key: str,
        temp_path: str,
        mime_type: str,
        vocab: List[str],
        timeout_s: int,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        model_name = settings.GEMINI_TRANSCRIPTION_MODEL or "gemini-transcribe-1"
        uploaded = None
        t_up = time.perf_counter()
        try:
            uploaded = self._upload_audio_file(client, temp_path)
            upload_ms = round((time.perf_counter() - t_up) * 1000, 2)

            file_uri = getattr(uploaded, "uri", None)
            file_mime = getattr(uploaded, "mime_type", None) or mime_type
            if not file_uri:
                return False, "", {
                    "error": "upload_failed",
                    "gemini_called": True,
                    "gemini_status": None,
                    "message": "Gemini Files API did not return a file URI.",
                    "allow_audio_model_fallback": True,
                }

            t_inf = time.perf_counter()
            if hasattr(client, "interactions"):
                resp = client.interactions.create(
                    model=model_name,
                    input=[{"type": "audio", "uri": file_uri, "mime_type": file_mime}],
                    generation_config={"transcription_config": {"custom_vocabulary": vocab}},
                )
                text = self._extract_interaction_text(resp)
                infer_ms = round((time.perf_counter() - t_inf) * 1000, 2)
                return True, text, {
                    "model": model_name,
                    "method": "sdk-interactions",
                    "gemini_called": True,
                    "gemini_status": 200,
                    "timings_ms": {"upload_ms": upload_ms, "gemini_infer_ms": infer_ms},
                }

            # Direct REST Interactions call when google-genai SDK lacks client.interactions
            headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
            body = {
                "model": model_name,
                "input": [{"type": "audio", "uri": file_uri, "mime_type": file_mime}],
                "generation_config": {"transcription_config": {"custom_vocabulary": vocab}},
            }
            resp = requests.post(self.INTERACTIONS_ENDPOINT, headers=headers, json=body, timeout=timeout_s)
            if resp.status_code == 400 and "custom_vocabulary" in resp.text.lower():
                body.pop("generation_config", None)
                resp = requests.post(self.INTERACTIONS_ENDPOINT, headers=headers, json=body, timeout=timeout_s)
            infer_ms = round((time.perf_counter() - t_inf) * 1000, 2)

            if resp.status_code >= 400:
                code, msg = self._classify_exception(_sanitize_error(resp.text[:300], api_key), resp.status_code)
                return False, "", {
                    "error": code,
                    "status_code": resp.status_code,
                    "gemini_called": True,
                    "gemini_status": resp.status_code,
                    "message": msg,
                    "allow_audio_model_fallback": resp.status_code in (400, 404),
                }

            text = self._extract_interaction_text(resp.json())
            return True, text, {
                "model": model_name,
                "method": "rest-interactions",
                "gemini_called": True,
                "gemini_status": resp.status_code,
                "timings_ms": {"upload_ms": upload_ms, "gemini_infer_ms": infer_ms},
            }
        finally:
            if uploaded is not None and getattr(uploaded, "name", None):
                try:
                    client.files.delete(name=uploaded.name)
                except Exception:
                    pass

    def _transcribe_via_multimodal_audio(
        self,
        client: Any,
        audio_bytes: bytes,
        mime_type: str,
        language: Optional[str],
        vocab: List[str],
    ) -> Tuple[bool, str, Dict[str, Any]]:
        genai_types = importlib.import_module("google.genai.types")
        model_name = settings.GEMINI_AUDIO_FALLBACK_MODEL or "gemini-3.5-flash-lite"
        t_inf = time.perf_counter()
        prompt = self._build_verbatim_prompt(language, vocab)
        audio_part = genai_types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
        response = client.models.generate_content(
            model=model_name,
            contents=[audio_part, prompt],
        )
        infer_ms = round((time.perf_counter() - t_inf) * 1000, 2)
        text = (getattr(response, "text", None) or "").strip()
        return True, text, {
            "model": model_name,
            "method": "generate-content-audio",
            "gemini_called": True,
            "gemini_status": 200,
            "timings_ms": {"upload_ms": 0.0, "gemini_infer_ms": infer_ms},
        }

    def transcribe_audio_bytes(
        self,
        audio_bytes: bytes,
        filename: str = "audio.wav",
        language: Optional[str] = None,
        column_names: Optional[List[str]] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        t_start = time.perf_counter()
        if not audio_bytes or len(audio_bytes) < 100:
            return False, "", {
                "error": "empty_audio",
                "message": "No audio was captured (recording was empty or too short).",
                "fallback_recommended": False,
            }

        max_bytes = getattr(settings, "MAX_VOICE_AUDIO_BYTES", 10 * 1024 * 1024)
        if len(audio_bytes) > max_bytes:
            return False, "", {
                "error": "audio_too_large",
                "message": "Audio recording exceeds the maximum allowed size (10 MB). Please keep voice commands concise.",
                "fallback_recommended": False,
            }

        mime_type = self.detect_mime_type(filename, audio_bytes)
        if not mime_type:
            return False, "", {
                "error": "unsupported_format",
                "message": f"Unsupported audio format for '{filename}'. Supported formats: WAV, WebM, MP3, OGG, M4A, AAC, FLAC.",
                "fallback_recommended": False,
            }

        api_key = self.get_api_key()
        if not api_key or api_key == "your_gemini_api_key_here":
            return False, "", {
                "error": "gemini_unconfigured",
                "message": "GEMINI_API_KEY is not configured in backend/.env.",
                "fallback_recommended": True,
            }

        vocab = self.build_custom_vocabulary(column_names)
        ext = os.path.splitext(filename or "")[1].lower() or ".wav"
        temp_path = None
        try:
            client = self._get_client(api_key)
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
                tf.write(audio_bytes)
                temp_path = tf.name

            timeout_s = int(getattr(settings, "GEMINI_TIMEOUT_SECONDS", 20) or 20)
            ok, text, meta = self._transcribe_via_dedicated_asr(
                client=client,
                api_key=api_key,
                temp_path=temp_path,
                mime_type=mime_type,
                vocab=vocab,
                timeout_s=timeout_s,
            )

            if (not ok and meta.get("allow_audio_model_fallback")) or (ok and not (text or "").strip()):
                ok_fb, text_fb, meta_fb = self._transcribe_via_multimodal_audio(
                    client=client,
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    language=language,
                    vocab=vocab,
                )
                if ok_fb and (text_fb or "").strip():
                    ok, text, meta = ok_fb, text_fb, meta_fb

            if not ok:
                meta["fallback_recommended"] = True
                meta.setdefault("gemini_called", True)
                return False, "", meta

            cleaned = re.sub(r"\s+", " ", (text or "").strip()).strip("\"'")
            if not cleaned:
                return False, "", {
                    "error": "no_speech",
                    "message": "No clear speech detected in the recording.",
                    "gemini_called": True,
                    "gemini_status": meta.get("gemini_status", 200),
                    "model_size": meta.get("model"),
                    "fallback_recommended": True,
                }

            total_ms = round((time.perf_counter() - t_start) * 1000, 2)
            timings = {**(meta.get("timings_ms") or {}), "total_asr_ms": total_ms}
            return True, cleaned, {
                "engine": "gemini",
                "model_size": meta.get("model"),
                "method": meta.get("method"),
                "gemini_called": True,
                "gemini_status": meta.get("gemini_status", 200),
                "language": language or "auto",
                "is_uncertain": False,
                "timings_ms": timings,
            }
        except Exception as exc:
            err_clean = _sanitize_error(str(exc), api_key)
            code, msg = self._classify_exception(err_clean)
            return False, "", {
                "error": code,
                "message": msg,
                "gemini_called": True,
                "gemini_status": None,
                "fallback_recommended": True,
            }
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    def test_connection(self) -> Dict[str, Any]:
        """
        Safely verify that GEMINI_API_KEY is loaded, configured model is reachable,
        and a real transcription request succeeds against Gemini API.
        Never returns or logs the API key.
        """
        configured_model = settings.GEMINI_TRANSCRIPTION_MODEL or "gemini-transcribe-1"
        fallback_audio_model = settings.GEMINI_AUDIO_FALLBACK_MODEL or "gemini-3.5-flash-lite"
        api_key = self.get_api_key()
        api_key_configured = bool(api_key and api_key != "your_gemini_api_key_here")

        result: Dict[str, Any] = {
            "provider": "gemini",
            "model": configured_model,
            "audio_fallback_model": fallback_audio_model,
            "api_key_configured": api_key_configured,
            "model_available": False,
            "api_request_success": False,
            "gemini_status": None,
            "latency_ms": None,
            "error": None,
        }
        if not api_key_configured:
            result["error"] = "GEMINI_API_KEY is not configured in backend/.env."
            return result

        t0 = time.perf_counter()
        timeout_s = int(getattr(settings, "GEMINI_TIMEOUT_SECONDS", 20) or 20)
        temp_path = None
        try:
            # 1. Check /v1beta/models availability
            models_resp = requests.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"x-goog-api-key": api_key},
                timeout=timeout_s,
            )
            if models_resp.status_code == 200:
                model_names = [m.get("name", "") for m in (models_resp.json().get("models") or [])]
                result["model_available"] = (
                    f"models/{configured_model}" in model_names
                    or f"models/{fallback_audio_model}" in model_names
                )
            else:
                result["gemini_status"] = models_resp.status_code
                _, msg = self._classify_exception(_sanitize_error(models_resp.text[:300], api_key), models_resp.status_code)
                result["error"] = msg
                return result

            # 2. Send a real lightweight WAV probe to Gemini Files + Interactions endpoint
            wav_buf = io.BytesIO()
            with wave.open(wav_buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(b"\x00\x00" * 8000)  # 0.5s 16kHz PCM
            wav_bytes = wav_buf.getvalue()

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tf.write(wav_bytes)
                temp_path = tf.name

            client = self._get_client(api_key)
            ok, _text, meta = self._transcribe_via_dedicated_asr(
                client=client,
                api_key=api_key,
                temp_path=temp_path,
                mime_type="audio/wav",
                vocab=["Category", "Region", "Sales", "Pie chart"],
                timeout_s=timeout_s,
            )
            result["gemini_status"] = meta.get("gemini_status")
            result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            if ok:
                result["api_request_success"] = True
                result["model_available"] = True
                result["method"] = meta.get("method")
            else:
                # Try multimodal fallback probe cleanly if dedicated ASR is unsupported on this key
                if meta.get("allow_audio_model_fallback"):
                    ok2, _t2, meta2 = self._transcribe_via_multimodal_audio(
                        client=client,
                        audio_bytes=wav_bytes,
                        mime_type="audio/wav",
                        language="en",
                        vocab=["Category", "Region", "Sales"],
                    )
                    result["api_request_success"] = bool(ok2)
                    result["model"] = fallback_audio_model
                    result["gemini_status"] = meta2.get("gemini_status", 200)
                    result["method"] = meta2.get("method")
                else:
                    result["error"] = meta.get("message") or "Gemini transcription probe failed."
            return result
        except Exception as exc:
            err_clean = _sanitize_error(str(exc), api_key)
            _, msg = self._classify_exception(err_clean)
            result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            result["error"] = msg
            return result
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass


gemini_transcription_service = GeminiTranscriptionService()
