# ApplTrack

**[Live demo](LIVE_DEMO_URL)** (invented data, no sign-in)

Built by Sreehari Suresh to run his own AI-engineer job search in the UAE (170+ applications tracked).

**Tech stack:** FastAPI · Python · Next.js · TypeScript · Tailwind · Supabase (Postgres) · Gemini · Gmail API · Google OAuth

A personal job-search tracker that reads your Gmail, works out what each recruiter e-mail means, and keeps every
application's status, follow-ups and next steps up to date on its own. Cheap deterministic rules handle most mail,
and Gemini is asked only when the rules are unsure. It shares its data safely with Claude, which edits the same tracker.
The owner can invite other people, who each get their own, separate tracker on the same installation.

**Highlights**
- **Rules-first AI:** 84% of real job mail is classified by rules, with no LLM call; Gemini only sees what the rules
  are unsure about.
- **Separate accounts, by invitation:** every row belongs to one person, the database keys and links carry that person,
  and the backend can only reach personal tables through a view tied to them.
- **Safe coexistence with an AI agent:** Claude edits the same database as the app; optimistic concurrency and a
  trigger-written audit trail mean neither silently overwrites the other.
- **Quota-aware Gemini rate limiter:** per-minute and per-day budgets, backoff on 429s, and the sync never fails
  because of AI.
- **Isolated public demo:** a separate deployment on invented data that refuses to start with real credentials and
  cannot reach the database, Gmail or Gemini.
- **No real data in the repo or its history:** invented fixtures and demo data, a rewritten history, and a local-only
  check against the real data.

> Every screenshot below comes from the built-in **demo mode**: all names, companies, e-mails and numbers are
> invented. No real data is in this repository or its history.

![Dashboard](docs/images/dashboard.png)

| | |
|---|---|
| ![Board](docs/images/board.png) **Board**: drag a card, or use its menu, to move it between stages. | ![Application with its timeline](docs/images/detail.png) **Application**: details, latest reply and a timeline of every change and e-mail. |
| ![Notifications](docs/images/bell.png) **Notifications**: only things that need you, grouped (e.g. "5 follow-ups due"). | ![Activity panel](docs/images/activity-panel.png) **Activity**: everything that happened, by day, with who did it (you, Claude or the app). |
| ![Settings](docs/images/settings.png) **Settings**: Gmail connection and the AI usage meter. | ![Activity panel, dark mode](docs/images/activity-panel-dark.png) **Dark mode**, with the sidebar folded into an icon rail. |

<img src="docs/images/phone-dashboard.png" alt="Phone view" width="280">

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    UI["Next.js app<br/>(dashboard, board, review,<br/>notifications, activity)"]
  end
  PROXY["Vercel: /api/* rewrite<br/>(same origin as the app)"]
  subgraph Backend["FastAPI backend"]
    API["REST API + sync job<br/>(progress polled every 2 s)"]
    SYNC["Sync pipeline<br/>pre-filter → match → rules"]
    AI["AI fallback<br/>rate limiter + redaction"]
  end
  DB[("Supabase Postgres<br/>applications · emails · review_items<br/>activity_log (trigger) · ai_usage")]
  GMAIL["Gmail API<br/>(read-only)"]
  SEND["Gmail API<br/>(send only, the owner's<br/>sending address)"]
  GEMINI["Gemini<br/>(only when rules are unsure)"]
  CLAUDE["Claude<br/>(Supabase connector)"]

  UI -- "first-party session cookie" --> PROXY --> API
  API --> SYNC
  SYNC -- "list + read mail" --> GMAIL
  SYNC -- "unsure e-mails" --> AI --> GEMINI
  API -- "invitation e-mails" --> SEND
  API -- "updated_by + optimistic concurrency" --> DB
  CLAUDE -- "edits the same rows" --> DB

  subgraph Demo["Demo deployment (separate)"]
    DUI["Same Next.js app<br/>NEXT_PUBLIC_DEMO=true"] --> DAPI["Same FastAPI app<br/>DEMO_MODE=true"]
    DAPI --> MEM[("In-memory copy of invented seed data,<br/>one per visitor")]
  end
