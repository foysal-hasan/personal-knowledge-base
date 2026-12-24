"""Request and response shapes."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from foundation.api.text import Text
from products.personal_knowledge_base.application.library import OpenNote
from products.personal_knowledge_base.application.searching import Hit, Meaning
from products.personal_knowledge_base.domain.notes import (
    Import,
    NoteInfo,
    Report,
    SavedAnswer,
    Verdict,
    WorkStatus,
)
from products.personal_knowledge_base.domain.uploads import MAX_SKIPPED

DISMISSAL = r"[0-9a-f]{16}|[0-9a-f-]{36}:[0-9a-f-]{36}"


Path = Annotated[Text, Field(min_length=4, max_length=300, examples=["ideas/bread.md"])]
Content = Annotated[Text, Field(max_length=200_000, description="Markdown")]
QueryText = Annotated[Text, Field(min_length=1, max_length=500, pattern=r"\S")]


class NoteIn(BaseModel):
    path: Path
    content: Content
    shared: bool = Field(default=False, description="Everyone in the organization can read shared notes")


class NoteEdit(BaseModel):
    path: Path
    content: Content
    version: int = Field(ge=1, le=2**31 - 1, description="The version you saw. A newer one gives a conflict")


class SharingIn(BaseModel):
    shared: bool


class NoteInfoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    path: str
    title: str
    tags: list[str]
    noted_on: date | None
    shared: bool
    mine: bool
    author: str
    updated_at: datetime

    @classmethod
    def of(cls, note: NoteInfo) -> NoteInfoOut:
        return cls.model_validate(note)


class NoteRef(BaseModel):
    id: UUID
    title: str


class NoteOut(NoteInfoOut):
    body: str = Field(description="Markdown without front matter")
    content: str = Field(description="The whole file. Send this back when you edit a note")
    version: int
    editable: bool
    links: dict[str, UUID | None] = Field(description="Link text to note id; null when there is no such note")
    backlinks: list[NoteRef]

    @classmethod
    def opened(cls, found: OpenNote) -> NoteOut:
        backlinks = [NoteRef(id=n.id, title=n.title) for n in found.backlinks]
        return cls(**{**vars(found.note), "content": found.note.content, "links": found.links, "backlinks": backlinks})


class Skipped(BaseModel):
    path: str
    reason: str


class ImportOut(BaseModel):
    id: UUID
    status: WorkStatus
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    skipped: list[Skipped] = Field(description=f"The first {MAX_SKIPPED} files that were not read")
    skipped_count: int
    error: str | None

    @classmethod
    def of(cls, state: Import) -> ImportOut:
        counts = {k: v for k, v in state.result.items() if k != "skipped"}
        skipped = [Skipped(path=p, reason=r) for p, r in state.result["skipped"].items()]
        return cls(
            id=state.id, status=state.status, error=state.error, skipped=skipped[:MAX_SKIPPED],
            skipped_count=len(skipped), **counts,
        )


class HitOut(BaseModel):
    note_id: UUID
    title: str
    path: str
    heading: str
    snippet: str
    line: int
    score: float
    found_by: list[Literal["keyword", "semantic"]]
    tags: list[str]

    @classmethod
    def of(cls, hit: Hit) -> HitOut:
        p = hit.passage
        return cls(
            note_id=p.note_id, title=p.title, path=p.path, heading=p.heading, snippet=hit.snippet, line=p.line,
            score=hit.score, found_by=hit.found_by, tags=p.tags,
        )


class SearchOut(BaseModel):
    results: list[HitOut]
    meaning: Meaning = Field(description="`pending`: these are keyword matches. Search again in a moment")


class RelatedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    key: str
    note_id: UUID
    title: str
    shared_words: list[str]
    insert: str


class RelatedList(BaseModel):
    related: list[RelatedOut]
    by_meaning: bool = Field(description="False while the note is only compared by words")


class QuestionIn(BaseModel):
    question: Text = Field(min_length=3, max_length=1000, pattern=r"\S")


class CitationOut(BaseModel):
    note_id: UUID
    title: str
    quote: str


class StatementOut(BaseModel):
    text: str
    citations: list[CitationOut]


class PassageOut(BaseModel):
    note_id: UUID
    title: str
    heading: str
    text: str


class AnswerOut(BaseModel):
    id: UUID
    question: str
    status: WorkStatus
    created_at: datetime
    statements: list[StatementOut] = []
    missing: str | None = Field(default=None, description="What the notes do not say")
    rejected: list[str] = Field(default=[], description="AI sentences that failed the checks, and why")
    passages: list[PassageOut] = []
    hidden: bool = Field(default=False, description="Parts are left out: a note was deleted or is private now")
    error: str | None

    @classmethod
    def of(cls, answer: SavedAnswer) -> AnswerOut:
        return cls(**{**vars(answer), **answer.result})


class MentionOut(BaseModel):
    key: str
    note_id: UUID
    title: str
    target_id: UUID
    target_title: str
    quote: str
    insert: str


class BrokenOut(BaseModel):
    note_id: UUID
    title: str
    link: str


class OrphanOut(BaseModel):
    note_id: UUID
    title: str


class SideOut(BaseModel):
    note_id: UUID
    title: str
    noted_on: date | None
    text: str


class VerdictOut(BaseModel):
    status: WorkStatus
    relation: Literal["contradiction", "changed_over_time", "compatible"] | None = None
    explanation: str = ""
    quotes_verified: bool = Field(default=False, description="False when the AI misquoted the notes")
    error: str | None

    @classmethod
    def of(cls, verdict: Verdict) -> VerdictOut:
        return cls(status=verdict.status, error=verdict.error, **verdict.result)


class ConflictOut(BaseModel):
    key: str
    first: SideOut
    second: SideOut
    why: str
    overlap: float
    newer: str | None
    verdict: VerdictOut | None = None


class ReportOut(BaseModel):
    status: WorkStatus | None = Field(description="Null before the first report")
    error: str | None = None
    looked_at: datetime | None = None
    outdated: bool = False
    notes: int = 0
    complete: bool = Field(default=True, description="False when there were too many notes to compare them all")
    mentions: list[MentionOut] = []
    broken: list[BrokenOut] = []
    orphans: list[OrphanOut] = []
    conflicts: list[ConflictOut] = []

    @classmethod
    def of(cls, report: Report | None) -> Self:
        if report is None:
            return cls(status=None)
        verdicts = {v.key: VerdictOut.of(v) for v in report.verdicts}
        conflicts = [{**c, "verdict": verdicts.get(c["key"])} for c in report.result.get("conflicts", [])]
        return cls(
            status=report.status, error=report.error, looked_at=report.looked_at, outdated=report.outdated,
            **{**report.result, "conflicts": conflicts},
        )


class Dismissal(BaseModel):
    key: str = Field(pattern=rf"^(?:{DISMISSAL})$", description="The key of a mention, related note or conflict")
