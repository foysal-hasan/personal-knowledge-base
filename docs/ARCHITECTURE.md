# Architecture

```
              internet
                 │ HTTPS
              Caddy ── certificates, size limit, retries during updates
                 │
   ┌─────────────┴─────────────┐        ┌──────────────────────────┐
   │ API (N processes)         │        │ Worker (N slots)         │
   │ accounts, product, pages  │        │ slow work, AI, email     │──► Claude, SMTP
   └──────┬─────────────┬──────┘        └────────────┬─────────────┘
          │             │                            │
        Redis        Postgres + pgvector ◄───────────┘
     rate limits     all data, job queue, AI budgets

   Prometheus ─► Alertmanager ─► email        Grafana ─► dashboard
```

## Layers

| Layer | Holds | May import |
|---|---|---|
| `domain` | Rules and calculations | Python, Pydantic |
| `application` | Use cases, and interfaces for what they need | `domain` |
| `infrastructure` | Postgres, Redis, Claude, SMTP | `application`, `domain` |
| `api` | HTTP routes and shapes | `application`, `domain` |

`src/products/personal_knowledge_base/module.py` and `src/foundation/services.py` connect the parts.
`tests/unit/test_architecture.py` fails when an import breaks these rules.

## Decisions

**Privacy is part of every query.** The condition "shared, or written by this reader" stands in each query that returns
something from a note. The word statistics behind the ranking count only visible notes too, so a score cannot hint at
somebody's private note.

**Words answer first, meaning follows.** The language model needs memory and time, so it runs in the worker and not in
the web server. A search shows its word matches at once and improves a moment later.

**Vector search is exact.** The plan limits the number of passages, so each search compares all visible ones. An
approximate index is faster, but could miss the best passages of a small customer.

**Conflicts are rules, and AI judges one pair at a time.** Sending every pair of notes to a model would cost much and
send everything away. Rules find the candidates on your server, and you choose which two sentences to send.

**Customers are separated twice.** Every query names the organization, and Postgres row-level security
enforces it again. The service connects as `app`, which cannot bypass the policies. A query that forgets
the organization returns no rows. Account tables are outside the policies, because sign-in has
to look a user up before the organization is known.

**The job queue is a Postgres table.** A change and the job that follows from it are saved in one transaction, so
a crash cannot lose one of them. Workers take jobs with `SKIP LOCKED` and hold them for ten minutes. A job can run
twice after a crash, so handlers must be safe to repeat: work carries a run number, and only the current run can
save a result.

**AI money is reserved before it is spent.** Each call reserves its highest possible cost against the
customer's plan and against a limit for the whole service, then settles at the real cost. Parallel calls
cannot pass a limit together. A call that was cut off counts at its reserved cost.

**Vector search is exact, inside one customer.** Plans limit passages per customer, so a scan is fast. An
approximate index shared by all customers could miss a small customer's passages.

**Cookies for people, keys for programs.** Sessions are random tokens in an HttpOnly cookie, stored only
as hashes, and writes must come from our own pages. API keys act as members and cannot manage the account.
