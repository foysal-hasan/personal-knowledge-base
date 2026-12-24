import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from foundation.domain.errors import Unavailable
from foundation.domain.plans import PLANS
from foundation.infrastructure.embeddings import LocalEmbedder
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from products.personal_knowledge_base.application.library import Library
from products.personal_knowledge_base.application.searching import Mode, Searching
from products.personal_knowledge_base.domain.notes import Viewer
from products.personal_knowledge_base.infrastructure.work_store import PostgresUnits
from products.personal_knowledge_base.module import load_example
from tests.conftest import PASSWORD, World
from tests.unit.test_personal_knowledge_base import archive

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/personal-knowledge-base"
LABELS = json.loads((Path(__file__).parents[1] / "knowledge_base_labels.json").read_text())
TABLES = ("notes", "passages", "queries", "imports", "answers", "reports", "dismissed", "verdicts")


async def add(client: httpx.AsyncClient, path: str, content: str, shared: bool = False) -> dict[str, Any]:
    response = await client.post(f"{BASE}/notes", json={"path": path, "content": content, "shared": shared})
    assert response.status_code == 201, response.text
    return response.json()


async def find(client: httpx.AsyncClient, q: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"{BASE}/search", params={"q": q, **params})
    assert response.status_code == 200, response.text
    return response.json()


async def upload(client: httpx.AsyncClient, files: dict[str, bytes], **options: bool) -> httpx.Response:
    sent = [("files", (name, data, "application/octet-stream")) for name, data in files.items()]
    return await client.post(f"{BASE}/imports", files=sent, data={k: str(v) for k, v in options.items()})


