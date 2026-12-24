"""Notes and their passages in Postgres.

Row-level security separates organizations. Inside an organization, VISIBLE decides who may read a note, and every
query that returns something from a note contains it."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from pgvector import Vector

from products.personal_knowledge_base.domain.markdown import ParsedNote
from products.personal_knowledge_base.domain.notes import FullNote, Note, NoteInfo, NoteLinks, StoredPassage
from products.personal_knowledge_base.domain.ranking import (
    Corpus,
    KeywordMatch,
    index_text,
    note_text,
    passage_text,
)

from .base import ViewerQueries

VISIBLE = "(n.shared OR n.author_id = %(me)s::uuid)"
MINE = "(CASE WHEN %(me)s::uuid IS NULL THEN n.from_key ELSE n.author_id IS NOT DISTINCT FROM %(me)s::uuid END)"
EDITABLE = f"({MINE} OR (n.shared AND %(admin)s))"
NOTES = "personal_knowledge_base_notes n"
PASSAGES = f"personal_knowledge_base_passages p JOIN {NOTES} ON n.org_id = p.org_id AND n.id = p.note_id"
# The notes are found once, before the passages. A join could go wrong for a customer who has just added thousands
# of notes, while Postgres still plans for a handful.
_VISIBLE_NOTES = f"SELECT n.id FROM {NOTES} WHERE n.org_id = %(org)s AND {VISIBLE}"  # noqa: S608
IN_VISIBLE_NOTE = f"p.note_id = ANY(ARRAY({_VISIBLE_NOTES}))"
IN_SEARCHED_NOTE = (
    f"p.note_id = ANY(ARRAY({_VISIBLE_NOTES} AND (%(tag)s::text IS NULL OR %(tag)s = ANY(n.tags))))"
)
SCAN = "personal_knowledge_base_passages p"
INFO = f"n.id, n.path, n.title, n.tags, n.noted_on, n.shared, {MINE} AS mine, n.author, n.updated_at"
LINKS = f"n.id, n.path, n.title, n.aliases, n.links, {MINE} AS mine"
MAX_VECTORS = 2000


class PostgresNotes(ViewerQueries):
    async def plan(self) -> str:
        row = await self._one("SELECT plan FROM organizations WHERE id = %(org)s")
        return row["plan"] if row else "free"

    async def lock_notes(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('knowledge_base:' || %(org)s::text, 0))")
        await self._count(
            """DELETE FROM personal_knowledge_base_notes
               WHERE org_id = %(org)s AND author_id IS NULL AND NOT shared"""
        )

    async def passage_count(self, except_notes: Collection[UUID] = ()) -> int:
        row = await self._one(
            """SELECT count(*) AS n FROM personal_knowledge_base_passages
               WHERE org_id = %(org)s AND NOT note_id = ANY(%(except)s::uuid[])""",
            **{"except": list(except_notes)},
        )
        return row["n"] if row else 0

    async def own_notes(self) -> dict[str, tuple[UUID, str]]:
        rows = await self._all(f"SELECT n.path, n.id, n.digest FROM {NOTES} WHERE n.org_id = %(org)s AND {MINE}")  # noqa: S608
        return {r["path"]: (r["id"], r["digest"]) for r in rows}

    async def add_note(self, path: str, digest: str, note: ParsedNote, shared: bool) -> UUID:
        row = await self._one(
            """INSERT INTO personal_knowledge_base_notes
                 (org_id, author_id, from_key, author, shared, path, digest, title, front_matter, body, noted_on, tags,
                  aliases, links)
               VALUES (%(org)s, %(me)s, %(me)s::uuid IS NULL, %(actor)s, %(shared)s, %(path)s, %(digest)s, %(title)s,
                 %(front_matter)s, %(body)s, %(noted_on)s, %(tags)s, %(aliases)s, %(links)s) RETURNING id""",
            actor=self._viewer.actor, shared=shared, path=path, digest=digest, **_content(note),
        )
        assert row is not None  # noqa: S101
        await self._add_passages(row["id"], note)
        return row["id"]

    async def replace_note(
        self, note_id: UUID, path: str, digest: str, note: ParsedNote, version: int | None = None
    ) -> bool:
        changed = await self._count(
            f"""UPDATE {NOTES} SET path = %(path)s, digest = %(digest)s, title = %(title)s,
                  front_matter = %(front_matter)s, body = %(body)s, noted_on = %(noted_on)s,
                  tags = %(tags)s, aliases = %(aliases)s, links = %(links)s, embedding = NULL,
                  version = n.version + 1, updated_at = now()
                WHERE n.org_id = %(org)s AND n.id = %(id)s AND {EDITABLE}
                  AND (%(version)s::int IS NULL OR n.version = %(version)s)""",  # noqa: S608
            id=note_id, version=version, path=path, digest=digest, **_content(note),
        )
        if changed:
            await self._count(
                "DELETE FROM personal_knowledge_base_passages WHERE org_id = %(org)s AND note_id = %(id)s", id=note_id
            )
            await self._add_passages(note_id, note)
        return changed > 0

    async def _add_passages(self, note_id: UUID, note: ParsedNote) -> None:
        rows = []
        for p in note.passages:
            index = index_text(note.title, p.heading, p.text)
            rows.append((
                self._viewer.org_id, note_id, p.heading, p.text, p.line, index.terms, index.weights, index.length
            ))
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                """INSERT INTO personal_knowledge_base_passages
                     (org_id, note_id, heading, content, line, terms, weights, length)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                rows,
            )

    async def set_shared(self, note_id: UUID, shared: bool) -> bool:
        return await self._count(
            f"""UPDATE {NOTES} SET shared = %(shared)s, version = n.version + 1, updated_at = now()
                WHERE n.org_id = %(org)s AND n.id = %(id)s AND n.author_id = %(me)s::uuid""",  # noqa: S608
            id=note_id, shared=shared,
        ) > 0

    async def delete_notes(self, note_ids: Collection[UUID]) -> int:
        return await self._count(
            f"DELETE FROM {NOTES} WHERE n.org_id = %(org)s AND n.id = ANY(%(ids)s::uuid[]) AND {EDITABLE}",  # noqa: S608
            ids=list(note_ids),
        )

    async def notes(self, tag: str | None, mine: bool, before: UUID | None, limit: int) -> list[NoteInfo]:
        filters = [VISIBLE]
        if tag:
            filters.append("%(tag)s = ANY(n.tags)")
        if mine:
            filters.append(MINE)
        if before:
            filters.append("n.id < %(before)s")
        rows = await self._all(
            f"""SELECT {INFO} FROM {NOTES} WHERE n.org_id = %(org)s AND {" AND ".join(filters)}
                ORDER BY n.id DESC LIMIT %(limit)s""",  # noqa: S608
            tag=tag, before=before, limit=limit,
        )
        return [NoteInfo(**r) for r in rows]

    async def note(self, note_id: UUID) -> Note | None:
        row = await self._one(
            f"""SELECT {INFO}, n.front_matter, n.body, n.links, n.version, {EDITABLE} AS editable,
                       n.embedding IS NOT NULL AS ready_for_meaning
                FROM {NOTES} WHERE n.org_id = %(org)s AND n.id = %(id)s AND {VISIBLE}""",  # noqa: S608
            id=note_id,
        )
        return Note(**row) if row else None

    async def note_links(self) -> list[NoteLinks]:
        rows = await self._all(
            f"SELECT {LINKS} FROM {NOTES} WHERE n.org_id = %(org)s AND {VISIBLE} ORDER BY n.title, n.id"  # noqa: S608
        )
        return [NoteLinks(**r) for r in rows]

    async def full_notes(self, limit: int) -> list[FullNote]:
        rows = await self._all(
            f"""SELECT {LINKS}, n.body, n.noted_on FROM {NOTES} WHERE n.org_id = %(org)s AND {VISIBLE}
                ORDER BY n.updated_at DESC, n.id LIMIT %(limit)s""",  # noqa: S608
            limit=limit,
        )
        return [FullNote(**r) for r in rows]

    async def visible(self, note_ids: Collection[UUID], unchanged_since: datetime | None = None) -> set[UUID]:
        rows = await self._all(
            f"""SELECT n.id FROM {NOTES} WHERE n.org_id = %(org)s AND n.id = ANY(%(ids)s::uuid[]) AND {VISIBLE}
                  AND (%(since)s::timestamptz IS NULL OR n.updated_at <= %(since)s)""",  # noqa: S608
            ids=list(note_ids), since=unchanged_since,
        )
        return {r["id"] for r in rows}

    # Search. Plans limit passages per organization, so an exact scan of one organization is fast and never
    # misses its best passages.

    async def corpus(self, tag: str | None = None) -> Corpus:
        row = await self._one(
            f"""SELECT count(*) AS n, coalesce(avg(p.length), 0)::float8 AS average FROM {SCAN}
                WHERE p.org_id = %(org)s AND {IN_SEARCHED_NOTE}""",  # noqa: S608
            tag=tag,
        )
        return Corpus(row["n"], row["average"]) if row else Corpus(0, 0)

    async def keyword_matches(self, terms: Sequence[str], tag: str | None = None) -> list[KeywordMatch]:
        rows = await self._all(
            f"""SELECT p.id, p.length,
                       ARRAY(SELECT p.weights[array_position(p.terms, t)] FROM unnest(%(terms)s::text[]) t) AS found
                FROM {SCAN} WHERE p.org_id = %(org)s AND p.terms && %(terms)s::text[] AND {IN_SEARCHED_NOTE}""",  # noqa: S608
            terms=list(terms), tag=tag,
        )
        return [
            KeywordMatch(r["id"], r["length"], {t: w for t, w in zip(terms, r["found"], strict=True) if w is not None})
            for r in rows
        ]

    async def nearest(self, vector: Any, limit: int, tag: str | None = None) -> dict[UUID, float]:
        rows = await self._all(
            f"""SELECT p.id, 1 - (p.embedding <=> %(vector)s) AS similarity FROM {SCAN}
                WHERE p.org_id = %(org)s AND p.embedding IS NOT NULL AND {IN_SEARCHED_NOTE}
                ORDER BY p.embedding <=> %(vector)s LIMIT %(limit)s""",  # noqa: S608
            vector=Vector(vector) if isinstance(vector, list) else vector, limit=limit, tag=tag,
        )
        return {r["id"]: r["similarity"] for r in rows}

    async def passages(self, ids: Sequence[UUID]) -> dict[UUID, StoredPassage]:
        rows = await self._all(
            f"""SELECT p.id, p.note_id, n.title, n.path, n.noted_on, n.tags, p.heading, p.content AS text, p.line
                FROM {PASSAGES} WHERE p.org_id = %(org)s AND p.id = ANY(%(ids)s::uuid[]) AND {VISIBLE}""",  # noqa: S608
            ids=list(ids),
        )
        return {r["id"]: StoredPassage(**r) for r in rows}

    async def waiting_for_meaning(self) -> int:
        row = await self._one(
            f"""SELECT count(*) AS n FROM {SCAN}
                WHERE p.org_id = %(org)s AND p.embedding IS NULL AND {IN_VISIBLE_NOTE}"""  # noqa: S608
        )
        return row["n"] if row else 0

    async def note_vector(self, note_id: UUID) -> Any | None:
        row = await self._one(
            f"SELECT n.embedding FROM {NOTES} WHERE n.org_id = %(org)s AND n.id = %(id)s AND {VISIBLE}",  # noqa: S608
            id=note_id,
        )
        return row["embedding"] if row else None

    async def query_vector(self, text: str) -> Any | None:
        row = await self._one(
            "SELECT embedding FROM personal_knowledge_base_queries WHERE org_id = %(org)s AND text = %(text)s",
            text=text,
        )
        return row["embedding"] if row else None

    async def want_query_vector(self, text: str) -> bool:
        return await self._count(
            """INSERT INTO personal_knowledge_base_queries (org_id, text) VALUES (%(org)s, %(text)s)
               ON CONFLICT DO NOTHING""",
            text=text,
        ) > 0

    async def save_query_vector(self, text: str, vector: list[float]) -> None:
        await self._count(
            """INSERT INTO personal_knowledge_base_queries (org_id, text, embedding)
               VALUES (%(org)s, %(text)s, %(vector)s)
               ON CONFLICT (org_id, text) DO UPDATE SET embedding = EXCLUDED.embedding""",
            text=text, vector=Vector(vector),
        )
        await self._count(
            """DELETE FROM personal_knowledge_base_queries WHERE org_id = %(org)s AND text IN
                 (SELECT text FROM personal_knowledge_base_queries WHERE org_id = %(org)s
                  ORDER BY created_at DESC OFFSET %(keep)s)""",
            keep=MAX_VECTORS,
        )

    async def forget_unfinished_vector(self, text: str) -> None:
        await self._count(
            """DELETE FROM personal_knowledge_base_queries
               WHERE org_id = %(org)s AND text = %(text)s AND embedding IS NULL""",
            text=text,
        )


