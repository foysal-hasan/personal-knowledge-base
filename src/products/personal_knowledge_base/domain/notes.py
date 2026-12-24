"""Who may see a note, and the shapes that notes take."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class Viewer:
    """The person who asks. A note is visible to its author and, when shared, to the whole organization.
    API keys belong to the organization, not to a person, so they see only shared notes."""

    org_id: UUID
    user_id: UUID | None
    actor: str
    is_admin: bool = False


@dataclass(frozen=True)
class NoteInfo:
    id: UUID
    path: str
    title: str
    tags: list[str]
    noted_on: date | None
    shared: bool
    mine: bool
    author: str
    updated_at: datetime


@dataclass(frozen=True)
class Note(NoteInfo):
    front_matter: str
    body: str
    links: list[str]
    version: int
    editable: bool
    ready_for_meaning: bool

    @property
    def content(self) -> str:
        """The whole file, for editing."""
        return f"{self.front_matter}\n{self.body}" if self.front_matter else self.body


@dataclass(frozen=True)
class NoteLinks:
    """What links need to know about a note."""

    id: UUID
    path: str
    title: str
    aliases: list[str]
    links: list[str]
    mine: bool


@dataclass(frozen=True)
class FullNote(NoteLinks):
    body: str
    noted_on: date | None


@dataclass(frozen=True)
class StoredPassage:
    id: UUID
    note_id: UUID
    title: str
    path: str
    noted_on: date | None
    tags: list[str]
    heading: str
    text: str
    line: int


class WorkStatus(StrEnum):
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class SavedAnswer:
    id: UUID
    question: str
    status: WorkStatus
    result: Mapping[str, Any]
    error: str | None
    created_at: datetime


@dataclass(frozen=True)
class Import:
    id: UUID
    status: WorkStatus
    shared: bool
    remove_missing: bool
    result: Mapping[str, Any]
    error: str | None
    created_at: datetime


@dataclass(frozen=True)
class Verdict:
    key: str
    run: int
    status: WorkStatus
    pair: Mapping[str, Any]
    result: Mapping[str, Any]
    error: str | None


@dataclass(frozen=True)
class Report:
    run: int
    status: WorkStatus
    result: Mapping[str, Any]
    error: str | None
    looked_at: datetime | None
    outdated: bool = False
    verdicts: Sequence[Verdict] = field(default_factory=tuple)
