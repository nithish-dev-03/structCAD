import logging
import math
from typing import Protocol

from pgvector.sqlalchemy import Vector
from sqlalchemy import select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.integrations.google_genai.client import AIConfigurationError, get_gemini_embeddings
from app.models.project import Document, DocumentChunk, EmbeddingRecord

logger = logging.getLogger(__name__)


class EmbeddingProvider(Protocol):
    model_name: str

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        ...

    async def embed_query(self, text: str) -> list[float]:
        ...


class GeminiEmbeddingProvider:
    def __init__(self) -> None:
        settings = get_settings()
        self.model_name = settings.GOOGLE_EMBEDDING_MODEL
        self._client = get_gemini_embeddings(settings)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._client.aembed_documents(texts)

    async def embed_query(self, text: str) -> list[float]:
        return await self._client.aembed_query(text)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class ProjectVectorStore:
    """User- and project-scoped vector indexing and semantic retrieval using pgvector."""

    def __init__(self, provider: EmbeddingProvider | None = None) -> None:
        self._provider = provider

    def _get_provider(self) -> EmbeddingProvider | None:
        if self._provider is not None:
            return self._provider
        try:
            return GeminiEmbeddingProvider()
        except AIConfigurationError:
            return None

    async def index_project_chunks(
        self, db: AsyncSession, *, project_id: str, owner_id: str
    ) -> int:
        provider = self._get_provider()
        if provider is None:
            return 0

        existing_chunk_ids = set(
            (
                await db.scalars(
                    select(EmbeddingRecord.chunk_id).where(
                        EmbeddingRecord.project_id == project_id,
                        EmbeddingRecord.owner_id == owner_id,
                    )
                )
            ).all()
        )
        chunks = (
            await db.scalars(
                select(DocumentChunk).where(
                    DocumentChunk.project_id == project_id,
                    DocumentChunk.owner_id == owner_id,
                )
            )
        ).all()
        pending = [c for c in chunks if c.id not in existing_chunk_ids and c.content.strip()]
        if not pending:
            return 0

        try:
            vectors = await provider.embed_documents([c.content for c in pending])
        except Exception as exc:
            logger.warning("Gemini chunk embedding failed (%s); skipping vector indexing.", exc)
            return 0

        for chunk, vec in zip(pending, vectors):
            db.add(
                EmbeddingRecord(
                    project_id=project_id,
                    owner_id=owner_id,
                    chunk_id=chunk.id,
                    model_name=provider.model_name,
                    dimension=len(vec),
                    vector=vec,
                )
            )
        await db.flush()
        return len(pending)

    async def _keyword_fallback(
        self,
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        top_k: int,
        category_filter: str | None = None,
    ) -> list[dict]:
        stmt = (
            select(DocumentChunk, Document)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.project_id == project_id,
                DocumentChunk.owner_id == owner_id,
                Document.processing_status == "parsed",
            )
        )
        if category_filter:
            stmt = stmt.where(Document.category == category_filter)
        rows = (await db.execute(stmt.order_by(Document.updated_at.desc()).limit(top_k))).all()
        if not rows:
            # Fallback without category/status filter if needed
            rows = (
                await db.execute(
                    select(DocumentChunk, Document)
                    .join(Document, Document.id == DocumentChunk.document_id)
                    .where(
                        DocumentChunk.project_id == project_id,
                        DocumentChunk.owner_id == owner_id,
                    )
                    .limit(top_k)
                )
            ).all()
        return [
            {
                "chunk_id": chunk.id,
                "document_id": doc.id,
                "filename": doc.filename,
                "category": doc.category,
                "source_reference": chunk.source_reference,
                "content": chunk.content[:400],
                "score": None,
            }
            for chunk, doc in rows
        ]

    async def search_similar_chunks(
        self,
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        query: str,
        top_k: int = 4,
        category_filter: str | None = None,
    ) -> list[dict]:
        """Retrieve relevant project chunks strictly scoped by project_id AND owner_id."""
        provider = self._get_provider()
        if provider is None:
            return await self._keyword_fallback(
                db,
                project_id=project_id,
                owner_id=owner_id,
                top_k=top_k,
                category_filter=category_filter,
            )

        try:
            query_vec = await provider.embed_query(query)
        except Exception as exc:
            logger.warning("Gemini query embedding failed (%s); using keyword fallback.", exc)
            return await self._keyword_fallback(
                db,
                project_id=project_id,
                owner_id=owner_id,
                top_k=top_k,
                category_filter=category_filter,
            )
        dialect_name = db.bind.dialect.name if db.bind else "sqlite"

        if dialect_name == "postgresql":
            try:
                stmt = (
                    select(
                        DocumentChunk,
                        Document,
                        type_coerce(EmbeddingRecord.vector, Vector)
                        .cosine_distance(query_vec)
                        .label("distance"),
                    )
                    .join(EmbeddingRecord, EmbeddingRecord.chunk_id == DocumentChunk.id)
                    .join(Document, Document.id == DocumentChunk.document_id)
                    .where(
                        EmbeddingRecord.project_id == project_id,
                        EmbeddingRecord.owner_id == owner_id,
                        Document.processing_status == "parsed",
                    )
                )
                if category_filter:
                    stmt = stmt.where(Document.category == category_filter)
                stmt = stmt.order_by("distance").limit(top_k)
                result = await db.execute(stmt)
                hits = [
                    {
                        "chunk_id": chunk.id,
                        "document_id": doc.id,
                        "filename": doc.filename,
                        "category": doc.category,
                        "source_reference": chunk.source_reference,
                        "content": chunk.content[:400],
                        "score": round(1.0 - float(distance), 4),
                    }
                    for chunk, doc, distance in result.all()
                ]
                if hits:
                    return hits
            except Exception as exc:
                logger.warning("pgvector similarity query failed (%s); using keyword fallback.", exc)
            return await self._keyword_fallback(
                db,
                project_id=project_id,
                owner_id=owner_id,
                top_k=top_k,
                category_filter=category_filter,
            )

        # SQLite unit test fallback: still strictly scoped by project_id + owner_id
        stmt = (
            select(DocumentChunk, EmbeddingRecord, Document)
            .join(EmbeddingRecord, EmbeddingRecord.chunk_id == DocumentChunk.id)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                EmbeddingRecord.project_id == project_id,
                EmbeddingRecord.owner_id == owner_id,
            )
        )
        if category_filter:
            stmt = stmt.where(Document.category == category_filter)
        rows = (await db.execute(stmt)).all()
        scored = [
            {
                "chunk_id": chunk.id,
                "document_id": doc.id,
                "filename": doc.filename,
                "category": doc.category,
                "source_reference": chunk.source_reference,
                "content": chunk.content[:400],
                "score": round(_cosine_similarity(query_vec, emb.vector), 4),
            }
            for chunk, emb, doc in rows
        ]
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]
