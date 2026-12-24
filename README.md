# Personal knowledge base

Search and question your Markdown notes, and see missing links and notes that disagree.

![Three pairs of statements from different notes that do not agree](docs/images/main.png)

## What it does

For people who keep notes as Markdown files, for example in Obsidian, and lose track of what is in them:

- **Search** by words and by meaning. "Stop a leaking faucet" finds the note about a dripping tap.
- **Ask** a question and get an answer in which every sentence quotes a note.
- **Links worth adding**: notes that name another note without linking to it, broken links, and notes without links.
- **Conflicts**: similar sentences in different notes with different numbers, dates or opposite words.
- **Notes** to read, write and edit, with links in both directions, tags and related notes.
- **Sharing**: a note is private until its author shares it with the organization.

Upload single files or a zip of the whole folder. A second upload updates what changed, and can delete what is gone.

![A search that finds a note by its meaning](docs/images/search.png)

## How it works

```
.md files or zip ──► title, date, tags, links, passages ──► word index ─────────┐
                                                       └──► vectors (in a job) ─┤
                                                                                ▼
question ──► 8 closest passages ──► Claude ──► quotes checked in code      search result
notes ─────► rules ──► missing links, broken links, statements that disagree
```

1. A note is cut into passages by heading. Code blocks stay whole where they fit.
2. Word search (BM25) answers at once. A small language model on your own server turns passages and searches into
   vectors in the background, and the page then adds what is close in meaning.
3. Both rankings are joined. Each result says whether it was found by words, by meaning or by both.
4. The report on links and conflicts is made by rules when you ask for it. It hides what it said about a note as soon
   as that note changes.

## Where AI is used, and how it is checked

- **Search by meaning** uses the model `bge-small-en`, which runs on your server. Nothing is sent anywhere.
- **Answers** come from Claude, which gets the question and the 8 closest passages. A sentence is removed when its quote
  is not in the cited passage, or when it contains a number that the cited notes do not. The page lists what was removed.
- **Conflicts** are found by rules. For one pair you can ask Claude whether it is a contradiction, a change over time or
  no conflict. If its quotes do not match the two statements, the page says not to rely on it.

The checks prove that a quote exists, not that the sentence draws the right conclusion from it. If Claude is switched
off or fails, an answer shows the closest passages instead and says why. Everything else works without it.

The checks were tested with prepared answers. Output of the live Claude model has not been tried.

## How good it is

```sh
uv run pytest -q -s tests/integration/test_personal_knowledge_base.py -k real_model
```

20 searches on the 22 example notes, with the real model for meaning. Counted is whether a right note is among the
first three results:

| Search | Found |
|---|---|
| Words | 12 of 20 |
| Meaning | 20 of 20 |
| Both together | 20 of 20 |

On the same notes, the rules find exactly the 4 unlinked mentions and 3 conflicts that were labelled by hand
(`tests/unit/test_personal_knowledge_base.py`).

The notes, searches and labels are invented and were written together by one author. The limits for "close in meaning"
were chosen on these notes. The numbers guard against mistakes in later changes. They do not show how well it works on
your notes, on thousands of notes or in other languages.

## Try it with the API

Create a key on the account page. A key belongs to the organization, so it sees and adds only shared notes.

```sh
curl http://127.0.0.1:8000/api/v1/personal-knowledge-base/notes \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"path": "home/oak.md", "content": "# Oak table\n\nWait 12 hours between coats of oil. #wood", "shared": true}'
```

```json
{"id": "01a2a69b-4f35-7536-a47d-9dc8f10a847f", "title": "Oak table", "tags": ["wood"], "shared": true, "version": 1, …}
```

```sh
curl "http://127.0.0.1:8000/api/v1/personal-knowledge-base/search?q=how+long+does+oil+dry" \
  -H "Authorization: Bearer $KEY"
```

```json
{"results": [{"title": "Oak table", "path": "home/oak.md", "line": 3,
              "snippet": "Wait 12 hours between coats of oil. #wood", "found_by": ["keyword"], …}],
 "meaning": "pending"}
```

`pending` means that the search by meaning is being prepared. The same request a few seconds later:

```json
{"results": [{"title": "Oak table", "found_by": ["keyword", "semantic"], …}], "meaning": "used"}
```

## Limits

- **English works best.** The model for meaning was trained on English. Word search joins only English word forms, and
  it finds nothing inside Chinese, Japanese or Thai text, which has no spaces between words.
- The conflict rules know English months, units and opposites. They miss conflicts written in other words, and they
  report pairs that are about different things. Treat them as questions.
- An upload may have 5 MB, 200 files (or one zip), 1,000 notes and 20 MB unpacked. A note may have 1 MB in an upload,
  and 200,000 characters when you write or edit it here.
- The plan limits passages for the whole organization: 500, 5,000 or 20,000.
- The report reads the 5,000 notes that changed last. It lists up to 100 conflicts, and up to 300 links of each kind.
- A note is known by its path. If you zip the folder under another name, its notes are added a second time.
- A new upload replaces what you edited here, if the file with the same path is different.
- Tables, pictures and nested lists are kept in the text but shown simply. Pictures and other attachments are not
  uploaded.
- Only the text of the 40 best passages of each ranking is looked at. A long note can take many of these places.

## Data and privacy

- **Stored**: the text of your notes, their vectors, your questions with their answers, your last report, and what you
  dismissed. Uploaded files are deleted once they are read.
- **Who sees it**: a private note, only its author. Admins cannot open it here, but whoever runs the server can read
  the database. A shared note, everyone in the organization and its API keys. Questions, answers and reports, only the
  person who asked. API keys share theirs.
- **Who can change it**: the author. An admin can also edit and delete shared notes.
- **Sent to Anthropic**: a question with the 8 closest passages, when you press Ask, and two statements with their note
  titles and dates, when you press Ask Claude. Private notes of yours can be among them.
- **How long**: notes until they are deleted. The newest 500 answers of each person are kept. The newest 2,000 search
  texts of the organization are kept without a name, to answer them faster. No page or API shows them.
- **Making a note private or deleting it** also hides what earlier answers and reports of others said from it.
- **When a person is removed**, their questions, answers and reports are deleted at once. Shared notes stay. Private
  notes can no longer be opened by anyone, and are deleted the next time somebody adds, uploads or edits a note.
- Database backups keep deleted data until they expire, after 14 days in the standard setup.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/personal_knowledge_base/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
