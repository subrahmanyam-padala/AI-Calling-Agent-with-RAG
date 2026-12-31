from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

SECRETS_DIR = Path("/run/secrets")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True,
        secrets_dir=SECRETS_DIR if SECRETS_DIR.is_dir() else None, env_ignore_empty=True,
    )

    database_url: SecretStr
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    rag_chunk_size: int = Field(default=600, ge=128, le=1200)
    rag_chunk_overlap: int = Field(default=80, ge=0)
    rag_min_similarity: float = Field(default=0.64, gt=0, le=1)
    rag_model_cache: Path = Path(".model-cache")
    rag_answer_provider: Literal["local", "gemini"] = "local"
    agent_router: Literal["local", "gemini"] = "local"
    agent_knowledge_timeout_seconds: float = Field(default=15, gt=0, le=60)
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(default="gemini-3.1-flash-lite", min_length=1)
    voice_stt_provider: Literal["disabled", "mock", "vosk", "faster_whisper", "deepgram"] = "disabled"
    voice_tts_provider: Literal["browser", "mock", "elevenlabs"] = "browser"
    voice_tts_language: str | None = Field(default=None, pattern=r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}$")
    voice_allowed_origins: str = "http://127.0.0.1:5173,http://localhost:5173"
    voice_vosk_model: Path = Path(".model-cache/vosk-model-small-en-us-0.15")
    voice_whisper_model: Path = Path(".model-cache/faster-whisper-base.en")
    voice_whisper_review_model: Path | None = None
    voice_whisper_cpu_threads: int = Field(default=4, ge=1, le=16)
    voice_min_confidence: float = Field(default=0.68, ge=0, le=1)
    voice_log_transcript_text: bool = False
    deepgram_api_key: SecretStr | None = None
    deepgram_model: str = "nova-3"
    deepgram_language: str = Field(default="en", pattern=r"^[a-z]{2,3}(?:-[A-Z]{2})?$")
    elevenlabs_api_key: SecretStr | None = None
    elevenlabs_voice_id: str = Field(default="", pattern=r"^[A-Za-z0-9_-]{0,80}$")
    elevenlabs_model: str = "eleven_flash_v2_5"
    admin_password: SecretStr | None = None
    admin_cookie_secure: bool = False
    conversation_retention_days: int = Field(default=30, ge=1, le=3650)
    public_voice_enabled: bool = True

    @model_validator(mode="after")
    def validate_rag_settings(self) -> "Settings":
        if self.rag_chunk_overlap >= self.rag_chunk_size:
            raise ValueError("RAG_CHUNK_OVERLAP must be smaller than RAG_CHUNK_SIZE")
        if "gemini" in (self.rag_answer_provider, self.agent_router) and not self.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required when a Gemini provider is enabled")
        return self

    @model_validator(mode="after")
    def validate_voice_settings(self) -> "Settings":
        if self.voice_stt_provider == "deepgram" and not self.deepgram_api_key:
            raise ValueError("DEEPGRAM_API_KEY is required for Deepgram")
        if self.voice_tts_provider == "elevenlabs" and not (self.elevenlabs_api_key and self.elevenlabs_voice_id):
            raise ValueError("ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID are required for ElevenLabs")
        return self

    @field_validator("admin_password")
    @classmethod
    def validate_admin_password(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not 16 <= len(value.get_secret_value()) <= 256:
            raise ValueError("ADMIN_PASSWORD must contain 16 to 256 characters")
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
        except ArgumentError:
            raise ValueError("DATABASE_URL must be a PostgreSQL connection URL") from None
        if url.drivername != "postgresql+psycopg" or not url.database:
            raise ValueError("DATABASE_URL must use postgresql+psycopg and name a database")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
