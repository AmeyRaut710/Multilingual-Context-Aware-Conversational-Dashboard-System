import os
from pydantic_settings import BaseSettings

try:
    from dotenv import load_dotenv
    _BACKEND_ENV = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
    if os.path.isfile(_BACKEND_ENV):
        load_dotenv(_BACKEND_ENV, override=False)
except Exception:
    pass


class Settings(BaseSettings):
    APP_NAME: str = "Multilingual Conversational Dashboard System"
    VERSION: str = "1.0.0"
    DEBUG: bool = True
    SESSION_TTL_MINUTES: int = 60
    MAX_UPLOAD_SIZE_MB: int = 50
    WHISPER_MODEL_SIZE: str = "small"  # multilingual: tiny, base, small, medium
    GEMINI_API_KEY: str = ""
    GEMINI_TRANSCRIPTION_MODEL: str = "gemini-transcribe-1"
    GEMINI_AUDIO_FALLBACK_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_TIMEOUT_SECONDS: int = 20
    MAX_VOICE_AUDIO_BYTES: int = 10 * 1024 * 1024
    CORS_ORIGINS: list = ["*"]

    class Config:
        env_file = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
        extra = "ignore"


settings = Settings()