```

Layout: `backend/` (FastAPI, Python 3.11+), `frontend/` (Next.js App Router, TypeScript, Tailwind),
`supabase/migrations/` (schema, applied in order, never edited once applied), `backend/prompts/` (versioned Gemini
prompts), `spec.md` (the full specification and build plan).

## Design decisions

### Rules first, Gemini as a fallback
Most job mail is formulaic: confirmations, "we received your application", rejections, interview invites. A rules
classifier (word-boundary phrases, with conditional sentences such as "if you are shortlisted…" down-weighted)
decides those for free and only when it is sure. Everything else is stored as **pending** and sent to Gemini:
- The AI is never required. With no key, no quota, a retired model or an outage, the sync still finishes, rule-based
  status updates still apply, and pending mail is picked up first on the next sync with quota. Without a key it becomes a
  question in Needs review (see Joining).
- What leaves the machine is minimised: e-mail addresses, phone numbers and personal names are redacted before a
  prompt is sent (dates are kept). Sent mail never goes to the AI. One-time codes are masked in any language: by the
  words around them where those are known, and in the prompt every number or letter-digit mix that is not plainly a date,
  a time, an amount or the number of a job.
- Gemini answers are validated strictly (JSON schema, allowed classes, confidence). A "Recruiter Reply" may only move
  a status when the sender looks like a person, so an automated "your application is under review" cannot.
- The weekly insight uses only aggregated numbers (the same ones the dashboard shows), and an answer that quotes a
  number not in the input is rejected.

### Rate limiter
A Gemini key has per-minute and per-day quotas. The server's key is used for the owner only. An invited person can
add a key of their own, which is used for them only (see Joining); without one nothing of theirs is sent to Gemini. The
limiter tracks calls per minute in memory and per day from the `ai_usage` table, with the day resetting at midnight Los Angeles time (Google's quota day, including the 25-hour
day when daylight saving ends). Hitting the minute limit pauses the sync and shows "resuming in 0:42" in the UI.
Hitting the daily limit stops AI calls for the day. A 429 is retried with backoff (honouring the server's delay), then
counts as the daily limit. When quota is low, unmatched job replies go first, then replies on tracked applications,
then confirmations. Every call is logged, and Settings shows the usage meter.

### Prompt injection
E-mail is untrusted input. The tests assume the worst, a Gemini that obeys every instruction an e-mail contains
(`tests/fixtures/adversarial_emails.json`), and check that nothing wrong can follow:
- the answer format has no "Offer" class, and extra keys ("status", "app_code") are ignored;
- the e-mail sits between boundaries carrying a random code it cannot fake, and marker-like text in it is removed;
- a status changes on a match outside the application's own thread only when Gmail verified the sender's domain
  (DMARC, or aligned DKIM/SPF, read from Gmail's own `Authentication-Results` header), so "From: hr@company" written
  by anyone else changes nothing. 99% of the real mail linked to applications passes this check;
- the AI's reading of an e-mail outside a tracked thread is only a suggestion in Needs review;
- an interview time is kept only when the e-mail itself states that date, within the next 180 days;
- nothing else is in the prompt to leak: one redacted e-mail and the sender's domain.

### Coexistence with Claude
The same `applications` table is edited by the app, by you in the UI, and by Claude through the Supabase connector.
- Every write records who made it (`updated_by`: `app`, `user` or `claude`), and a database trigger writes an
  `activity_log` row with the exact field-by-field diff.
- Writes are atomic optimistic-concurrency updates (`… WHERE user_id = $0 AND app_code = $1 AND updated_at = $2`). If the row changed
  in between, the automated write is dropped and becomes a **conflict** review item instead.
- Automation never moves a status backwards, never touches a locked row, never writes "Ghosted" (it is computed from
  21 days of silence), and asks first before letting a rejection overwrite an interview or offer that you or Claude
  set. These rules are checked exhaustively in the tests.
- Anything uncertain (an e-mail matching two applications, a detected new application, a blocked status change)
  waits in **Needs review** instead of being guessed.
- Application codes are per person, so a hand-written query must always name the owner's `user_id` (`spec.md`, section 5).

### Separate accounts
Nobody can see, change or guess at another person's data; in doubt the backend refuses and writes nothing.
- Only the owner (`ALLOWED_EMAIL`) and the addresses the owner adds under **Settings → People** can sign in. A refusal
  looks the same whether or not an address is on the list. The owner sees who has joined and can block and unblock, and
  sees nothing of anybody's applications or mail. Blocking ends that person's sessions and running sync at once.
- `user_id` is part of every key and every link between tables, so the database itself refuses to connect two people's
  rows. Everybody's codes start at `APP-001`.
- Request and sync code gets a client already tied to one person, which adds the user to every read, change and delete
  and sets it on every insert. The unscoped client is limited to sign-in, sessions, the People list, the readiness probe
  and scripts. Another person's code or id gets the same 404 as one that does not exist.
- Gmail connections, sync jobs, AI limits and time zones are per person. At most two syncs run at once; others wait in
  line. The browser keeps nothing of one person after they sign out.
- The backend uses the service key, so this separation is enforced by the backend and the keys above, not by
  row-level-security policies.

### Joining and privacy
- **Welcome steps** for an invited person: what the app does, Gmail, a first import (30, 60 or 90 days, or a date), what
  was found. Each can be skipped and done later in Settings. An import that was cut short goes on with the next sync, and
  mail that is stored already is skipped, so nothing is added twice.
- **A Gemini key is offered once,** in a pop-up when the person first reaches the app after those steps. Closing it, or
  saving a key, is remembered on the server, so it does not come back on another device. Settings, AI usage has the same
  form at any time, and shows the calls made with that key.
- **Complete without AI:** mail the rules cannot read for sure becomes a question in Needs review, "We could not read
  this for sure", with six answers. A key added later reads only mail whose question is still open. The owner is asked in
  the same way while the server has no `GEMINI_API_KEY`.
- **Which Gemini key:** one from a Google project with billing switched on, because Google's terms do not allow personal
  information on the free service, and only for people who are 18 or older. Without such a key the app works
  too. The form has a tick for it, which the server checks and stores. The same goes for `GEMINI_API_KEY`.
- **Own Gemini key:** agreed to, tried with one small call without personal data, stored encrypted and bound to its
  owner: a row copied to another person cannot be opened. It is read again before every call, so removing it counts at
  once, and it is in no log, error, answer, download or backup.
- **`/privacy`** says what is read, stored, sent and visible to whom. It has to match the code: change the two together.
- **Download my data** gives a zip; **Delete my account** (or the owner's Remove) ends the sessions, stops the sync,
  withdraws the Gmail permission and deletes every row in one database transaction.

### Invitation e-mails
The owner can connect one Google account that sends the invitations (**Settings → People → Connect**). Any
account will do; it need not be the owner's own. While it works, People shows nothing about it.
- **A permission of its own:** this flow asks for `openid`, `email` and `gmail.send` and nothing else. Signing in and
  Connect Gmail never ask for `gmail.send`, and with the sending permission the app cannot read mail. Only the owner can connect, see, test
  or disconnect the address. The token is stored encrypted and is in no answer, log or download.
- **Adding a person** puts them on the list first and sends the e-mail then, through the Gmail API over HTTPS. Whatever
  happens to the e-mail, the person stays invited, and the list says what became of it. The app repeats nothing by itself; **Send again** is there
  until they have joined. The invited address is used to let them sign in and to send this e-mail; a copy stays in the Sent
  folder of the sending account.
- **Nobody gets two:** each try is written down before Google hears of it. If no answer comes back, the list says that
  the e-mail may have gone out. One e-mail per person in 10 minutes, 50 in 24 hours, the test e-mail included.
- **The e-mail** is a short letter on a simple card, light or dark, with a text version: one button, no images, no tracking. Replies go to the
  sending account. It is read back before it goes out: one
  recipient, exactly the address on the list.
- **Without a sending address** nothing is sent. The owner can always copy the text of the invitation from the person's menu.
- **One account for two things:** Google can end every permission an account gave this app when one is withdrawn. If the
  sending account is also somebody's Gmail here, the app warns before that Gmail is disconnected or that person removed. When Google no longer accepts
  the permission, the next e-mail is not sent, and from then on People says "Invitation e-mails have stopped." with "Connect again".
- **If the sending account belongs to a person who is removed or deletes their account,** the sending address is
  disconnected with them: the app forgets it and withdraws its permission at Google. Otherwise the permission ends in that
  Google account (myaccount.google.com/permissions); People has no button for it.

### Follow-up detection
Sent mail has its own path and never counts as a reply. A follow-up is a message you sent in the original
application's thread, on a later day than the application, before anyone else wrote in that thread. Forwards,
drafts and scheduled-but-unsent mail never count. The count is derived from stored sent mail and written as
`max(stored, derived)`, so re-syncs never double count and never lower a count you or Claude set. A follow-up is
**due** for Direct Email applications with no reply 7 days after your last message, and recording one takes two
clicks so it can't happen by accident.

### Sign-in and Gmail are separate
Signing in asks Google only who you are. Reading mail is a second step, **Connect Gmail** in Settings, and it can be
undone: **Disconnect Gmail** stops a running sync between two e-mails, deletes the stored token and withdraws the
permission at Google. Someone who has been hired can stop the app reading their mail and keep their account, applications
and history. While disconnected nothing syncs and nothing is reported as an error, and follow-up reminders and "Ghosted"
stand as they were on the day of disconnection. Connecting again (your own address only) reads everything that arrived
since the last completed sync, and reminders resume when that sync has finished.

### Demo mode isolation
The public demo is a separate deployment of the same code, not a mode of the real one.
- `DEMO_MODE=true` is explicit and never a fallback: a real backend with missing settings fails to start.
- A demo process never reads `backend/.env`, and refuses to start if any real credential is set (Supabase, Gemini,
  Google client, allowed e-mail, session secret, owner name).
- Its database client is an in-memory store that mirrors the real schema's defaults and triggers. Supabase, Gmail,
  Google sign-in, Gemini and URL fetching all raise in demo mode, and the real sign-in/Gmail/sync/AI routes are not
  mounted. Disconnect and Connect Gmail work on the sample data and never call Google. A test runs every endpoint in
  demo mode with network connections blocked.
- Each visitor gets a private copy of the seed (reset on demand, dropped after an hour idle), with per-visitor rate
  limits. Sync is scripted, the insight is the template, and link extraction only works for four sample links.

### Security
- **Sign-in:** Google OAuth with PKCE, asking only for identity; only `ALLOWED_EMAIL` and invited people (verified
  address, same Google account every time) get a session. The cookie (HttpOnly, Secure,
  SameSite=Lax) holds only a random id; the session lives on the server, ends on logout (a copied cookie stops
  working), after 14 days unused, and 30 days after sign-in at the latest.
- **One origin:** the browser calls `/api` on the frontend's own domain, which Vercel rewrites to the backend, so the
  cookie is first-party. Every state-changing request must carry the frontend's `Origin`.
- **Secrets:** outside localhost the backend refuses to start with a missing, short or placeholder `SESSION_SECRET`
  or `TOKEN_ENCRYPTION_KEY`. The Gmail refresh token is encrypted with its own key and never logged or returned.
  A person can connect only their own address.
- **Fetching job links (SSRF):** http(s) on standard ports only; the host must resolve only to public addresses
  (IPv4 hidden in IPv6 included); the connection goes to the address that was checked, so DNS rebinding cannot swap
  in an internal one; every redirect is re-checked; 15 s and 1.5 MB at most.
- **Limits and headers:** request bodies are capped (64 KB), text fields have lengths, sign-in is rate limited, and
  both apps send HSTS, a CSP, `X-Frame-Options: DENY` and `nosniff`. API responses are `no-store`.
- **Errors and logs:** an unexpected error returns a JSON 500 with an error id; the log line holds the exception type
  and code location only (never messages, e-mail text, tokens or query strings). A failed sync is shown in the app
  until a later sync succeeds.

### Privacy: no real data in the repository
- Test fixtures and the demo seed use invented names, `.example` domains and placeholder phone numbers.
- The git history was rewritten early on so that no real names, companies or addresses appear in any commit.
- A local-only test reads the real data at run time (never in CI) and fails if an invented demo name happens to
  match a real one; it stores nothing.
- Access to people's Gmail is read-only and can be disconnected at any time; the refresh token is stored encrypted and deleted on
  disconnect; only summaries are kept, never full bodies.

## Metrics

| What | Value |
|---|---|
| Real job-related replies (my mailbox) handled by rules vs Gemini | **84% rules / 16% Gemini** (149 / 29) |
| All real incoming mail stored by the sync | 85% rules / 15% Gemini (340 / 59); all 83 sent e-mails by rules |
| Gemini calls on the first full sync day | 114 (99 succeeded; the rest were "model overloaded" errors) |
| Small hand-labelled set (57 e-mails): decided by rules alone | **82%** (47), and **all 47 correct** |
| Same set: the rules' answer, counting the e-mails they would pass to Gemini | right for **95%** (54 of 57) |
| Status-precedence rules | **432 combinations tested exhaustively** |
| Real mail linked to applications whose sender Gmail verified (DMARC / DKIM / SPF) | **99%** (176 / 178) |

Accuracy per class is printed by `pytest tests/test_spec_section11.py -s`. The labelled set has no "Recruiter
Reply" examples yet: those are the e-mails that usually go to Gemini, so Gemini's own accuracy is not measured here.

## Run the real app

You need a Supabase project, a Google Cloud project and (optionally) a Gemini API key.

1. **Database:** apply the files in `supabase/migrations/` to your Supabase project in order. (A database that already
   holds data from the single-user version is moved with the script below instead.)
2. **Google:** enable the Gmail API and create an OAuth client (type Web application) with the redirect URI
   `http://localhost:8000/auth/callback`. Consent screen: External, Testing, with your account as a test user;
   scopes `openid`, `email`, `profile`, `gmail.readonly`, and `gmail.send` for the address that sends the invitations. To
   invite somebody, add their address as a test user here **and then** under Settings → People. The app sends them the
   invitation if a sending address is connected there (that account has to be a test user too); otherwise copy the text and send it yourself.
   After signing in, connect Gmail in Settings. (Testing-mode tokens expire after about 7 days, after which Settings shows
   "Reconnect Gmail". That the sending address has stopped shows only once the next e-mail is tried.)
