from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import AuditLog


async def record_audit_log(
    db: AsyncSession,
    *,
    user_id: str,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    project_id: str | None = None,
    details: str = "",
) -> AuditLog:
    entry = AuditLog(
        user_id=user_id,
        project_id=project_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
        created_at=datetime.now(timezone.utc),
    )
    db.add(entry)
    await db.flush()
    return entry
