from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    APP_NAME: str = "Structural CAD Automation"
    APP_ENV: str = "development"
    DEBUG: bool = True

    DATABASE_URL: str = Field(
        default="postgresql+asyncpg://user:password@localhost:5432/structural_cad",
        description="Async SQLAlchemy database URL supporting PostgreSQL + pgvector.",
    )

    GOOGLE_API_KEY: str = Field(default="", description="Google GenAI API key.")
    GOOGLE_MODEL: str = Field(
        default="", description="User-configured Google Gemini model identifier."
    )
    GOOGLE_EMBEDDING_MODEL: str = Field(
        default="", description="User-configured Google Gemini embedding model identifier."
    )
    EMBEDDING_DIMENSION: int | None = Field(
        default=None,
        description="Optional explicit embedding vector dimension matching GOOGLE_EMBEDDING_MODEL.",
    )

    JWT_SECRET_KEY: str = Field(
        default="dev-insecure-secret-key-change-in-production-min-32-chars",
        min_length=16,
    )
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    UPLOAD_DIR: str = "storage/uploads"
    GENERATED_DIR: str = "storage/generated"
    MAX_UPLOAD_SIZE_MB: int = 100
    BULK_EXTRACTION_MAX_RECORDS: int = 50000
    BULK_EXTRACTION_CHUNK_SIZE: int = 500
    DEFAULT_PAGE_SIZE: int = 25
    MAX_PAGE_SIZE: int = 500
    GEMINI_TIMEOUT_SECONDS: float = 45.0
    GEMINI_MAX_RETRIES: int = 2
    GEMINI_MAX_CONCURRENCY: int = 3
    EXTRACTION_CHUNK_CHAR_LIMIT: int = 14000
    EXTRACTION_PROMPT_VERSION: str = "v2.0"

    CORS_ORIGINS: str = "http://localhost:5173"

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value or "://" not in value:
            raise ValueError("DATABASE_URL must be a valid SQLAlchemy database URL.")
        return value

    @field_validator("JWT_SECRET_KEY")
    @classmethod
    def validate_jwt_secret(cls, value: str) -> str:
        if len(value.strip()) < 16:
            raise ValueError("JWT_SECRET_KEY must be at least 16 characters long.")
        return value

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def upload_path(self) -> Path:
        path = Path(self.UPLOAD_DIR)
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    @property
    def generated_path(self) -> Path:
        path = Path(self.GENERATED_DIR)
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    @property
    def max_upload_size_bytes(self) -> int:
        return self.MAX_UPLOAD_SIZE_MB * 1024 * 1024

    def validate_startup_configuration(self) -> dict[str, str]:
        """Validate critical environment variables without leaking secrets."""
        warnings: dict[str, str] = {}
        if self.APP_ENV == "production" and "change-in-production" in self.JWT_SECRET_KEY:
            raise RuntimeError("JWT_SECRET_KEY must be overridden in production environment.")
        if not self.GOOGLE_API_KEY:
            warnings["GOOGLE_API_KEY"] = "Not set; AI extraction will fall back or require key."
        if not self.GOOGLE_MODEL:
            warnings["GOOGLE_MODEL"] = "Not set; configure GOOGLE_MODEL to enable Gemini LLM calls."
        if not self.GOOGLE_EMBEDDING_MODEL:
            warnings["GOOGLE_EMBEDDING_MODEL"] = (
                "Not set; configure GOOGLE_EMBEDDING_MODEL to enable vector embeddings."
            )
        return warnings


@lru_cache
def get_settings() -> Settings:
    return Settings()
