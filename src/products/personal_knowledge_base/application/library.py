"""Adding, importing, sharing and reading notes."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from foundation.application.ports import Embedder
from foundation.domain.errors import Conflict, Forbidden, InvalidInput, LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.personal_knowledge_base.domain.links import LinkGraph
from products.personal_knowledge_base.domain.markdown import ParsedNote, parse_note
from products.personal_knowledge_base.domain.notes import Import, Note, NoteInfo, NoteLinks, Viewer, WorkStatus
from products.personal_knowledge_base.domain.uploads import clean_path, read_uploads

from .ports import NoteStore, Units

IMPORT_JOB = "knowledge_base.import"
INDEX_JOB = "knowledge_base.index"
EMBED_AT_ONCE = 64
BATCHES_PER_JOB = 8
NO_NOTE = "There is no such note."
CHANGED = "This note has changed since you opened it. Open it again to see the new version."


@dataclass(frozen=True)
class OpenNote:
    note: Note
    links: dict[str, UUID | None]
    backlinks: list[NoteLinks]


class Library:
    def __init__(self, units: Units, embedder: Embedder):
        self._units, self._embedder = units, embedder

    async def add(self, viewer: Viewer, path: str, content: str, shared: bool) -> OpenNote:
        _check_sharing(viewer, shared)
        path = clean_path(path)
        parsed = await asyncio.to_thread(parse_note, path, content)
        async with self._units(viewer) as unit:
            await unit.notes.lock_notes()
            if path in await unit.notes.own_notes():
                raise Conflict(f"You already have a note at {path}. Open it to change it.")
            await _check_room(unit.notes, len(parsed.passages))
            note_id = await unit.notes.add_note(path, _digest(content), parsed, shared)
            await unit.jobs.add(INDEX_JOB, {}, viewer.org_id)
        return await self.open(viewer, note_id)

    async def edit(self, viewer: Viewer, note_id: UUID, version: int, path: str, content: str) -> OpenNote:
        path = clean_path(path)
        parsed = await asyncio.to_thread(parse_note, path, content)
        async with self._units(viewer) as unit:
            await unit.notes.lock_notes()
            note = await _editable(unit.notes, note_id)
            if path != note.path:
                if not note.mine:
                    raise Forbidden("Only the person who wrote this note can rename it.")
                if path in await unit.notes.own_notes():
                    raise Conflict(f"You already have a note at {path}.")
            await _check_room(unit.notes, len(parsed.passages), [note_id])
            if not await unit.notes.replace_note(note_id, path, _digest(content), parsed, version):
                raise Conflict(CHANGED)
            await unit.jobs.add(INDEX_JOB, {}, viewer.org_id)
        return await self.open(viewer, note_id)

    async def share(self, viewer: Viewer, note_id: UUID, shared: bool) -> OpenNote:
        async with self._units(viewer) as unit:
            if await unit.notes.note(note_id) is None:
                raise NotFound(NO_NOTE)
            if not await unit.notes.set_shared(note_id, shared):
                raise Forbidden("Only the person who wrote a note can share it or make it private.")
        return await self.open(viewer, note_id)

    async def delete(self, viewer: Viewer, note_id: UUID) -> None:
        async with self._units(viewer) as unit:
            await _editable(unit.notes, note_id)
            if not await unit.notes.delete_notes([note_id]):
                raise NotFound(NO_NOTE)

    async def open(self, viewer: Viewer, note_id: UUID) -> OpenNote:
        async with self._units(viewer) as unit:
            note = await unit.notes.note(note_id)
            everything = await unit.notes.note_links() if note else []
        if note is None:
            raise NotFound(NO_NOTE)
        graph = await asyncio.to_thread(LinkGraph, everything)
        links = {link: graph.resolve(note.path, link) for link in note.links}
        return OpenNote(note, links, [n for n in everything if n.id in graph.sources.get(note_id, ())])

    async def recent(
        self, viewer: Viewer, tag: str | None, mine: bool, before: UUID | None, limit: int
    ) -> list[NoteInfo]:
        async with self._units(viewer) as unit:
            return await unit.notes.notes(tag.lower().lstrip("#") if tag else None, mine, before, limit)

    # Importing

    async def start_import(
        self, viewer: Viewer, files: Sequence[tuple[str, bytes]], shared: bool, remove_missing: bool
    ) -> Import:
        """Archives are opened now, so a bad one is refused at once. A job then reads the notes."""
        _check_sharing(viewer, shared)
        upload = await asyncio.to_thread(read_uploads, files)
        async with self._units(viewer) as unit:
            import_id = await unit.work.start_import(upload.notes, upload.skipped, shared, remove_missing)
            if import_id is None:
                raise Conflict("Your last upload is still being read. Wait until it is done.")
            await unit.jobs.add(IMPORT_JOB, job_for(viewer, import_id=str(import_id)), viewer.org_id)
        return await self.import_state(viewer, import_id)

    async def import_state(self, viewer: Viewer, import_id: UUID) -> Import:
        async with self._units(viewer) as unit:
            state = await unit.work.import_state(import_id)
        if state is None:
            raise NotFound("There is no such upload.")
        return state

    async def run_import(self, viewer: Viewer, import_id: UUID) -> None:
        """All notes are saved together or not at all."""
        async with self._units(viewer) as unit:
            files, known = await unit.work.imported_files(import_id), await unit.notes.own_notes()
        if files is None:
            return
        changed = {p: text for p, text in files.items() if p not in known or known[p][1] != _digest(text)}
        parsed = await asyncio.to_thread(lambda: {p: parse_note(p, text) for p, text in changed.items()})
        try:
            await self._save_import(viewer, import_id, files, parsed)
        except LimitReached as e:
            await self.fail_import(viewer, import_id, e.message)

    async def _save_import(
        self, viewer: Viewer, import_id: UUID, files: Mapping[str, str], parsed: Mapping[str, ParsedNote]
    ) -> None:
        async with self._units(viewer) as unit:
            await unit.notes.lock_notes()
            state = await unit.work.import_state(import_id)
            if state is None or await unit.work.imported_files(import_id) is None:
                return
            known = await unit.notes.own_notes()
            missing = [known[p][0] for p in known if p not in files and p not in state.result["skipped"]]
            removed = missing if state.remove_missing else []
            replaced = [known[p][0] for p in parsed if p in known]
            await _check_room(unit.notes, sum(len(n.passages) for n in parsed.values()), [*removed, *replaced])
            await unit.notes.delete_notes(removed)
            for path, note in parsed.items():
                if path in known:
                    await unit.notes.replace_note(known[path][0], path, _digest(files[path]), note)
                else:
                    await unit.notes.add_note(path, _digest(files[path]), note, state.shared)
            counts = {
                "added": len(parsed) - len(replaced), "updated": len(replaced), "removed": len(removed),
                "unchanged": len(files) - len(parsed),
            }
            await unit.work.finish_import(import_id, WorkStatus.READY, counts)
            await unit.jobs.add(INDEX_JOB, {}, viewer.org_id)

    async def fail_import(
        self, viewer: Viewer, import_id: UUID, error: str = "The app failed while reading this upload."
    ) -> None:
        async with self._units(viewer) as unit:
            await unit.work.finish_import(import_id, WorkStatus.FAILED, {}, error)

    async def run_index(self, org_id: UUID) -> None:
        """Prepares search by meaning in batches, then hands over so that other customers get their turn."""
        viewer = Viewer(org_id, None, "")
        for _ in range(BATCHES_PER_JOB):
            async with self._units(viewer) as unit:
                passages = await unit.index.passages_to_embed(EMBED_AT_ONCE)
                notes = await unit.index.notes_to_embed(EMBED_AT_ONCE) if len(passages) < EMBED_AT_ONCE else []
            if not passages and not notes:
                return
            vectors = await self._embedder.embed([text for _, text in (*passages, *notes)])
            by_passage = dict(zip((key for key, _ in passages), vectors, strict=False))
            by_note = dict(zip((key for key, _ in notes), vectors[len(passages) :], strict=True))
            async with self._units(viewer) as unit:
                await unit.index.save_vectors(by_passage, by_note)
        async with self._units(viewer) as unit:
            await unit.jobs.add(INDEX_JOB, {}, org_id)


def job_for(viewer: Viewer, **payload: object) -> dict[str, object]:
    """A job sees exactly what the person who started it may see."""
    return {"user_id": str(viewer.user_id) if viewer.user_id else None, "actor": viewer.actor, **payload}


def viewer_of(org_id: UUID, payload: dict[str, object]) -> Viewer:
    user = payload["user_id"]
    return Viewer(org_id, UUID(str(user)) if user else None, str(payload["actor"]))


def _digest(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def _check_sharing(viewer: Viewer, shared: bool) -> None:
    if viewer.user_id is None and not shared:
        raise InvalidInput("API keys do not belong to a person, so they can only add shared notes.")


async def _check_room(store: NoteStore, added: int, replaced: Sequence[UUID] = ()) -> None:
    limit = PLANS[await store.plan()].storage_items
    if await store.passage_count(replaced) + added > limit:
        raise LimitReached(f"Your organization's plan includes {limit:,} passages. Delete some notes or upgrade.")


async def _editable(store: NoteStore, note_id: UUID) -> Note:
    note = await store.note(note_id)
    if note is None:
        raise NotFound(NO_NOTE)
    if not note.editable:
        raise Forbidden("Only the person who wrote this note, or an admin, can change it.")
    return note
