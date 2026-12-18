from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings

from app.core.config import Settings, get_settings


class AIConfigurationError(RuntimeError):
    """Raised when required Google Gemini environment variables are missing."""


def get_gemini_chat_model(settings: Settings | None = None) -> ChatGoogleGenerativeAI:
    cfg = settings or get_settings()
    if not cfg.GOOGLE_API_KEY:
        raise AIConfigurationError(
            "GOOGLE_API_KEY is not configured. Set it in backend/.env to enable Gemini extraction."
        )
    if not cfg.GOOGLE_MODEL:
        raise AIConfigurationError(
            "GOOGLE_MODEL is not configured. Specify the Gemini model name in backend/.env."
        )
    return ChatGoogleGenerativeAI(
        model=cfg.GOOGLE_MODEL,
        google_api_key=cfg.GOOGLE_API_KEY,
        temperature=0.0,
        max_retries=0,
        timeout=15.0,
    )


def get_gemini_embeddings(settings: Settings | None = None) -> GoogleGenerativeAIEmbeddings:
    cfg = settings or get_settings()
    if not cfg.GOOGLE_API_KEY:
        raise AIConfigurationError(
            "GOOGLE_API_KEY is not configured. Set it in backend/.env to enable embeddings."
        )
    if not cfg.GOOGLE_EMBEDDING_MODEL:
        raise AIConfigurationError(
            "GOOGLE_EMBEDDING_MODEL is not configured. Specify an embedding model in backend/.env."
        )
    return GoogleGenerativeAIEmbeddings(
        model=cfg.GOOGLE_EMBEDDING_MODEL,
        google_api_key=cfg.GOOGLE_API_KEY,
    )
