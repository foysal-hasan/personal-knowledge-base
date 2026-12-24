"""Storage the knowledge base needs. Each unit of work belongs to one viewer: every reading method returns only
what that viewer may see."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.personal_knowledge_base.domain.markdown import ParsedNote
from products.personal_knowledge_base.domain.notes import (
    FullNote,
    Import,
    Note,
    NoteInfo,
    NoteLinks,
    Report,
    SavedAnswer,
    StoredPassage,
    Verdict,
    Viewer,
    WorkStatus,
)
from products.personal_knowledge_base.domain.ranking import Corpus, KeywordMatch


class NoteStore(Protocol):
    async def plan(self) -> str: ...
    async def lock_notes(self) -> None:
        """Serializes changes that are checked against the plan, and removes private notes of people who left."""

    async def passage_count(self, except_notes: Collection[UUID] = ()) -> int:
        """All passages of the organization, whoever wrote them."""

    async def own_notes(self) -> dict[str, tuple[UUID, str]]:
        """Path to id and hash, for the notes this viewer wrote."""

    async def add_note(self, path: str, digest: str, note: ParsedNote, shared: bool) -> UUID: ...
    async def replace_note(
        self, note_id: UUID, path: str, digest: str, note: ParsedNote, version: int | None = None
    ) -> bool:
        """Only if the viewer may edit it and, when a version is given, nobody changed it since."""

    async def set_shared(self, note_id: UUID, shared: bool) -> bool:
        """Only the author can."""

    async def delete_notes(self, note_ids: Collection[UUID]) -> int:
        """Only the ones the viewer may edit."""

    async def notes(self, tag: str | None, mine: bool, before: UUID | None, limit: int) -> list[NoteInfo]: ...
    async def note(self, note_id: UUID) -> Note | None: ...
    async def note_links(self) -> list[NoteLinks]: ...
    async def full_notes(self, limit: int) -> list[FullNote]:
        """The most recently changed ones."""

    async def visible(self, note_ids: Collection[UUID], unchanged_since: datetime | None = None) -> set[UUID]: ...

    # Search
    async def corpus(self, tag: str | None = None) -> Corpus: ...
    async def keyword_matches(self, terms: Sequence[str], tag: str | None = None) -> list[KeywordMatch]: ...
    async def nearest(self, vector: Any, limit: int, tag: str | None = None) -> dict[UUID, float]: ...
    async def passages(self, ids: Sequence[UUID]) -> dict[UUID, StoredPassage]: ...
    async def waiting_for_meaning(self) -> int: ...
    async def note_vector(self, note_id: UUID) -> Any | None: ...
    async def query_vector(self, text: str) -> Any | None: ...
    async def want_query_vector(self, text: str) -> bool:
        """False when a job is preparing it already."""

    async def save_query_vector(self, text: str, vector: list[float]) -> None: ...
    async def forget_unfinished_vector(self, text: str) -> None: ...


class IndexStore(Protocol):
    """For the job that prepares search by meaning. It works on every note of the organization."""

    async def passages_to_embed(self, limit: int) -> list[tuple[UUID, str]]: ...
    async def notes_to_embed(self, limit: int) -> list[tuple[UUID, str]]: ...
    async def save_vectors(self, passages: Mapping[UUID, list[float]], notes: Mapping[UUID, list[float]]) -> None: ...


class WorkStore(Protocol):
    """Imports, answers, reports and judgements. They always belong to the person who asked for them."""

    async def start_import(
        self, notes: Mapping[str, str], skipped: Mapping[str, str], shared: bool, remove_missing: bool
    ) -> UUID | None:
        """None while another import of this person is running."""

    async def imported_files(self, import_id: UUID) -> Mapping[str, str] | None:
        """Locks the import. None unless it is still working."""

    async def import_state(self, import_id: UUID) -> Import | None: ...
    async def finish_import(
        self, import_id: UUID, status: WorkStatus, counts: Mapping[str, int], error: str | None = None
    ) -> None: ...

    async def add_answer(self, question: str) -> UUID: ...
    async def answer(self, answer_id: UUID) -> SavedAnswer | None: ...
    async def answers(self, before: UUID | None, limit: int) -> list[SavedAnswer]: ...
    async def finish_answer(
        self, answer_id: UUID, status: WorkStatus, result: Mapping[str, Any], error: str | None = None
    ) -> None: ...
    async def delete_answer(self, answer_id: UUID) -> bool: ...

    async def start_report(self) -> int | None:
        """The new run number, or None while a report is being made."""

    async def report(self) -> Report | None: ...
    async def finish_report(
        self, run: int, status: WorkStatus, result: Mapping[str, Any], error: str | None = None
    ) -> None: ...

    async def dismiss(self, key: str) -> None: ...
    async def dismissed(self) -> set[str]: ...

    async def start_verdict(self, key: str, pair: Mapping[str, Any]) -> int | None: ...
    async def verdict(self, key: str) -> Verdict | None: ...
    async def verdicts(self, keys: Collection[str]) -> list[Verdict]: ...
    async def finish_verdict(
        self, key: str, run: int, status: WorkStatus, result: Mapping[str, Any], error: str | None = None
    ) -> None: ...


class Unit(Protocol):
    @property
    def notes(self) -> NoteStore: ...
    @property
    def index(self) -> IndexStore: ...
    @property
    def work(self) -> WorkStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class Units(Protocol):
    def __call__(self, viewer: Viewer) -> AbstractAsyncContextManager[Unit]: ...