3. **Backend:**
   ```bash
   cd backend
   python -m venv .venv
   .venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
   pip install -r requirements-dev.txt
   cp .env.example .env              # fill in Supabase, Google, ALLOWED_EMAIL, SESSION_SECRET, TOKEN_ENCRYPTION_KEY,
                                     # optional GEMINI_API_KEY (from a Google project with billing switched on)
   uvicorn app.main:app --reload --port 8000
   pytest
   ```
4. **Frontend:**
   ```bash
   cd frontend
   npm install
   cp .env.example .env.local        # NEXT_PUBLIC_API_URL=http://localhost:8000
   npm run dev                       # http://localhost:3000
   ```

Never commit `.env*` files other than the `.env.example` templates.

### Upgrading a single-user database

Two steps, each in one transaction that checks the old data is unchanged, and each with a way back:

```bash
cd backend
# DB_URL holds the database connection string; the owner's address comes from ALLOWED_EMAIL
python -m scripts.migrate_accounts status --db-env DB_URL
python -m scripts.migrate_accounts step1 --db-env DB_URL --host-confirm <host>                                   # dry run
python -m scripts.migrate_accounts step1 --db-env DB_URL --host-confirm <host> --apply --backup-dir <folder>
# deploy the new backend and frontend, check sign-in and a sync, then:
python -m scripts.migrate_accounts step2 --db-env DB_URL --host-confirm <host> --apply --backup-dir <folder>
```

