import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.session import get_db
from app.document_processors.base import CompositeOCRProvider, OCRProvider
from app.document_processors.classifier import DocumentClassifier, GeminiDocumentClassifier
from app.embeddings.vector_store import ProjectVectorStore
from app.extraction.service import StructuralExtractor, get_default_extractor
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
        )
    try:
        payload = decode_token(credentials.credentials, expected_type="access")
        user_id = payload.get("sub")
        if not user_id:
            raise jwt.InvalidTokenError("Missing subject.")
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
        ) from exc

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user account is inactive or missing.",
        )
    return user


def get_extractor_dep() -> StructuralExtractor:
    return get_default_extractor()


def get_vector_store_dep() -> ProjectVectorStore:
    return ProjectVectorStore()


def get_ocr_provider_dep() -> OCRProvider:
    return CompositeOCRProvider()


def get_document_classifier_dep() -> DocumentClassifier:
    return GeminiDocumentClassifier()

