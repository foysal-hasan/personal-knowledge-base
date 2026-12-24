# API of Personal knowledge base

Create a key on the account page and send it as `Authorization: Bearer <key>`. Errors have a `code` and a `message` that can be shown to people. A running service describes every field at `/docs`.

| Status | Meaning |
|---|---|
| 202 | Accepted; the result follows in the background |
| 401, 403 | Not signed in, or not allowed |
| 402 | A limit of the plan is reached |
| 404 | Not found, also for things of other customers |
| 409 | Somebody else changed it first |
| 422 | The input cannot be used; the message says why |
| 429 | Too many requests; `Retry-After` says how long to wait |

## Personal knowledge base

| Route | What it does |
|---|---|
| `GET /api/v1/personal-knowledge-base/notes` | Your own notes and the notes others shared. |
| `POST /api/v1/personal-knowledge-base/notes` | Adds one Markdown note. It is private unless `shared` is set. |
| `GET /api/v1/personal-knowledge-base/notes/{note_id}` | One note with its links, and the notes that link to it. |
| `PUT /api/v1/personal-knowledge-base/notes/{note_id}` | Replaces the text of a note. Its author can, and an admin when the note is shared. |
| `DELETE /api/v1/personal-knowledge-base/notes/{note_id}` | Deletes a note. Its author can, and an admin when the note is shared. |
| `PUT /api/v1/personal-knowledge-base/notes/{note_id}/sharing` | Only the author can share a note or make it private again. |
| `GET /api/v1/personal-knowledge-base/notes/{note_id}/related` | Notes about similar things that are not linked to this one. |
| `POST /api/v1/personal-knowledge-base/imports` | Markdown files or zip archives of folders, up to 5 MB together. A note with a known path is replaced. Notes are read in the background: ask for the import until its status is no longer `working`. |
| `POST /api/v1/personal-knowledge-base/imports/example` | Invented notes, to try the product with. Only you can see them, unless you use an API key. |
| `GET /api/v1/personal-knowledge-base/imports/{import_id}` | How far an upload is, and which files were not read. |
| `GET /api/v1/personal-knowledge-base/search` | Searches your notes and the shared ones. The first search for a text finds words. While `meaning` is `pending`, a job prepares the same search by meaning. |
| `POST /api/v1/personal-knowledge-base/answers` | The closest passages are sent to the AI. Only you can read your questions and answers. |
| `GET /api/v1/personal-knowledge-base/answers` | Your questions, newest first. |
| `GET /api/v1/personal-knowledge-base/answers/{answer_id}` | One answer. Parts from notes that you can no longer read are left out. |
| `DELETE /api/v1/personal-knowledge-base/answers/{answer_id}` | Deletes your question and its answer. |
| `GET /api/v1/personal-knowledge-base/report` | Your last report, without notes that changed since or that you can no longer read. |
| `POST /api/v1/personal-knowledge-base/report` | Looks for missing links and conflicting statements in the background. |
| `POST /api/v1/personal-knowledge-base/conflicts/{key}/judgement` | Sends the two statements to the AI. Read the report until the verdict is no longer `working`. |
| `POST /api/v1/personal-knowledge-base/dismissals` | Hides one suggestion, for you only. |

## Sign in

| Route | What it does |
|---|---|
| `POST /api/v1/auth/register` | Create an account and an organization. Always answers the same, also when the address is known. |
| `POST /api/v1/auth/verify` | Confirm an email address with the token from the message. |
| `POST /api/v1/auth/login` | Sign in and get the session cookie. |
| `POST /api/v1/auth/logout` | End this session. |
| `POST /api/v1/auth/request-reset` | Send a link for a new password, if the account exists. |
| `POST /api/v1/auth/reset` | Choose a new password with the token from the message. Ends every session. |
| `POST /api/v1/auth/accept-invitation` | Join an organization with the token from the invitation. |

## Account

| Route | What it does |
|---|---|
| `GET /api/v1/account/me` | Who is signed in, and for which organization. |
| `GET /api/v1/account/members` | The people in your organization. |
| `POST /api/v1/account/invitations` | Invite somebody by email. Needs the admin role. |
| `DELETE /api/v1/account/members/{user_id}` | Remove somebody from your organization. Needs the admin role. |
| `GET /api/v1/account/api-keys` | Your organization's API keys, without the keys themselves. |
| `POST /api/v1/account/api-keys` | Create a key for your own programs. It is shown only once. |
| `DELETE /api/v1/account/api-keys/{key_id}` | Make a key useless at once. |
| `GET /api/v1/account/ai-usage` | AI cost of your organization this month, and its limit. |
| `GET /api/v1/account/history` | The latest 100 changes to members, keys and plan. |
| `GET /api/v1/products` | The products of this service. |
