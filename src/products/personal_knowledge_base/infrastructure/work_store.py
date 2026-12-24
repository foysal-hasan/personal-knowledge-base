"""Imports, answers, reports and judgements in Postgres. Each belongs to the person who asked for it, and every
query contains OWN. API keys share theirs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from products.personal_knowledge_base.domain.notes import (
    Import,
    Report,
    SavedAnswer,
    Verdict,
    Viewer,
    WorkStatus,
)

from .base import ViewerQueries
from .note_store import NOTES, VISIBLE, PostgresIndex, PostgresNotes

OWN = "org_id = %(org)s AND user_id IS NOT DISTINCT FROM %(me)s::uuid"
IMPORT = "id, status, shared, remove_missing, result, error, created_at"
ANSWER = "id, question, status, result, error, created_at"
VERDICT = "key, run, status, pair, result, error"
MAX_IMPORTS, MAX_ANSWERS, MAX_DISMISSED, MAX_VERDICTS = 20, 500, 5000, 500


class PostgresWork(ViewerQueries):
    async def _keep_newest(self, table: str, limit: int) -> None:
        await self._count(
            f"""DELETE FROM personal_knowledge_base_{table} WHERE {OWN} AND id IN
                  (SELECT id FROM personal_knowledge_base_{table} WHERE {OWN} ORDER BY id DESC OFFSET %(keep)s)""",  # noqa: S608
            keep=limit,
        )

    # Imports

    async def start_import(
        self, notes: Mapping[str, str], skipped: Mapping[str, str], shared: bool, remove_missing: bool
    ) -> UUID | None:
        row = await self._one(
            """INSERT INTO personal_knowledge_base_imports (org_id, user_id, files, shared, remove_missing, result)
               VALUES (%(org)s, %(me)s, %(files)s, %(shared)s, %(remove)s, %(result)s)
               ON CONFLICT (org_id, user_id) WHERE status = 'working' DO NOTHING RETURNING id""",
            files=Jsonb(dict(notes)), shared=shared, remove=remove_missing, result=Jsonb({"skipped": dict(skipped)}),
        )
        if row is None:
            return None
        await self._keep_newest("imports", MAX_IMPORTS)
        return row["id"]

    async def imported_files(self, import_id: UUID) -> Mapping[str, str] | None:
        row = await self._one(
            f"""SELECT files FROM personal_knowledge_base_imports
                WHERE {OWN} AND id = %(id)s AND status = 'working' FOR UPDATE""",  # noqa: S608
            id=import_id,
        )
        return row["files"] if row else None

    async def import_state(self, import_id: UUID) -> Import | None:
        row = await self._one(
            f"SELECT {IMPORT} FROM personal_knowledge_base_imports WHERE {OWN} AND id = %(id)s", id=import_id  # noqa: S608
        )
        return Import(**_typed(row)) if row else None

    async def finish_import(
        self, import_id: UUID, status: WorkStatus, counts: Mapping[str, int], error: str | None = None
    ) -> None:
        await self._count(
            f"""UPDATE personal_knowledge_base_imports SET status = %(status)s, result = result || %(counts)s,
                  error = %(error)s, files = NULL WHERE {OWN} AND id = %(id)s AND status = 'working'""",  # noqa: S608
            id=import_id, status=status.value, counts=Jsonb(dict(counts)), error=error,
        )

    # Answers

    async def add_answer(self, question: str) -> UUID:
        row = await self._one(
            """INSERT INTO personal_knowledge_base_answers (org_id, user_id, question)
               VALUES (%(org)s, %(me)s, %(question)s) RETURNING id""",
            question=question,
        )
        assert row is not None  # noqa: S101
        await self._keep_newest("answers", MAX_ANSWERS)
        return row["id"]

    async def answer(self, answer_id: UUID) -> SavedAnswer | None:
        row = await self._one(
            f"SELECT {ANSWER} FROM personal_knowledge_base_answers WHERE {OWN} AND id = %(id)s", id=answer_id  # noqa: S608
        )
        return SavedAnswer(**_typed(row)) if row else None

    async def answers(self, before: UUID | None, limit: int) -> list[SavedAnswer]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT {ANSWER} FROM personal_knowledge_base_answers WHERE {OWN}{older}
                ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [SavedAnswer(**_typed(r)) for r in rows]

    async def finish_answer(
        self, answer_id: UUID, status: WorkStatus, result: Mapping[str, Any], error: str | None = None
    ) -> None:
        await self._count(
            f"""UPDATE personal_knowledge_base_answers SET status = %(status)s, result = %(result)s, error = %(error)s
                WHERE {OWN} AND id = %(id)s AND status = 'working'""",  # noqa: S608
            id=answer_id, status=status.value, result=Jsonb(dict(result)), error=error,
        )

    async def delete_answer(self, answer_id: UUID) -> bool:
        return await self._count(
            f"DELETE FROM personal_knowledge_base_answers WHERE {OWN} AND id = %(id)s", id=answer_id  # noqa: S608
        ) > 0

    # The report

    async def start_report(self) -> int | None:
        """The earlier result stays readable until the new one is ready."""
        row = await self._one(
            """INSERT INTO personal_knowledge_base_reports AS r (org_id, user_id) VALUES (%(org)s, %(me)s)
               ON CONFLICT (org_id, user_id) DO UPDATE SET run = r.run + 1, status = 'working', error = NULL,
                 started_at = now()
               WHERE r.status <> 'working' RETURNING run"""
        )
        return row["run"] if row else None

    async def report(self) -> Report | None:
        row = await self._one(
            f"""SELECT run, status, result, error, looked_at,
                       EXISTS (SELECT FROM {NOTES} WHERE n.org_id = %(org)s AND n.updated_at > looked_at AND {VISIBLE})
                         AS outdated
                FROM personal_knowledge_base_reports WHERE {OWN}"""  # noqa: S608
        )
        return Report(**_typed(row)) if row else None

    async def finish_report(
        self, run: int, status: WorkStatus, result: Mapping[str, Any], error: str | None = None
    ) -> None:
        await self._count(
            f"""UPDATE personal_knowledge_base_reports SET status = %(status)s, error = %(error)s,
                  result = CASE WHEN %(ready)s THEN %(result)s ELSE result END,
                  looked_at = CASE WHEN %(ready)s THEN started_at ELSE looked_at END
                WHERE {OWN} AND run = %(run)s AND status = 'working'""",  # noqa: S608
            run=run, status=status.value, error=error, ready=status is WorkStatus.READY, result=Jsonb(dict(result)),
        )

    async def dismiss(self, key: str) -> None:
        await self._count(
            f"""INSERT INTO personal_knowledge_base_dismissed (org_id, user_id, key)
                SELECT %(org)s, %(me)s::uuid, %(key)s
                WHERE (SELECT count(*) FROM personal_knowledge_base_dismissed WHERE {OWN}) < %(most)s
                ON CONFLICT DO NOTHING""",  # noqa: S608
            key=key, most=MAX_DISMISSED,
        )

    async def dismissed(self) -> set[str]:
        rows = await self._all(f"SELECT key FROM personal_knowledge_base_dismissed WHERE {OWN}")  # noqa: S608
        return {r["key"] for r in rows}

    # Judgements of conflicts

    async def start_verdict(self, key: str, pair: Mapping[str, Any]) -> int | None:
        row = await self._one(
            """INSERT INTO personal_knowledge_base_verdicts AS v (org_id, user_id, key, pair)
               VALUES (%(org)s, %(me)s, %(key)s, %(pair)s)
               ON CONFLICT (org_id, user_id, key) DO UPDATE SET run = v.run + 1, status = 'working', error = NULL,
                 result = '{}', pair = EXCLUDED.pair
               WHERE v.status <> 'working' RETURNING run""",
            key=key, pair=Jsonb(dict(pair)),
        )
        if row and row["run"] == 1:
            await self._keep_newest("verdicts", MAX_VERDICTS)
        return row["run"] if row else None

    async def verdict(self, key: str) -> Verdict | None:
        return next(iter(await self.verdicts([key])), None)

    async def verdicts(self, keys: Collection[str]) -> list[Verdict]:
        rows = await self._all(
            f"SELECT {VERDICT} FROM personal_knowledge_base_verdicts WHERE {OWN} AND key = ANY(%(keys)s::text[])",  # noqa: S608
            keys=list(keys),
        )
        return [Verdict(**_typed(r)) for r in rows]

    async def finish_verdict(
        self, key: str, run: int, status: WorkStatus, result: Mapping[str, Any], error: str | None = None
    ) -> None:
        await self._count(
            f"""UPDATE personal_knowledge_base_verdicts SET status = %(status)s, result = %(result)s, error = %(error)s
                WHERE {OWN} AND key = %(key)s AND run = %(run)s AND status = 'working'""",  # noqa: S608
            key=key, run=run, status=status.value, result=Jsonb(dict(result)), error=error,
        )


def _typed(row: Row) -> Row:
    return row | {"status": WorkStatus(row["status"])}


@dataclass(frozen=True)
class Session:
    notes: PostgresNotes
    index: PostgresIndex
    work: PostgresWork
    jobs: PostgresJobs


class PostgresUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, viewer: Viewer) -> AsyncIterator[Session]:
        async with self._database.transaction(viewer.org_id) as db:
            yield Session(
                PostgresNotes(db, viewer), PostgresIndex(db, viewer), PostgresWork(db, viewer), PostgresJobs(db)
            )