The old backend keeps working after step 1. Nobody can be invited before step 2. `step3`, run the same way before the
backend with the welcome steps goes live, adds what joining, unread mail and deleting an account need; the backend before
it keeps working on it. To go back use `back3`, `back2`, then `back1`; the last two refuse once anybody but the owner
exists, and `back3` deletes the stored Gemini keys, the sending address and the notes about invitation e-mails.

## Deploy (Render + Vercel)

Four deployments: two FastAPI services on Render (the real API and the demo API, both from `backend/`) and two Next.js
projects on Vercel (the real app and the demo, both from `frontend/`).

### Render: with the Blueprint

`render.yaml` defines both services (free plan, region Singapore, next to the Supabase project). In Render:
New → Blueprint → pick this repository. Render reads the file and asks for every value marked `sync: false`
(nothing secret is in the file). Both services build with `pip install -r requirements.txt`, start with
`uvicorn app.main:app --host 0.0.0.0 --port $PORT` and use `/health` as the health check. The real API does not deploy
on every push (`autoDeploy: false`): use "Manual Deploy" after the checks pass locally.

### Render: by hand (the same settings)

| | Real API (`job-tracker-api`) | Demo API (`job-tracker-demo-api`) |
|---|---|---|
| Type, plan, region | Web Service, Free, Singapore | Web Service, Free, Singapore |
| Root directory | `backend` | `backend` |
| Runtime | Python 3 | Python 3 |
| Build command | `pip install -r requirements.txt` | `pip install -r requirements.txt` |
| Start command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| Health check path | `/health` | `/health` |
| Auto-deploy | Off | On |
| Environment | `PYTHON_VERSION=3.15.2`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI=https://<frontend>/api/auth/callback`, `ALLOWED_EMAIL`, `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY` (two different random values of 48+ characters), `FRONTEND_URL=https://<frontend>`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_THINKING_LEVEL`, `GEMINI_RPM_LIMIT`, `GEMINI_RPD_LIMIT`, `GHOSTED_AFTER_DAYS`, `FOLLOW_UP_AFTER_DAYS`, optional `OWN_NAME`. Never `AUTH_DISABLED` or `DEMO_MODE`. | `PYTHON_VERSION=3.15.2`, `DEMO_MODE=true`, `FRONTEND_URL=https://<demo frontend>`. Nothing else: it refuses to start with any real credential. |

