"""Questions about the notes, answered in the background with checked quotes."""

from __future__ import annotations

import asyncio
from uuid import UUID

from foundation.application.ports import Embedder, LanguageModel
from foundation.domain.errors import LimitReached, NotFound, Unavailable
from products.personal_knowledge_base.domain.answers import (
    INSTRUCTIONS,
    NOTHING_FOUND,
    Answer,
    build_prompt,
    cited_notes,
    shown_passages,
    verify,
    without_hidden,
)
from products.personal_knowledge_base.domain.notes import SavedAnswer, Viewer, WorkStatus

from .library import job_for
from .ports import Units
from .searching import find_passages

PRODUCT = "personal-knowledge-base"
ANSWER_JOB = "knowledge_base.answer"
PASSAGES = 8
NO_ANSWER = "There is no such answer."


class Asking:
    def __init__(self, units: Units, embedder: Embedder, model: LanguageModel):
        self._units, self._embedder, self._model = units, embedder, model

    async def ask(self, viewer: Viewer, question: str) -> SavedAnswer:
        async with self._units(viewer) as unit:
            answer_id = await unit.work.add_answer(question)
            await unit.jobs.add(ANSWER_JOB, job_for(viewer, answer_id=str(answer_id)), viewer.org_id)
        return await self.get(viewer, answer_id)

    async def get(self, viewer: Viewer, answer_id: UUID) -> SavedAnswer:
        async with self._units(viewer) as unit:
            answer = await unit.work.answer(answer_id)
            if answer is None:
                raise NotFound(NO_ANSWER)
            visible = await unit.notes.visible(cited_notes(answer.result))
        return _shown(answer, visible)

    async def recent(self, viewer: Viewer, before: UUID | None, limit: int) -> list[SavedAnswer]:
        async with self._units(viewer) as unit:
            answers = await unit.work.answers(before, limit)
            visible = await unit.notes.visible({i for a in answers for i in cited_notes(a.result)})
        return [_shown(a, visible) for a in answers]

    async def delete(self, viewer: Viewer, answer_id: UUID) -> None:
        async with self._units(viewer) as unit:
            if not await unit.work.delete_answer(answer_id):
                raise NotFound(NO_ANSWER)

    async def answer(self, viewer: Viewer, answer_id: UUID) -> None:
        async with self._units(viewer) as unit:
            saved, plan = await unit.work.answer(answer_id), await unit.notes.plan()
        if saved is None or saved.status is not WorkStatus.WORKING:
            return
        [vector] = await self._embedder.embed([saved.question])
        async with self._units(viewer) as unit:
            found = await find_passages(unit.notes, saved.question, vector, PASSAGES)
        passages = [passage for passage, _, _ in found]
        result = {
            "statements": [], "missing": None if passages else NOTHING_FOUND, "rejected": [],
            "passages": shown_passages(passages),
        }
        error = None
        if passages:
            try:
                answer = await self._model.structured(
                    org_id=viewer.org_id, plan=plan, product=PRODUCT, system=INSTRUCTIONS,
                    prompt=build_prompt(saved.question, passages), schema=Answer,
                )
                result |= await asyncio.to_thread(verify, answer, passages)
            except (LimitReached, Unavailable) as e:
                error = e.message  # The passages still help.
        async with self._units(viewer) as unit:
            status = WorkStatus.FAILED if error else WorkStatus.READY
            await unit.work.finish_answer(answer_id, status, result, error)

    async def give_up(self, viewer: Viewer, answer_id: UUID) -> None:
        async with self._units(viewer) as unit:
            error = "The app failed while answering this question."
            await unit.work.finish_answer(answer_id, WorkStatus.FAILED, {}, error)


def _shown(answer: SavedAnswer, visible: set[UUID]) -> SavedAnswer:
    return SavedAnswer(**{**vars(answer), "result": without_hidden(answer.result, visible)})
