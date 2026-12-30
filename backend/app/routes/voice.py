from typing import Optional, List, Dict, Any
import io
import uuid
import wave
import time
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from app.services.session_service import session_manager
from app.services.dashboard_service import dashboard_service
from app.services.speech_service import speech_service, voice_logger
from app.services.gemini_transcription import gemini_transcription_service

router = APIRouter(prefix="/api/voice", tags=["voice"])


def _get_session_column_names(session_id: Optional[str]) -> Optional[List[str]]:
    if not session_id:
        return None
    session = session_manager.get_session(session_id)
    if not session or not session.dataset_meta:
        return None
    return [c.name for c in session.dataset_meta.columns]


def _compute_audio_duration_ms(audio_bytes: bytes, mime_type: Optional[str]) -> Optional[float]:
    if not audio_bytes:
        return None
    if (mime_type == "audio/wav") or (audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE"):
        try:
            with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
                rate = wf.getframerate()
                frames = wf.getnframes()
                if rate > 0:
                    return round((frames / float(rate)) * 1000.0, 2)
        except Exception:
            return None
    return None


def _extract_columns_from_response(command_response: Any) -> List[str]:
    if not command_response:
        return []
    entities = getattr(command_response, "entities", None) or {}
    found: List[str] = []
    for key in ("x_col", "y_col", "color_col", "metric_col", "filter_col"):
        val = entities.get(key)
        if val and isinstance(val, str) and val not in found:
            found.append(val)
    return found


def _build_voice_diagnostics(
    request_id: str,
    audio_size_bytes: int,
    mime_type: Optional[str],
    audio_duration_ms: Optional[float],
    details: Dict[str, Any],
    raw_transcript: str,
    command_response: Any,
    latency_ms: float,
) -> Dict[str, Any]:
    return {
        "request_id": request_id,
        "audio_size_bytes": audio_size_bytes,
        "mime_type": mime_type or "unknown",
        "audio_duration_ms": audio_duration_ms,
        "asr_provider": details.get("engine") or "unknown",
        "model": details.get("model_size") or "unknown",
        "gemini_called": bool(details.get("gemini_called", details.get("engine") == "gemini")),
        "gemini_status": details.get("gemini_status"),
        "detected_language": (
            getattr(command_response, "detected_language", None)
            if command_response
            else details.get("language")
        ),
        "raw_transcript": raw_transcript,
        "normalized_transcript": getattr(command_response, "normalized_command", None) if command_response else None,
        "transcription_latency_ms": (details.get("timings_ms") or {}).get("total_asr_ms", latency_ms),
        "fallback_used": bool(details.get("fallback_used", False)),
        "fallback_reason": details.get("fallback_reason"),
        "primary_error": details.get("primary_error") or details.get("error"),
        "intent": getattr(command_response, "intent", None) if command_response else None,
        "extracted_columns": _extract_columns_from_response(command_response),
    }


async def handle_transcribe_request(
    file: UploadFile,
    language: Optional[str] = None,
    session_id: Optional[str] = None,
):
    request_id = uuid.uuid4().hex[:8]
    t_req = time.perf_counter()
    contents = await file.read()
    upload_ms = round((time.perf_counter() - t_req) * 1000, 2)
    filename = file.filename or "audio.wav"
    mime_type = gemini_transcription_service.detect_mime_type(filename, contents) or file.content_type
    duration_ms = _compute_audio_duration_ms(contents, mime_type)
    cols = _get_session_column_names(session_id)

    success, text, details = speech_service.transcribe_with_fallback(
        contents,
        filename,
        language=language,
        column_names=cols,
    )
    total_ms = round((time.perf_counter() - t_req) * 1000, 2)
    timings = {
        "upload_read_ms": upload_ms,
        **(details.get("timings_ms") or {}),
        "total_endpoint_ms": total_ms,
    }
    diagnostics = _build_voice_diagnostics(
        request_id=request_id,
        audio_size_bytes=len(contents),
        mime_type=mime_type,
        audio_duration_ms=duration_ms,
        details=details,
        raw_transcript=text,
        command_response=None,
        latency_ms=total_ms,
    )
    voice_logger.info(
        "VOICE_TRANSCRIBE req=%s size=%d mime=%s dur_ms=%s provider=%s model=%s gemini_called=%s gemini_status=%s fallback=%s reason=%s text=%r latency_ms=%.2f",
        request_id,
        len(contents),
        mime_type,
        duration_ms,
        diagnostics["asr_provider"],
        diagnostics["model"],
        diagnostics["gemini_called"],
        diagnostics["gemini_status"],
        diagnostics["fallback_used"],
        diagnostics["fallback_reason"],
        text,
        total_ms,
    )
    return {
        "success": success,
        "text": text,
        "details": details,
        "diagnostics": diagnostics,
        "timings_ms": timings,
    }


async def handle_voice_command_request(
    session_id: str,
    file: UploadFile,
    language: Optional[str] = None,
    auto_execute: bool = True,
    selected_chart_id: Optional[str] = None,
):
    request_id = uuid.uuid4().hex[:8]
    t_req = time.perf_counter()
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")

    contents = await file.read()
    upload_ms = round((time.perf_counter() - t_req) * 1000, 2)
    filename = file.filename or "audio.wav"
    mime_type = gemini_transcription_service.detect_mime_type(filename, contents) or file.content_type
    duration_ms = _compute_audio_duration_ms(contents, mime_type)
    cols = [c.name for c in session.dataset_meta.columns] if session.dataset_meta else None

    success, text, details = speech_service.transcribe_with_fallback(
        contents,
        filename,
        language=language,
        column_names=cols,
    )
    if not success:
        total_ms = round((time.perf_counter() - t_req) * 1000, 2)
        diagnostics = _build_voice_diagnostics(
            request_id=request_id,
            audio_size_bytes=len(contents),
            mime_type=mime_type,
            audio_duration_ms=duration_ms,
            details=details,
            raw_transcript="",
            command_response=None,
            latency_ms=total_ms,
        )
        voice_logger.warning(
            "VOICE_FAIL req=%s size=%d mime=%s dur_ms=%s gemini_called=%s gemini_status=%s reason=%s err=%s total_ms=%.2f",
            request_id,
            len(contents),
            mime_type,
            duration_ms,
            diagnostics["gemini_called"],
            diagnostics["gemini_status"],
            diagnostics["fallback_reason"],
            details.get("error"),
            total_ms,
        )
        return {
            "success": False,
            "transcribed_text": "",
            "details": details,
            "diagnostics": diagnostics,
            "message": details.get("message", "Could not transcribe voice input."),
            "command_response": None,
            "uncertain": False,
            "timings_ms": {"upload_read_ms": upload_ms, "total_endpoint_ms": total_ms},
        }

    is_uncertain = bool(details.get("is_uncertain"))
    command_response = None
    if auto_execute and not is_uncertain:
        ctx = {"selected_chart_id": selected_chart_id} if selected_chart_id is not None else None
        command_response = dashboard_service.process_command(
            session, text, source="voice", context_override=ctx
        )

    total_ms = round((time.perf_counter() - t_req) * 1000, 2)
    timings = {
        "upload_read_ms": upload_ms,
        **(details.get("timings_ms") or {}),
        **(command_response.timings_ms or {} if command_response else {}),
        "total_endpoint_ms": total_ms,
    }
    diagnostics = _build_voice_diagnostics(
        request_id=request_id,
        audio_size_bytes=len(contents),
        mime_type=mime_type,
        audio_duration_ms=duration_ms,
        details=details,
        raw_transcript=text,
        command_response=command_response,
        latency_ms=total_ms,
    )
    voice_logger.info(
        "VOICE_DONE req=%s size=%d mime=%s dur_ms=%s provider=%s model=%s gemini_called=%s gemini_status=%s fallback=%s reason=%s lang=%s raw=%r norm=%r intent=%s cols=%s uncertain=%s total_ms=%.2f",
        request_id,
        len(contents),
        mime_type,
        duration_ms,
        diagnostics["asr_provider"],
        diagnostics["model"],
        diagnostics["gemini_called"],
        diagnostics["gemini_status"],
        diagnostics["fallback_used"],
        diagnostics["fallback_reason"],
        diagnostics["detected_language"],
        text,
        diagnostics["normalized_transcript"],
        diagnostics["intent"],
        diagnostics["extracted_columns"],
        is_uncertain,
        total_ms,
    )

    return {
        "success": True,
        "transcribed_text": text,
        "details": details,
        "diagnostics": diagnostics,
        "uncertain": is_uncertain,
        "command_response": command_response,
        "timings_ms": timings,
    }


@router.get("/status")
def voice_status():
    return speech_service.get_status()


@router.get("/test-gemini")
def test_gemini_connection():
    """Live API connectivity and transcription verification for Gemini."""
    res = gemini_transcription_service.test_connection()
    voice_logger.info(
        "GEMINI_TEST configured=%s available=%s success=%s model=%s status=%s err=%s",
        res.get("api_key_configured"),
        res.get("model_available"),
        res.get("api_request_success"),
        res.get("model"),
        res.get("gemini_status"),
        res.get("error"),
    )
    return res


@router.post("/transcribe")
async def transcribe_voice(
    file: UploadFile = File(...),
    language: Optional[str] = Form(None),
    session_id: Optional[str] = Form(None),
):
    return await handle_transcribe_request(file=file, language=language, session_id=session_id)


@router.post("/command")
async def execute_voice_command(
    session_id: str = Form(...),
    file: UploadFile = File(...),
    language: Optional[str] = Form(None),
    auto_execute: bool = Form(True),
    selected_chart_id: Optional[str] = Form(None),
):
    return await handle_voice_command_request(
        session_id=session_id,
        file=file,
        language=language,
        auto_execute=auto_execute,
        selected_chart_id=selected_chart_id,
    )
