"""The report on missing links and conflicting statements, and the AI's judgement of a conflict."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from itertools import islice
from typing import Any
from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import Conflict, LimitReached, NotFound, Unavailable
from products.personal_knowledge_base.domain.conflicts import (
    INSTRUCTIONS,
    Judgement,
    build_prompt,
    check_judgement,
    find_conflicts,
    note_ids,
)
from products.personal_knowledge_base.domain.links import LinkGraph, find_mentions
from products.personal_knowledge_base.domain.notes import FullNote, Report, Verdict, Viewer, WorkStatus

from .asking import PRODUCT
from .library import job_for
from .ports import Units

REPORT_JOB = "knowledge_base.report"
JUDGE_JOB = "knowledge_base.judge"
MAX_NOTES = 5000
MAX_ITEMS = 300
NO_CONFLICT = "There is no such conflict in your last report."


class Reviewing:
    def __init__(self, units: Units, model: LanguageModel):
        self._units, self._model = units, model

    async def start(self, viewer: Viewer) -> Report:
        async with self._units(viewer) as unit:
            run = await unit.work.start_report()
            if run is None:
                raise Conflict("Your notes are being checked already.")
            await unit.jobs.add(REPORT_JOB, job_for(viewer, run=run), viewer.org_id)
        report = await self.get(viewer)
        assert report is not None  # noqa: S101
        return report

    async def get(self, viewer: Viewer) -> Report | None:
        """Leaves out what was dismissed, and every note that changed or is no longer visible to this person."""
        async with self._units(viewer) as unit:
            report = await unit.work.report()
            if report is None or not report.result:
                return report
            current = await unit.notes.visible(_all_notes(report.result), report.looked_at)
            dismissed = await unit.work.dismissed()
            result = _current(report.result, current, dismissed)
            verdicts = await unit.work.verdicts([c["key"] for c in result["conflicts"]])
        return replace(report, result=result, verdicts=verdicts)

    async def make(self, viewer: Viewer, run: int) -> None:
        async with self._units(viewer) as unit:
            report = await unit.work.report()
            if report is None or report.run != run or report.status is not WorkStatus.WORKING:
                return
            notes, dismissed = await unit.notes.full_notes(MAX_NOTES + 1), await unit.work.dismissed()
        result = await asyncio.to_thread(_look, notes, dismissed)
        async with self._units(viewer) as unit:
            await unit.work.finish_report(run, WorkStatus.READY, result)

    async def give_up(self, viewer: Viewer, run: int) -> None:
        async with self._units(viewer) as unit:
            await unit.work.finish_report(run, WorkStatus.FAILED, {}, "The app failed while checking your notes.")

    async def dismiss(self, viewer: Viewer, key: str) -> None:
        async with self._units(viewer) as unit:
            await unit.work.dismiss(key)

    async def start_judging(self, viewer: Viewer, key: str) -> Verdict:
        report = await self.get(viewer)
        pair = next((c for c in (report.result.get("conflicts", []) if report else []) if c["key"] == key), None)
        if pair is None:
            raise NotFound(NO_CONFLICT)
        async with self._units(viewer) as unit:
            run = await unit.work.start_verdict(key, pair)
            if run is None:
                raise Conflict("The AI is reading this conflict already.")
            await unit.jobs.add(JUDGE_JOB, job_for(viewer, key=key, run=run), viewer.org_id)
            verdict = await unit.work.verdict(key)
        assert verdict is not None  # noqa: S101
        return verdict

    async def judge(self, viewer: Viewer, key: str, run: int) -> None:
        async with self._units(viewer) as unit:
            verdict, plan = await unit.work.verdict(key), await unit.notes.plan()
            if verdict is None or verdict.run != run or verdict.status is not WorkStatus.WORKING:
                return
            visible = await unit.notes.visible(note_ids(verdict.pair))
        if visible != note_ids(verdict.pair):
            await self._finish(viewer, verdict, WorkStatus.FAILED, {}, "One of these notes is no longer available.")
            return
        try:
            judgement = await self._model.structured(
                org_id=viewer.org_id, plan=plan, product=PRODUCT, system=INSTRUCTIONS,
                prompt=build_prompt(verdict.pair), schema=Judgement,
            )
        except (LimitReached, Unavailable) as e:
            await self._finish(viewer, verdict, WorkStatus.FAILED, {}, e.message)
            return
        await self._finish(viewer, verdict, WorkStatus.READY, check_judgement(judgement, verdict.pair))

    async def give_up_judging(self, viewer: Viewer, key: str, run: int) -> None:
        async with self._units(viewer) as unit:
            error = "The app failed while reading this conflict."
            await unit.work.finish_verdict(key, run, WorkStatus.FAILED, {}, error)

    async def _finish(
        self, viewer: Viewer, verdict: Verdict, status: WorkStatus, result: Mapping[str, Any], error: str | None = None
    ) -> None:
        async with self._units(viewer) as unit:
            await unit.work.finish_verdict(verdict.key, verdict.run, status, result, error)


def _look(notes: Sequence[FullNote], dismissed: set[str]) -> dict[str, Any]:
    complete = len(notes) <= MAX_NOTES
    notes = notes[:MAX_NOTES]
    graph = LinkGraph(notes)
    conflicts, all_compared = find_conflicts(notes, dismissed)
    mentions = (m for m in find_mentions(notes, graph) if m.key not in dismissed)
    orphans = (n for n in notes if not graph.linked(n.id))
    return {
        "mentions": [_plain(asdict(m)) for m in islice(mentions, MAX_ITEMS)],
        "broken": [_plain(asdict(b)) for b in graph.broken[:MAX_ITEMS]],
        "orphans": [{"note_id": str(n.id), "title": n.title} for n in islice(orphans, MAX_ITEMS)],
        "conflicts": conflicts,
        "notes": len(notes),
        "complete": complete and all_compared,
    }


def _plain(item: dict[str, Any]) -> dict[str, Any]:
    return {k: str(v) if isinstance(v, UUID) else v for k, v in item.items()}


def _notes_in(item: Mapping[str, Any]) -> set[UUID]:
    if "first" in item:
        return note_ids(item)
    return {UUID(item[name]) for name in ("note_id", "target_id") if name in item}


def _all_notes(result: Mapping[str, Any]) -> set[UUID]:
    return {
        i for name in ("mentions", "broken", "orphans", "conflicts") for item in result[name] for i in _notes_in(item)
    }


def _current(result: Mapping[str, Any], visible: set[UUID], dismissed: set[str]) -> dict[str, Any]:
    lists = {
        name: [x for x in result[name] if _notes_in(x) <= visible and x.get("key") not in dismissed]
        for name in ("mentions", "broken", "orphans", "conflicts")
    }
    return {**result, **lists}