### Vercel

| | Real app | Demo |
|---|---|---|
| Root directory | `frontend` | `frontend` |
| Framework | Next.js (defaults for build and output) | Next.js |
| Environment | `NEXT_PUBLIC_API_URL=/api`, `API_PROXY_TARGET=https://<real API>.onrender.com`, `NEXT_PUBLIC_DEMO_URL=https://<demo frontend>`, optional `NEXT_PUBLIC_CONTACT_EMAIL` (shown on `/privacy`, so public) | `NEXT_PUBLIC_DEMO=true`, `NEXT_PUBLIC_API_URL=https://<demo API>.onrender.com` |
| How it reaches the API | Through its own `/api/*`, rewritten to the real API (the session cookie is first-party) | Directly (no cookies: each visitor sends a random id) |

`NEXT_PUBLIC_*` values end up in the public JavaScript bundle, so they never hold a secret (`API_PROXY_TARGET` is read
at build time only). Use the same `TOKEN_ENCRYPTION_KEY` locally and in production, or each side asks you to reconnect
Gmail after the other stored the token. In Google Cloud, add `https://<frontend>/api/auth/callback` to the OAuth
client's redirect URIs.

### Waking up

Free Render services sleep after a while without traffic; the first request then waits while the server starts.
Both apps check `GET /health` on load. If it has not answered within 1.5 s, a full-screen loading screen explains what
is happening and ticks off what really happened: the server answered `/health`, the database answered `/health/ready`
(only `{"ok": true, "db": true}`, no data or error text), and the first data request came back. After 90 s it offers
Retry and a link to this README. Its text lives in `frontend/src/lib/wake-copy.ts`.

