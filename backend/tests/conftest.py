import os
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.api.deps import (
    get_document_classifier_dep,
    get_extractor_dep,
    get_ocr_provider_dep,
    get_vector_store_dep,
)
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_engine, reset_engine
from app.document_processors.base import UnavailableOCRProvider
from app.document_processors.classifier import HeuristicDocumentClassifier
from app.embeddings.vector_store import ProjectVectorStore
from app.extraction.service import DeterministicTextFallbackExtractor


class _NoOpMockEmbeddingProvider:
    model_name = "mock-gemini-embedding"

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t) % 7 + 1), 0.5, 0.25] for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.5, 0.25]


@pytest_asyncio.fixture()
async def test_client(tmp_path: Path):
    db_file = tmp_path / "test_structural_cad.db"
    upload_dir = tmp_path / "uploads"
    generated_dir = tmp_path / "generated"
    upload_dir.mkdir()
    generated_dir.mkdir()

    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_file}"
    os.environ["UPLOAD_DIR"] = str(upload_dir)
    os.environ["GENERATED_DIR"] = str(generated_dir)
    os.environ["JWT_SECRET_KEY"] = "test-jwt-secret-key-at-least-32-chars"
    os.environ["GOOGLE_API_KEY"] = "AIzaSyTestFakeKeyDoNotLeak1234567890"
    os.environ["GOOGLE_MODEL"] = "gemini-test-model"
    os.environ["GOOGLE_EMBEDDING_MODEL"] = "text-embedding-test"

    get_settings.cache_clear()
    reset_engine()

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_extractor_dep] = lambda: DeterministicTextFallbackExtractor()
    app.dependency_overrides[get_vector_store_dep] = lambda: ProjectVectorStore(
        provider=_NoOpMockEmbeddingProvider()
    )
    app.dependency_overrides[get_ocr_provider_dep] = lambda: UnavailableOCRProvider()
    app.dependency_overrides[get_document_classifier_dep] = lambda: HeuristicDocumentClassifier()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client

    await engine.dispose()
    reset_engine()
    get_settings.cache_clear()
