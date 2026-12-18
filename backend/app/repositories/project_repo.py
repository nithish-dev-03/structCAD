from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Document, Project
from app.models.workflow import GeneratedDrawing


class ProjectRepository:
    """Data access layer for projects enforcing strict owner_id scoping."""

    @staticmethod
    async def list_for_user(db: AsyncSession, owner_id: str) -> list[dict]:
        rows = (
            await db.scalars(
                select(Project)
                .where(Project.owner_id == owner_id)
                .order_by(Project.updated_at.desc())
            )
        ).all()

        results: list[dict] = []
        for proj in rows:
            doc_count = (
                await db.scalar(
                    select(func.count(Document.id)).where(
                        Document.project_id == proj.id,
                        Document.owner_id == owner_id,
                    )
                )
                or 0
            )
            gen_count = (
                await db.scalar(
                    select(func.count(GeneratedDrawing.id)).where(
                        GeneratedDrawing.project_id == proj.id,
                        GeneratedDrawing.owner_id == owner_id,
                    )
                )
                or 0
            )
            results.append(
                {
                    "project": proj,
                    "document_count": doc_count,
                    "generation_count": gen_count,
                }
            )
        return results

    @staticmethod
    async def get_owned(db: AsyncSession, project_id: str, owner_id: str) -> Project:
        project = await db.scalar(
            select(Project).where(Project.id == project_id, Project.owner_id == owner_id)
        )
        if not project:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project not found or access denied.",
            )
        return project

    @staticmethod
    async def get_owned_document(
        db: AsyncSession, document_id: str, owner_id: str
    ) -> Document:
        document = await db.scalar(
            select(Document).where(Document.id == document_id, Document.owner_id == owner_id)
        )
        if not document:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document not found or access denied.",
            )
        return document