To wake the demo before a visitor gets there, a page that links to it (a portfolio, say) can ping it on load:

```html
<script>fetch("https://<demo API>.onrender.com/health", { mode: "no-cors", keepalive: true }).catch(() => {});</script>
```

**Rolling back.** Render: the service's Events page lists every deploy; "Rollback" on an earlier one redeploys that
build (the real API never deploys by itself: auto-deploy is off). Vercel: Deployments, then "Instant Rollback"
(or "Promote" on an earlier deployment). A bad migration is never edited or deleted: take a backup first, then undo it
with a new forward migration (for example, re-adding the previous check constraint), shown and applied like any other.

## Backups

The data lives only in Supabase, so back it up yourself; do not count on the free plan's own backups.
Never put a backup in this repository or in a GitHub Actions artifact (artifacts of a public repository can be
downloaded by any signed-in GitHub user).

- **Weekly `pg_dump`** (needs the PostgreSQL 17 client tools; the database runs Postgres 17), scheduled with Windows Task
  Scheduler into a folder outside the repository. The password is read from `%APPDATA%\postgresql\pgpass.conf`, so it
  is not in the script:
  ```powershell
  # backup.ps1 (kept next to the backups, outside the repository)
  $dir = "E:\Job Tracker Backups"
  $file = Join-Path $dir ("jobtracker_{0}.dump" -f (Get-Date -Format "yyyy-MM-dd_HHmm"))
  & "C:\Program Files\PostgreSQL\17\bin\pg_dump.exe" --host=<session-pooler-host> --port=5432 `
      --username=postgres.<project-ref> --dbname=postgres --schema=public --format=custom --no-owner --no-privileges --file=$file
  if ($LASTEXITCODE -ne 0) { throw "pg_dump failed with exit code $LASTEXITCODE" }
  Get-ChildItem $dir -Filter "jobtracker_*.dump" | Sort-Object LastWriteTime -Descending | Select-Object -Skip 12 | Remove-Item
  ```
- **Before every migration:** run the same script once by hand.
- **Without the client tools:** `python -m scripts.export_backup "E:\Job Tracker Backups"` (from `backend/`) writes a
  read-only JSON export of every table.
- **Restore** (test it once into a throwaway project): apply `supabase/migrations/` to the new project, then
  ```powershell
  $env:PGOPTIONS = "-c session_replication_role=replica"   # triggers off while loading: the activity log stays as it was
  & "C:\Program Files\PostgreSQL\17\bin\pg_restore.exe" --data-only --no-owner --no-privileges --dbname "<new project connection string>" <file>.dump
  ```

## Run the demo

No accounts or keys needed. Make sure no real credentials are set in the shell (the demo refuses to start if they are).

```bash
# backend (PowerShell: $env:DEMO_MODE="true"; $env:FRONTEND_URL="http://localhost:3001")
cd backend
DEMO_MODE=true FRONTEND_URL=http://localhost:3001 uvicorn app.main:app --port 8001

