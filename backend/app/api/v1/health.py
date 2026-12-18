from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.db.session import get_db
from app.models.user import User
from app.schemas.engineering import SystemConfigStatus

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("/live")
async def liveness():
    return {"status": "alive"}


@router.get("/ready")
async def readiness(db: AsyncSession = Depends(get_db)):
    try:
        await db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "connected"}
    except Exception as exc:
        return {"status": "degraded", "database": str(exc)}


@router.get("/config-status", response_model=SystemConfigStatus)
async def get_config_status(
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return non-secret configuration diagnostics for the Settings workspace."""
    settings = get_settings()
    db_status = "connected"
    pgvector_enabled = False
    try:
        await db.execute(text("SELECT 1"))
        if db.bind and db.bind.dialect.name == "postgresql":
            ext = await db.scalar(
                text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            )
            pgvector_enabled = bool(ext)
    except Exception:
        db_status = "unavailable"

    return SystemConfigStatus(
        app_name=settings.APP_NAME,
        environment=settings.APP_ENV,
        ai_configured=bool(settings.GOOGLE_API_KEY and settings.GOOGLE_MODEL),
        model_name=settings.GOOGLE_MODEL or None,
        embedding_model_name=settings.GOOGLE_EMBEDDING_MODEL or None,
        database_status=db_status,
        pgvector_enabled=pgvector_enabled,
        max_upload_size_mb=settings.MAX_UPLOAD_SIZE_MB,
    )
