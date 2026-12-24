"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile

from foundation.api.dependencies import PrincipalDep
from foundation.domain.errors import InvalidInput
from foundation.domain.identity import Role
from products.personal_knowledge_base.application.asking import Asking
from products.personal_knowledge_base.application.library import Library
from products.personal_knowledge_base.application.reviewing import Reviewing
from products.personal_knowledge_base.application.searching import Mode, Searching
from products.personal_knowledge_base.domain.notes import Viewer

from .schemas import (
    AnswerOut,
    Dismissal,
    HitOut,
    ImportOut,
    NoteEdit,
    NoteIn,
    NoteInfoOut,
    NoteOut,
    QueryText,
    QuestionIn,
    RelatedList,
    RelatedOut,
    ReportOut,
    SearchOut,
    SharingIn,
    VerdictOut,
)

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return items older than this id")]
Tag = Annotated[str | None, Query(max_length=60)]
MAX_FILES = 200


def get_viewer(who: PrincipalDep) -> Viewer:
    return Viewer(who.org_id, who.user_id, who.actor, who.role is not Role.MEMBER)


ViewerDep = Annotated[Viewer, Depends(get_viewer)]


def build_router(
    library: Library, searching: Searching, asking: Asking, reviewing: Reviewing, example: list[tuple[str, bytes]]
) -> APIRouter:
    router = APIRouter(tags=["Personal knowledge base"])

    @router.get("/notes")
    async def list_notes(
        viewer: ViewerDep, tag: Tag = None, mine: bool = False, before: Before = None, limit: Limit = 50
    ) -> list[NoteInfoOut]:
        """Your own notes and the notes others shared."""
        return [NoteInfoOut.of(n) for n in await library.recent(viewer, tag, mine, before, limit)]

    @router.post("/notes", status_code=201)
    async def add_note(body: NoteIn, viewer: ViewerDep) -> NoteOut:
        """Adds one Markdown note. It is private unless `shared` is set."""
        return NoteOut.opened(await library.add(viewer, body.path, body.content, body.shared))

    @router.get("/notes/{note_id}")
    async def get_note(note_id: UUID, viewer: ViewerDep) -> NoteOut:
        """One note with its links, and the notes that link to it."""
        return NoteOut.opened(await library.open(viewer, note_id))

    @router.put("/notes/{note_id}")
    async def edit_note(note_id: UUID, body: NoteEdit, viewer: ViewerDep) -> NoteOut:
        """Replaces the text of a note. Its author can, and an admin when the note is shared."""
        return NoteOut.opened(await library.edit(viewer, note_id, body.version, body.path, body.content))

    @router.put("/notes/{note_id}/sharing")
    async def share_note(note_id: UUID, body: SharingIn, viewer: ViewerDep) -> NoteOut:
        """Only the author can share a note or make it private again."""
        return NoteOut.opened(await library.share(viewer, note_id, body.shared))

    @router.delete("/notes/{note_id}", status_code=204)
    async def delete_note(note_id: UUID, viewer: ViewerDep) -> None:
        """Deletes a note. Its author can, and an admin when the note is shared."""
        await library.delete(viewer, note_id)

    @router.get("/notes/{note_id}/related")
    async def related_notes(
        note_id: UUID, viewer: ViewerDep, limit: Annotated[int, Query(ge=1, le=20)] = 5
    ) -> RelatedList:
        """Notes about similar things that are not linked to this one."""
        found, by_meaning = await searching.related(viewer, note_id, limit)
        return RelatedList(related=[RelatedOut.model_validate(r) for r in found], by_meaning=by_meaning)

    @router.post("/imports", status_code=202)
    async def import_notes(
        files: Annotated[list[UploadFile], File()], viewer: ViewerDep,
        shared: Annotated[bool, Form(description="For new notes. Notes you already have keep their setting")] = False,
        remove_missing: Annotated[bool, Form(description="Delete your notes that are not in this upload")] = False,
    ) -> ImportOut:
        """Markdown files or zip archives of folders, up to 5 MB together. A note with a known path is replaced.
        Notes are read in the background: ask for the import until its status is no longer `working`."""
        if len(files) > MAX_FILES:
            raise InvalidInput(f"Add at most {MAX_FILES} files at a time, or one zip file.")
        data = [(f.filename or "note", await f.read()) for f in files]
        return ImportOut.of(await library.start_import(viewer, data, shared, remove_missing))

    @router.post("/imports/example", status_code=202)
    async def import_example(viewer: ViewerDep) -> ImportOut:
        """Invented notes, to try the product with. Only you can see them, unless you use an API key."""
        return ImportOut.of(await library.start_import(viewer, example, viewer.user_id is None, False))

    @router.get("/imports/{import_id}")
    async def get_import(import_id: UUID, viewer: ViewerDep) -> ImportOut:
        """How far an upload is, and which files were not read."""
        return ImportOut.of(await library.import_state(viewer, import_id))

    @router.get("/search")
    async def search(
        viewer: ViewerDep, q: Annotated[QueryText, Query()], mode: Mode = Mode.HYBRID, tag: Tag = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 10,
    ) -> SearchOut:
        """Searches your notes and the shared ones. The first search for a text finds words. While `meaning` is
        `pending`, a job prepares the same search by meaning."""
        hits, meaning = await searching.search(viewer, q, mode, tag, limit)
        return SearchOut(results=[HitOut.of(h) for h in hits], meaning=meaning)

    @router.post("/answers", status_code=202)
    async def ask(body: QuestionIn, viewer: ViewerDep) -> AnswerOut:
        """The closest passages are sent to the AI. Only you can read your questions and answers."""
        return AnswerOut.of(await asking.ask(viewer, body.question.strip()))

    @router.get("/answers")
    async def list_answers(viewer: ViewerDep, before: Before = None, limit: Limit = 20) -> list[AnswerOut]:
        """Your questions, newest first."""
        return [AnswerOut.of(a) for a in await asking.recent(viewer, before, limit)]

    @router.get("/answers/{answer_id}")
    async def get_answer(answer_id: UUID, viewer: ViewerDep) -> AnswerOut:
        """One answer. Parts from notes that you can no longer read are left out."""
        return AnswerOut.of(await asking.get(viewer, answer_id))

    @router.delete("/answers/{answer_id}", status_code=204)
    async def delete_answer(answer_id: UUID, viewer: ViewerDep) -> None:
        """Deletes your question and its answer."""
        await asking.delete(viewer, answer_id)

    @router.post("/report", status_code=202)
    async def make_report(viewer: ViewerDep) -> ReportOut:
        """Looks for missing links and conflicting statements in the background."""
        return ReportOut.of(await reviewing.start(viewer))

    @router.get("/report")
    async def get_report(viewer: ViewerDep) -> ReportOut:
        """Your last report, without notes that changed since or that you can no longer read."""
        return ReportOut.of(await reviewing.get(viewer))

    @router.post("/conflicts/{key}/judgement", status_code=202)
    async def judge_conflict(key: str, viewer: ViewerDep) -> VerdictOut:
        """Sends the two statements to the AI. Read the report until the verdict is no longer `working`."""
        return VerdictOut.of(await reviewing.start_judging(viewer, key))

    @router.post("/dismissals", status_code=204)
    async def dismiss(body: Dismissal, viewer: ViewerDep) -> None:
        """Hides one suggestion, for you only."""
        await reviewing.dismiss(viewer, body.key)

    return router
