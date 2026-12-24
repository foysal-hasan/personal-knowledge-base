"""Search inside the request: words at once, and meaning as soon as a job has embedded the search text.
API processes never load the embedding model."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from foundation.application.ports import Embedder
from foundation.domain.errors import NotFound
from products.personal_knowledge_base.domain.links import LinkGraph
from products.personal_knowledge_base.domain.markdown import plain
from products.personal_knowledge_base.domain.notes import StoredPassage, Viewer
from products.personal_knowledge_base.domain.ranking import (
    MIN_RELATED_SIMILARITY,
    MIN_SEARCH_SIMILARITY,
    POOL,
    STOP,
    by_keywords,
    fuse,
    note_text,
    query_terms,
    shared_words,
    snippet,
    words,
)

from .library import NO_NOTE
from .ports import NoteStore, Units

QUERY_JOB = "knowledge_base.query"
MIN_SHARED_WORDS = 3


type FoundBy = Literal["keyword", "semantic"]
type FoundPassage = tuple[StoredPassage, float, list[FoundBy]]


class Mode(StrEnum):
    HYBRID = "hybrid"
    KEYWORD = "keyword"
    SEMANTIC = "semantic"


class Meaning(StrEnum):
    USED = "used"
    PENDING = "pending"  # a job is embedding this search; ask again in a moment
    PARTIAL = "partial"  # some passages have no embedding yet
    NOT_USED = "not_used"


@dataclass(frozen=True)
class Hit:
    passage: StoredPassage
    snippet: str
    score: float
    found_by: list[FoundBy]


@dataclass(frozen=True)
class RelatedNote:
    key: str
    note_id: UUID
    title: str
    shared_words: list[str]
    insert: str


async def find_passages(
    store: NoteStore, query: str, vector: Any | None, limit: int, mode: Mode = Mode.HYBRID,
    floor: float = MIN_SEARCH_SIMILARITY, tag: str | None = None,
) -> list[FoundPassage]:
    """Keyword ranking also stands in for a search by meaning that has no vector yet."""
    keyword: list[UUID] = []
    if mode is not Mode.SEMANTIC or vector is None:
        if terms := query_terms(query):
            matches, corpus = await store.keyword_matches(terms, tag), await store.corpus(tag)
            keyword = await asyncio.to_thread(by_keywords, matches, corpus)
    near = await store.nearest(vector, POOL, tag) if vector is not None and mode is not Mode.KEYWORD else {}
    semantic = [key for key, similarity in near.items() if similarity >= floor]
    ranked = fuse(r for r in (keyword, semantic) if r)
    ways: list[tuple[FoundBy, list[UUID]]] = [("keyword", keyword), ("semantic", semantic)]
    stored = await store.passages([key for key, _ in ranked])
    return [
        (stored[key], round(score, 5), [name for name, ids in ways if key in ids])
        for key, score in ranked if key in stored
    ][:limit]


class Searching:
    def __init__(self, units: Units, embedder: Embedder):
        self._units, self._embedder = units, embedder

    async def search(
        self, viewer: Viewer, query: str, mode: Mode, tag: str | None, limit: int
    ) -> tuple[list[Hit], Meaning]:
        """One result per note, with its best passage."""
        async with self._units(viewer) as unit:
            vector, meaning = None, Meaning.NOT_USED
            if mode is not Mode.KEYWORD:
                text = " ".join(query.lower().split())
                vector = await unit.notes.query_vector(text)
                if vector is None:
                    meaning = Meaning.PENDING
                    if await unit.notes.want_query_vector(text):
                        await unit.jobs.add(QUERY_JOB, {"text": text}, viewer.org_id)
                else:
                    meaning = Meaning.PARTIAL if await unit.notes.waiting_for_meaning() else Meaning.USED
            wanted = (tag or "").strip().lower().lstrip("#") or None
            found = await find_passages(unit.notes, query, vector, POOL * 2, mode, tag=wanted)
        best: dict[UUID, Hit] = {}
        for passage, score, found_by in found:
            if passage.note_id not in best:
                best[passage.note_id] = Hit(passage, snippet(passage.text, query), score, found_by)
        return list(best.values())[:limit], meaning

    async def embed_query(self, viewer: Viewer, text: str) -> None:
        [vector] = await self._embedder.embed([text])
        async with self._units(viewer) as unit:
            await unit.notes.save_query_vector(text, vector)

    async def give_up_query(self, viewer: Viewer, text: str) -> None:
        """The next search for this text starts a new job."""
        async with self._units(viewer) as unit:
            await unit.notes.forget_unfinished_vector(text)

    async def related(self, viewer: Viewer, note_id: UUID, limit: int) -> tuple[list[RelatedNote], bool]:
        """Notes about similar things that are not linked in either direction, and whether meaning was used."""
        async with self._units(viewer) as unit:
            note = await unit.notes.note(note_id)
            if note is None:
                raise NotFound(NO_NOTE)
            vector = await unit.notes.note_vector(note_id)
            text = note_text(note.title, note.tags, note.body)
            found = await find_passages(unit.notes, text, vector, POOL, Mode.SEMANTIC, MIN_RELATED_SIMILARITY)
            everything, dismissed = await unit.notes.note_links(), await unit.work.dismissed()
        graph = await asyncio.to_thread(LinkGraph, everything)
        skip = {note_id} | graph.linked(note_id)
        own = set(words(f"{note.title} {plain(note.body)}")) - STOP
        return _related(found, skip, own, note_id, dismissed, vector is not None)[:limit], vector is not None


def _related(
    found: Sequence[FoundPassage], skip: set[UUID], own: set[str], note_id: UUID,
    dismissed: set[str], by_meaning: bool,
) -> list[RelatedNote]:
    related = []
    for passage, _, _ in found:
        key = f"{note_id}:{passage.note_id}"
        if passage.note_id in skip or key in dismissed:
            continue
        shared = shared_words(passage.text, own)
        # One common word is not a reason to suggest a link.
        if not by_meaning and len(shared) < MIN_SHARED_WORDS:
            continue
        skip.add(passage.note_id)
        related.append(RelatedNote(key, passage.note_id, passage.title, shared[:5], f"[[{passage.title}]]"))
    return related
