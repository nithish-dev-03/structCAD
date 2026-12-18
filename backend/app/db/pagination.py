from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.pagination import PaginationMeta


async def paginate_scalars(
    db: AsyncSession,
    *,
    stmt: Select[Any],
    page: int,
    page_size: int,
) -> tuple[list[Any], PaginationMeta]:
    """Execute SQL COUNT(*) and LIMIT/OFFSET slice without loading unrequested rows."""
    count_subq = stmt.order_by(None).subquery()
    total_items = int((await db.scalar(select(func.count()).select_from(count_subq))) or 0)
    offset = (page - 1) * page_size
    rows = list((await db.scalars(stmt.limit(page_size).offset(offset))).all())
    meta = PaginationMeta.build(page=page, page_size=page_size, total_items=total_items)
    return rows, meta
