"""Running queries for one viewer."""

from __future__ import annotations

from foundation.infrastructure.database import Connection, Row
from products.personal_knowledge_base.domain.notes import Viewer


class ViewerQueries:
    """Every query can use `org`, `me` and `admin`, and must name the organization."""

    def __init__(self, connection: Connection, viewer: Viewer):
        self._db, self._viewer = connection, viewer
        self._who = {"org": viewer.org_id, "me": viewer.user_id, "admin": viewer.is_admin}

    async def _all(self, sql: str, **values: object) -> list[Row]:
        return await (await self._db.execute(sql, {**self._who, **values})).fetchall()

    async def _one(self, sql: str, **values: object) -> Row | None:
        return await (await self._db.execute(sql, {**self._who, **values})).fetchone()

    async def _count(self, sql: str, **values: object) -> int:
        return (await self._db.execute(sql, {**self._who, **values})).rowcount