async def example(world: World, client: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    response = await client.post(f"{BASE}/imports/example")
    assert response.status_code == 202
    await world.work()
    state = (await client.get(f"{BASE}/imports/{response.json()['id']}")).json()
    assert (state["status"], state["added"], state["skipped"]) == ("ready", 22, [])
    return {n["title"]: n for n in (await client.get(f"{BASE}/notes?limit=100")).json()}


async def colleague(world: World, owner: httpx.AsyncClient, email: str, role: str = "member") -> httpx.AsyncClient:
    invited = await owner.post("/api/v1/account/invitations", json={"email": email, "role": role})
    assert invited.status_code < 300, invited.text
    await world.work()
    client = world.new_client()
    body = {"token": world.outbox.token(email), "name": "Kim", "password": PASSWORD}
    accepted = await client.post("/api/v1/auth/accept-invitation", json=body)
    assert accepted.status_code < 300, accepted.text
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert login.status_code == 204
    return client


async def ask(world: World, client: httpx.AsyncClient, question: str) -> dict[str, Any]:
    response = await client.post(f"{BASE}/answers", json={"question": question})
    assert response.status_code == 202 and response.json()["status"] == "working"
    await world.work()
    return (await client.get(f"{BASE}/answers/{response.json()['id']}")).json()


async def report(world: World, client: httpx.AsyncClient) -> dict[str, Any]:
    assert (await client.post(f"{BASE}/report")).status_code == 202
    await world.work()
    return (await client.get(f"{BASE}/report")).json()


def answer(quote: str, text: str = "It is so.") -> dict[str, Any]:
    return {"missing": None, "statements": [{"text": text, "citations": [{"passage": 1, "quote": quote}]}]}


async def test_import_search_and_read(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    notes = await example(world, client)
    assert not notes["Boiler"]["shared"] and notes["Boiler"]["mine"] and notes["Boiler"]["path"] == "home/boiler.md"
    first = await find(client, "boiler pressure")
    assert first["results"][0]["title"] == "Boiler" and first["meaning"] == "pending"
    assert first["results"][0]["found_by"] == ["keyword"]
    await find(client, "Boiler  pressure")
    assert (await world.services.jobs.waiting())[0] == 1  # One job, however often people search.
    await world.work()
    second = await find(client, "boiler pressure")
    assert second["meaning"] == "used" and second["results"][0]["found_by"] == ["keyword", "semantic"]
    assert (await find(client, "boiler", mode="keyword"))["meaning"] == "not_used"
    assert {r["path"] for r in (await find(client, "coffee", tag="#Health"))["results"]} == {"reference/sleep.md"}
    garden = (await client.get(f"{BASE}/notes/{notes['Community garden']['id']}")).json()
    assert notes["Nadia Osei"]["id"] in garden["links"].values()
    nadia = (await client.get(f"{BASE}/notes/{notes['Nadia Osei']['id']}")).json()
    assert "Community garden" in [b["title"] for b in nadia["backlinks"]]
    related = (await client.get(f"{BASE}/notes/{garden['id']}/related")).json()
    titles = [r["title"] for r in related["related"]]
    assert related["by_meaning"] and not {"Nadia Osei", "Community garden"} & set(titles)
    assert len((await client.get(f"{BASE}/notes?tag=house&limit=100")).json()) >= 1


async def test_a_tag_finds_notes_far_down_the_ranking(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    files = {f"{n}.md": b"# Apple\napple apple apple" for n in range(60)}
    await upload(client, {**files, "pie.md": b"# Pie\nAn old recipe that also needs one apple. #baking"})
    await world.work()
    for mode in ("keyword", "hybrid"):
        for _ in range(2):  # The second search also uses the meaning.
            assert [r["title"] for r in (await find(client, "apple", mode=mode, tag="baking"))["results"]] == ["Pie"]
            await world.work()


async def test_a_second_upload_updates_and_can_remove(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    assert (await upload(client, {"a.md": b"# A\napple", "b.md": b"# B\nbanana"})).status_code == 202
    assert (await upload(client, {"c.md": b"x"})).status_code == 409
    await world.work()
    await add(client, "keep.md", "# Keep")
    changed = {"v.zip": archive(("a.md", b"# A\ncherry"), ("keep.md", b"\xff"), ("new.md", b"# New"))}
    response = await upload(client, changed, shared=True, remove_missing=True)
    await world.work()
    state = (await client.get(f"{BASE}/imports/{response.json()['id']}")).json()
    assert [state[k] for k in ("added", "updated", "removed", "unchanged")] == [1, 1, 1, 0]
    assert state["skipped"] == [{"path": "keep.md", "reason": "not UTF-8 text"}]
    notes = {n["path"]: n["shared"] for n in (await client.get(f"{BASE}/notes")).json()}
    assert notes == {"a.md": False, "keep.md": False, "new.md": True}  # Known notes keep their setting.
    assert (await find(client, "apple", mode="keyword"))["results"] == []
    assert (await find(client, "cherry", mode="keyword"))["results"]
    same = await upload(client, changed)
    await world.work()
    assert (await client.get(f"{BASE}/imports/{same.json()['id']}")).json()["unchanged"] == 2


async def test_private_notes_stay_private_inside_the_organization(world: World) -> None:
    ann = await world.sign_up("ann@example.com")
    bob = await colleague(world, ann, "bob@example.com")
    secret = await add(ann, "salary.md", "# Salary talk\nMy salary wish is 90000 euro. See [[Bob plan]]. #money")
    await add(bob, "bob.md", "# Bob plan\nTalk about the salary talk with Ann, wish list.", shared=True)
    await add(bob, "salary.md", "# Lunch\nPizza")  # The same path does not reveal that Ann has one.
    await world.work()
    url = f"{BASE}/notes/{secret['id']}"
    body = {"path": "salary.md", "content": "x", "version": 1}
    attempts = [
        bob.get(url), bob.delete(url), bob.put(url, json=body), bob.get(f"{url}/related"),
        bob.put(f"{url}/sharing", json={"shared": True}),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert {n["title"] for n in (await bob.get(f"{BASE}/notes")).json()} == {"Bob plan", "Lunch"}
    assert (await bob.get(f"{BASE}/notes?tag=money")).json() == []
    query = "salary wish 90000 euro"
    for _ in range(2):
        for mode in ("hybrid", "keyword", "semantic"):
            found = await find(bob, query, mode=mode)
            assert "Salary talk" not in str(found) and "90000" not in str(found)
        await world.work()
    assert (await find(ann, query))["results"][0]["title"] == "Salary talk"
    world.model.answers = [answer("Talk about the salary talk")]
    answered = await ask(world, bob, "What is the salary wish in euro?")
    assert "90000" not in world.model.prompts[-1] and "90000" not in str(answered["passages"])
    bobs_plan = next(n for n in (await bob.get(f"{BASE}/notes")).json() if n["title"] == "Bob plan")
    opened = (await bob.get(f"{BASE}/notes/{bobs_plan['id']}")).json()
    assert opened["backlinks"] == []  # Ann's private note links here.
    assert "Salary talk" not in str((await bob.get(f"{BASE}/notes/{bobs_plan['id']}/related")).json())
    assert "Salary talk" not in str(await report(world, bob))
    assert "Salary talk" in str(await report(world, ann))


async def test_even_an_admin_cannot_read_private_notes(world: World) -> None:
    owner = await world.sign_up("ann@example.com")
    member = await colleague(world, owner, "bob@example.com")
    note = await add(member, "diary.md", "# Diary\nI want to leave.")
    url = f"{BASE}/notes/{note['id']}"
    assert [(await owner.get(url)).status_code, (await owner.delete(url)).status_code] == [404, 404]
    assert (await find(owner, "diary leave"))["results"] == []


async def test_sharing_and_taking_it_back(world: World) -> None:
    ann = await world.sign_up("ann@example.com")
    bob = await colleague(world, ann, "bob@example.com")
    note = await add(ann, "wifi.md", "# Wifi\nThe wifi password is on the blue card.")
    await add(bob, "b.md", "# Cards\nThe wifi card is lost.")
    url = f"{BASE}/notes/{note['id']}"
    shared = await ann.put(f"{url}/sharing", json={"shared": True})
    assert shared.json()["shared"] and shared.json()["version"] == 2
    await world.work()
    seen = (await bob.get(url)).json()
    assert (seen["mine"], seen["editable"], seen["author"]) == (False, False, "ann@example.com")
    edit = {"path": "wifi.md", "content": "hacked", "version": 2}
    forbidden = [bob.put(url, json=edit), bob.delete(url), bob.put(f"{url}/sharing", json={"shared": False})]
    assert [r.status_code for r in await asyncio.gather(*forbidden)] == [403] * 3
    world.model.answers = [answer("wifi password is on the blue card", "The password is on the blue card.")]
    saved = await ask(world, bob, "wifi password blue card")
    assert saved["statements"][0]["citations"][0]["note_id"] == note["id"] and not saved["hidden"]
    assert "Wifi" in str((await report(world, bob))["orphans"])
    assert (await ann.put(f"{url}/sharing", json={"shared": False})).status_code == 200
    assert (await bob.get(url)).status_code == 404 and "blue" not in str(await find(bob, "wifi password"))
    for old in ((await bob.get(f"{BASE}/answers/{saved['id']}")).json(), (await bob.get(f"{BASE}/answers")).json()[0]):
        assert old["hidden"] and note["id"] not in str(old) and old["statements"] == []
    assert "Wifi" not in str((await bob.get(f"{BASE}/report")).json())


async def test_answers_reports_and_dismissals_belong_to_one_person(world: World) -> None:
    ann = await world.sign_up("ann@example.com")
    bob = await colleague(world, ann, "bob@example.com")
    await add(ann, "a.md", "# Fees\nPlot fees are $40 per year.", shared=True)
    await add(ann, "b.md", "# Budget\nPlot fees are $55 per year.", shared=True)
    world.model.answers = [answer("Plot fees are")]
    saved = await ask(world, ann, "plot fees")
    url = f"{BASE}/answers/{saved['id']}"
    assert [(await bob.get(url)).status_code, (await bob.delete(url)).status_code] == [404, 404]
    assert (await bob.get(f"{BASE}/answers")).json() == [] and len((await ann.get(f"{BASE}/answers")).json()) == 1
    key = (await report(world, ann))["conflicts"][0]["key"]
    assert (await bob.get(f"{BASE}/report")).json()["status"] is None
    assert (await bob.post(f"{BASE}/conflicts/{key}/judgement")).status_code == 404
    assert (await report(world, bob))["conflicts"][0]["key"] == key
    assert (await ann.post(f"{BASE}/dismissals", json={"key": key})).status_code == 204
    assert (await ann.get(f"{BASE}/report")).json()["conflicts"] == []
    assert len((await bob.get(f"{BASE}/report")).json()["conflicts"]) == 1
    state = await upload(ann, {"c.md": b"x"})
    assert (await bob.get(f"{BASE}/imports/{state.json()['id']}")).status_code == 404


async def test_people_who_leave(world: World) -> None:
    ann = await world.sign_up("ann@example.com")
    bob = await colleague(world, ann, "bob@example.com")
    cat = await colleague(world, ann, "cat@example.com")
    for client in (bob, cat):
        await add(client, "same.md", "# Handover\nshared words", shared=True)
        await add(client, "private.md", "# Diary\nprivate words")
    members = (await ann.get("/api/v1/account/members")).json()
    for member in members:
        if member["role"] == "member":
            gone = await ann.delete(f"/api/v1/account/members/{member['user_id']}")
            assert gone.status_code == 204, gone.text
    notes = (await ann.get(f"{BASE}/notes")).json()
    assert [n["title"] for n in notes] == ["Handover", "Handover"]
    assert (await ann.delete(f"{BASE}/notes/{notes[0]['id']}")).status_code == 204  # An admin can tidy up.
    await add(ann, "x.md", "x")
    async with world.services.database.transaction(UUID(await organization(world))) as db:
        rows = await (await db.execute("SELECT title FROM personal_knowledge_base_notes ORDER BY id")).fetchall()
    assert [r["title"] for r in rows] == ["Handover", "x"]


async def organization(world: World) -> str:
    async with world.services.database.transaction() as db:
        return str((await (await db.execute("SELECT id FROM organizations ORDER BY id")).fetchone())["id"])


async def test_api_keys_see_only_shared_notes(world: World) -> None:
    ann = await world.sign_up("ann@example.com")
    await add(ann, "p.md", "# Private\nsecret apple")
    await add(ann, "s.md", "# Shared\npublic apple", shared=True)
    created = await ann.post("/api/v1/account/api-keys", json={"name": "script"})
    assert created.status_code == 201, created.text
    key = world.new_client()
    key.headers["authorization"] = f"Bearer {created.json()['key']}"
    assert [n["title"] for n in (await key.get(f"{BASE}/notes")).json()] == ["Shared"]
    assert "secret" not in str(await find(key, "apple"))
    private = await key.post(f"{BASE}/notes", json={"path": "k.md", "content": "x"})
    assert private.status_code == 422 and "API keys" in private.json()["message"]
    mine = await add(key, "k.md", "# From a script", shared=True)
    again = await key.post(f"{BASE}/notes", json={"path": "k.md", "content": "x", "shared": True})
    assert mine["editable"] and again.status_code == 409
    assert (await key.delete(f"{BASE}/notes/{mine['id']}")).status_code == 204
    answered = await ask(world, key, "apple")
    assert "secret" not in str(answered) and (await ann.get(f"{BASE}/answers/{answered['id']}")).status_code == 404


async def test_answers_are_checked_and_work_without_ai(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    nothing = await ask(world, client, "coffee")
    assert nothing["missing"].startswith("No passage") and world.model.prompts == []
    await add(client, "oak.md", "# Oak table\nWait 12 hours between coats of oil.")
    world.model.answers = [answer("Wait 12 hours between", "Wait 48 hours.")]
    wrong = await ask(world, client, "coats of oil")
    assert wrong["statements"] == [] and "48" in wrong["rejected"][0]
    for answers, reason in (([], "not switched on"), ([Unavailable("The AI service is busy.")], "busy")):
        world.model.answers = list(answers)
        failed = await ask(world, client, "coats of oil")
        assert failed["status"] == "failed" and reason in failed["error"] and failed["passages"]
    assert (await client.delete(f"{BASE}/answers/{failed['id']}")).status_code == 204
    page = (await client.get(f"{BASE}/answers?limit=2")).json()
    assert len((await client.get(f"{BASE}/answers?limit=2&before={page[-1]['id']}")).json()) == 1


async def test_report_and_judgement(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    notes = await example(world, client)
    assert (await client.get(f"{BASE}/report")).json()["status"] is None
    started = await asyncio.gather(*(client.post(f"{BASE}/report") for _ in range(3)))
    assert sorted(r.status_code for r in started) == [202, 409, 409]
    await world.work()
    found = (await client.get(f"{BASE}/report")).json()
    counts = [len(found[k]) for k in ("conflicts", "mentions", "broken")]
    assert counts == [3, 4, 1] and found["complete"] and not found["outdated"]
    fee = next(c for c in found["conflicts"] if "money" in c["why"])
    url = f"{BASE}/conflicts/{fee['key']}/judgement"
    judgement = {
        "relation": "changed_over_time", "explanation": "Fees rose.", "first_quote": "$40 per year",
        "second_quote": "$99 per year",
    }
    world.model.answers = [judgement]
    assert [(await client.post(url)).status_code, (await client.post(url)).status_code] == [202, 409]
    await world.work()

    async def verdict() -> dict[str, Any]:
        conflicts = (await client.get(f"{BASE}/report")).json()["conflicts"]
        return next(c for c in conflicts if c["key"] == fee["key"])["verdict"]

    assert (await verdict())["relation"] == "changed_over_time" and not (await verdict())["quotes_verified"]
    await client.post(url)
    await world.work()
    assert "not switched on" in (await verdict())["error"]
    mention = found["mentions"][0]
    assert (await client.post(f"{BASE}/dismissals", json={"key": mention["key"]})).status_code == 204
    note = notes["Garden budget 2026"]
    edit = {"path": note["path"], "content": "# Garden budget 2026\nEmpty", "version": 1}
    assert (await client.put(f"{BASE}/notes/{note['id']}", json=edit)).status_code == 200
    after = (await client.get(f"{BASE}/report")).json()
    assert after["outdated"] and note["id"] not in str(after)  # What it said about the old text is gone.
    assert (await client.post(url)).status_code == 404
    assert len((await report(world, client))["conflicts"]) == 2


async def test_editing(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    raw = "---\ndate: 2026-01-02\n---\n# X\n[[Nowhere]] apple"
    note = await add(client, "x.md", raw)
    assert (note["content"], note["body"], note["noted_on"]) == (raw, "# X\n[[Nowhere]] apple", "2026-01-02")
    assert note["links"] == {"Nowhere": None}
    await add(client, "y.md", "# Y")
    url = f"{BASE}/notes/{note['id']}"
    edits = [client.put(url, json={"path": "x.md", "content": f"# X{i}", "version": 1}) for i in range(3)]
    assert sorted(r.status_code for r in await asyncio.gather(*edits)) == [200, 409, 409]
    taken = {"path": "y.md", "content": "x", "version": 2}
    assert (await client.put(url, json=taken)).status_code == 409
    moved = await client.put(url, json={**taken, "path": "z/x.md"})
    assert moved.json()["path"] == "z/x.md" and (await find(client, "apple"))["results"] == []
    assert (await client.delete(url)).status_code == 204 and (await client.get(url)).status_code == 404


async def test_invalid_input(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    for body in ({"path": "../x.md"}, {"path": "x.txt"}, {"content": "a\x00"}, {"content": "x" * 200_001}):
        response = await client.post(f"{BASE}/notes", json={"path": "x.md", "content": "x", **body})
        assert response.status_code == 422, str(body)[:50]
    for files in ({"x.zip": b"no"}, {"x.zip": archive(("x.png", b"x"))},
                  {"bomb.zip": archive(*((f"{i}.md", b"0" * 1_000_000) for i in range(25)))}):
        assert (await upload(client, files)).status_code == 422
    for q in ("", " ", "a\x00", "x" * 501):
        assert (await client.get(f"{BASE}/search", params={"q": q})).status_code == 422
    for q in ("%_'\\", "((((", "zzz " * 120, "😀"):
        await find(client, q)
    assert (await client.post(f"{BASE}/dismissals", json={"key": "x"})).status_code == 422
    assert (await client.post(f"{BASE}/answers", json={"question": "  "})).status_code == 422


async def test_plan_limit_and_paging(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    monkeypatch.setitem(PLANS, "free", PLANS["free"].__class__(**{**vars(PLANS["free"]), "storage_items": 3}))
    bodies = [{"path": f"{i}.md", "content": "text"} for i in range(5)]
    answers = await asyncio.gather(*(client.post(f"{BASE}/notes", json=b) for b in bodies))
    assert sorted(r.status_code for r in answers) == [201, 201, 201, 402, 402]
    response = await upload(client, {"n.md": b"new", "m.md": b"new"})
    await world.work()
    state = (await client.get(f"{BASE}/imports/{response.json()['id']}")).json()
    assert state["status"] == "failed" and "3 passages" in state["error"]
    first = (await client.get(f"{BASE}/notes?limit=2")).json()
    rest = (await client.get(f"{BASE}/notes?limit=2&before={first[-1]['id']}")).json()
    assert len({n["id"] for n in first + rest}) == 3 and len(rest) == 1
    replaced = await upload(client, {"n.md": b"new", "m.md": b"new"}, remove_missing=True)
    await world.work()
    assert (await client.get(f"{BASE}/imports/{replaced.json()['id']}")).json()["removed"] == 3


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, eve = await world.sign_up("ann@example.com"), await world.sign_up("eve@example.com", "Eve")
    note = await add(ann, "a.md", "# Apple\nshared apple", shared=True)
    answered = await ask(world, ann, "apple")
    state = (await upload(ann, {"b.md": b"b"})).json()
    await world.work()
    url = f"{BASE}/notes/{note['id']}"
    attempts = [
        eve.get(url), eve.delete(url), eve.put(url, json={"path": "a.md", "content": "x", "version": 1}),
        eve.put(f"{url}/sharing", json={"shared": False}), eve.get(f"{url}/related"),
        eve.get(f"{BASE}/imports/{state['id']}"), eve.get(f"{BASE}/answers/{answered['id']}"),
        eve.delete(f"{BASE}/answers/{answered['id']}"), eve.post(f"{BASE}/conflicts/{'a' * 16}/judgement"),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert (await eve.get(f"{BASE}/notes")).json() == (await eve.get(f"{BASE}/answers")).json() == []
    assert (await find(eve, "apple"))["results"] == []


async def test_the_database_itself_separates_customers(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    await example(world, client)
    await find(client, "boiler")
    await ask(world, client, "boiler")
    key = (await report(world, client))["conflicts"][0]["key"]
    await client.post(f"{BASE}/conflicts/{key}/judgement")
    await client.post(f"{BASE}/dismissals", json={"key": key})
    org = UUID(await organization(world))

    async def rows(org_id: UUID | None, table: str) -> int:
        async with world.services.database.transaction(org_id) as db:
            query = f"SELECT count(*) AS n FROM personal_knowledge_base_{table}"
            return (await (await db.execute(query)).fetchone())["n"]

    assert all([await rows(org, table) > 0 for table in TABLES])
    assert [await rows(None, table) for table in TABLES] == [0] * len(TABLES)


async def test_failing_jobs_are_reported_and_stale_ones_change_nothing(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    await add(client, "a.md", "# Apple\nan apple a day")
    await world.work()
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    saved = (await client.post(f"{BASE}/answers", json={"question": "apple a day"})).json()
    for _ in range(MAX_ATTEMPTS):
        assert await world.worker.run_one()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")
    failed = (await client.get(f"{BASE}/answers/{saved['id']}")).json()
    assert failed["status"] == "failed" and "app failed" in failed["error"]
    world.model.answers = [answer("an apple a day")]
    async with world.services.database.transaction() as db:
        await db.execute("UPDATE jobs SET failed_at = NULL, run_at = now(), attempts = 0")
    await world.work()
    assert (await client.get(f"{BASE}/answers/{saved['id']}")).json() == failed


async def test_search_quality_with_the_real_model(world: World) -> None:
    """20 labelled searches, written together with the notes. This guards against regressions only."""
    await world.sign_up("sam@example.com")
    viewer = Viewer(UUID(await organization(world)), None, "eval")
    units, embedder = PostgresUnits(world.services.database), LocalEmbedder()
    library, searching = Library(units, embedder), Searching(units, embedder)
    state = await library.start_import(viewer, load_example(), True, False)
    await library.run_import(viewer, state.id)
    await library.run_index(viewer.org_id)
    top: dict[Mode, int] = dict.fromkeys(Mode, 0)
    for label in LABELS["queries"]:
        await searching.embed_query(viewer, label["query"].lower())
        for mode in Mode:
            hits, _ = await searching.search(viewer, label["query"], mode, None, 3)
            top[mode] += any(h.passage.path in label["relevant"] for h in hits)
    print(f"\nin the first three of {len(LABELS['queries'])}: {top}")
    assert top[Mode.KEYWORD] >= 12 and top[Mode.HYBRID] == 20 and top[Mode.SEMANTIC] == 20