class PostgresIndex(ViewerQueries):
    """Embeds every note of the organization, private ones too. It returns nothing to a person."""

    async def passages_to_embed(self, limit: int) -> list[tuple[UUID, str]]:
        rows = await self._all(
            f"""SELECT p.id, n.title, p.heading, p.content FROM {PASSAGES}
                WHERE p.org_id = %(org)s AND p.embedding IS NULL ORDER BY p.id LIMIT %(limit)s""",  # noqa: S608
            limit=limit,
        )
        return [(r["id"], passage_text(r["title"], r["heading"], r["content"])) for r in rows]

    async def notes_to_embed(self, limit: int) -> list[tuple[UUID, str]]:
        rows = await self._all(
            f"""SELECT n.id, n.title, n.tags, left(n.body, 20000) AS body FROM {NOTES}
                WHERE n.org_id = %(org)s AND n.embedding IS NULL ORDER BY n.id LIMIT %(limit)s""",  # noqa: S608
            limit=limit,
        )
        return [(r["id"], note_text(r["title"], r["tags"], r["body"])) for r in rows]

    async def save_vectors(self, passages: Mapping[UUID, list[float]], notes: Mapping[UUID, list[float]]) -> None:
        for table, vectors in (("passages", passages), ("notes", notes)):
            async with self._db.cursor() as cursor:
                await cursor.executemany(
                    f"UPDATE personal_knowledge_base_{table} SET embedding = %s WHERE org_id = %s AND id = %s",  # noqa: S608
                    [(Vector(v), self._viewer.org_id, key) for key, v in vectors.items()],
                )


def _content(note: ParsedNote) -> dict[str, object]:
    return {
        "title": note.title, "front_matter": note.front_matter, "body": note.body, "noted_on": note.noted_on,
        "tags": note.tags, "aliases": note.aliases, "links": note.links,
    }
