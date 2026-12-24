"""Connects the parts of the personal knowledge base and hands them to the service."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.asking import ANSWER_JOB, PRODUCT, Asking
from .application.library import IMPORT_JOB, INDEX_JOB, Library, viewer_of
from .application.reviewing import JUDGE_JOB, REPORT_JOB, Reviewing
from .application.searching import QUERY_JOB, Searching
from .domain.notes import Viewer
from .infrastructure.work_store import PostgresUnits

EXAMPLE = Path(__file__).parent / "data" / "example_vault"


def load_example() -> list[tuple[str, bytes]]:
    """One archive, as a customer would upload it, so that the folders are kept."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in sorted(EXAMPLE.rglob("*.md")):
            archive.writestr(path.relative_to(EXAMPLE).as_posix(), path.read_bytes())
    return [("example.zip", buffer.getvalue())]


def create(services: Services) -> ProductModule:
    units = PostgresUnits(services.database)
    library, searching = Library(units, services.embedder), Searching(units, services.embedder)
    asking, reviewing = Asking(units, services.embedder, services.model), Reviewing(units, services.model)

    async def run_import(job: Job) -> None:
        await library.run_import(_viewer(job), UUID(job.payload["import_id"]))

    async def import_failed(job: Job) -> None:
        await library.fail_import(_viewer(job), UUID(job.payload["import_id"]))

    async def index(job: Job) -> None:
        await library.run_index(_org(job))

    async def embed_query(job: Job) -> None:
        await searching.embed_query(Viewer(_org(job), None, ""), job.payload["text"])

    async def query_failed(job: Job) -> None:
        await searching.give_up_query(Viewer(_org(job), None, ""), job.payload["text"])

    async def answer(job: Job) -> None:
        await asking.answer(_viewer(job), UUID(job.payload["answer_id"]))

    async def answer_failed(job: Job) -> None:
        await asking.give_up(_viewer(job), UUID(job.payload["answer_id"]))

    async def report(job: Job) -> None:
        await reviewing.make(_viewer(job), job.payload["run"])

    async def report_failed(job: Job) -> None:
        await reviewing.give_up(_viewer(job), job.payload["run"])

    async def judge(job: Job) -> None:
        await reviewing.judge(_viewer(job), job.payload["key"], job.payload["run"])

    async def judge_failed(job: Job) -> None:
        await reviewing.give_up_judging(_viewer(job), job.payload["key"], job.payload["run"])

    return ProductModule(
        slug=PRODUCT,
        name="Personal knowledge base",
        summary="Search and question your Markdown notes, and see missing links and notes that disagree.",
        router=build_router(library, searching, asking, reviewing, load_example()),
        jobs={
            IMPORT_JOB: run_import, INDEX_JOB: index, QUERY_JOB: embed_query, ANSWER_JOB: answer, REPORT_JOB: report,
            JUDGE_JOB: judge,
        },
        failed_jobs={
            IMPORT_JOB: import_failed, QUERY_JOB: query_failed, ANSWER_JOB: answer_failed, REPORT_JOB: report_failed,
            JUDGE_JOB: judge_failed,
        },
    )


def _org(job: Job) -> UUID:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id


def _viewer(job: Job) -> Viewer:
    return viewer_of(_org(job), job.payload)