# frontend (PowerShell: $env:NEXT_PUBLIC_DEMO="true"; $env:NEXT_PUBLIC_API_URL="http://localhost:8001")
cd frontend
NEXT_PUBLIC_DEMO=true NEXT_PUBLIC_API_URL=http://localhost:8001 npx next dev -p 3001
```

Open http://localhost:3001. Everything you change is private to your browser; "Reset demo data" in the account
menu restores the original data.

## Limitations & next steps

- **Gemini's accuracy isn't measured yet.** The hand-labelled set has no "Recruiter Reply" e-mails, which are the ones
  that usually go to Gemini. Next: a labelled set of anonymised replies to score the AI path.
- **Backups outlive a deleted account.** `scripts/export_backup.py` writes files; a person who deletes their account is
  still in the older ones until those are deleted by hand.
- **Built for a small group** (about 20 people). Limits are held in memory, so it runs as one backend process.
- **Gmail testing-mode tokens expire after about 7 days**, so Gmail and the sending address need reconnecting weekly until the Google app is
  verified for production.
- **Sign-in through the Vercel rewrite is verified only locally** (Next's own proxy). The first production deploy
  must confirm sign-in and a full sync through `/api` before the real data is used there.
- **Ideas for next:** calendar invites for scheduled interviews, configurable follow-up and ghosting thresholds,
  CSV export, and push notifications for interview invites.

## Author

- Portfolio: https://sreeharisuresh.vercel.app
- LinkedIn: http://linkedin.com/in/sreeharisureshofficial
- GitHub: http://github.com/sreeharisureshgithub
