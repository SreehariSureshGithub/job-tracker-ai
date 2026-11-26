# Job Tracker AI

**[Live demo](LIVE_DEMO_URL)** (invented data, no sign-in)

Built by Sreehari Suresh to run his own AI-engineer job search in the UAE (170+ applications tracked).

**Tech stack:** FastAPI · Python · Next.js · TypeScript · Tailwind · Supabase (Postgres) · Gemini · Gmail API · Google OAuth · SSE

A personal job-search tracker that reads your Gmail, works out what each recruiter e-mail means, and keeps every
application's status, follow-ups and next steps up to date on its own. Cheap deterministic rules handle most mail,
and Gemini is asked only when the rules are unsure. It shares its data safely with Claude, which edits the same tracker.

**Highlights**
- **Rules-first AI:** 84% of real job mail is classified by rules, with no LLM call; Gemini only sees what the rules
  are unsure about.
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
  subgraph Backend["FastAPI backend"]
    API["REST API + sync stream (SSE)"]
    SYNC["Sync pipeline<br/>pre-filter → match → rules"]
    AI["AI fallback<br/>rate limiter + redaction"]
  end
  DB[("Supabase Postgres<br/>applications · emails · review_items<br/>activity_log (trigger) · ai_usage")]
  GMAIL["Gmail API<br/>(read-only)"]
  GEMINI["Gemini<br/>(only when rules are unsure)"]
  CLAUDE["Claude<br/>(Supabase connector)"]

  UI -- "session cookie, CORS-locked" --> API
  API --> SYNC
  SYNC -- "list + read mail" --> GMAIL
  SYNC -- "unsure e-mails" --> AI --> GEMINI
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
  status updates still apply, and pending mail is picked up first on the next sync with quota.
- What leaves the machine is minimised: e-mail addresses, phone numbers and personal names are redacted before a
  prompt is sent (dates are kept). Sent mail never goes to the AI.
- Gemini answers are validated strictly (JSON schema, allowed classes, confidence). A "Recruiter Reply" may only move
  a status when the sender looks like a person, so an automated "your application is under review" cannot.
- The weekly insight uses only aggregated numbers (the same ones the dashboard shows), and an answer that quotes a
  number not in the input is rejected.

### Rate limiter
Gemini's free tier has per-minute and per-day quotas. The limiter tracks calls per minute in memory and per day from
the `ai_usage` table, with the day resetting at midnight Los Angeles time (Google's quota day, including the 25-hour
day when daylight saving ends). Hitting the minute limit pauses the sync and streams "resuming in 0:42" to the UI.
Hitting the daily limit stops AI calls for the day. A 429 is retried with backoff (honouring the server's delay), then
counts as the daily limit. When quota is low, unmatched job replies go first, then replies on tracked applications,
then confirmations. Every call is logged, and Settings shows the usage meter.

### Coexistence with Claude
The same `applications` table is edited by the app, by you in the UI, and by Claude through the Supabase connector.
- Every write records who made it (`updated_by`: `app`, `user` or `claude`), and a database trigger writes an
  `activity_log` row with the exact field-by-field diff.
- Writes are atomic optimistic-concurrency updates (`… WHERE app_code = $1 AND updated_at = $2`). If the row changed
  in between, the automated write is dropped and becomes a **conflict** review item instead.
- Automation never moves a status backwards, never touches a locked row, never writes "Ghosted" (it is computed from
  21 days of silence), and asks first before letting a rejection overwrite an interview or offer that you or Claude
  set. These rules are checked exhaustively in the tests.
- Anything uncertain (an e-mail matching two applications, a detected new application, a blocked status change)
  waits in **Needs review** instead of being guessed.

### Follow-up detection
Sent mail has its own path and never counts as a reply. A follow-up is a message you sent in the original
application's thread, on a later day than the application, before anyone else wrote in that thread. Forwards,
drafts and scheduled-but-unsent mail never count. The count is derived from stored sent mail and written as
`max(stored, derived)`, so re-syncs never double count and never lower a count you or Claude set. A follow-up is
**due** for Direct Email applications with no reply 7 days after your last message, and recording one takes two
clicks so it can't happen by accident.

### Demo mode isolation
The public demo is a separate deployment of the same code, not a mode of the real one.
- `DEMO_MODE=true` is explicit and never a fallback: a real backend with missing settings fails to start.
- A demo process never reads `backend/.env`, and refuses to start if any real credential is set (Supabase, Gemini,
  Google client, allowed e-mail, session secret, owner name).
- Its database client is an in-memory store that mirrors the real schema's defaults and triggers. Supabase, Gmail,
  Google sign-in, Gemini and URL fetching all raise in demo mode, and the real sign-in/Gmail/sync/AI routes are not
  mounted. A test runs every endpoint in demo mode with network connections blocked.
- Each visitor gets a private copy of the seed (reset on demand, dropped after an hour idle), with per-visitor rate
  limits. Sync is scripted, the insight is the template, and link extraction only works for four sample links.

### Privacy: no real data in the repository
- Test fixtures and the demo seed use invented names, `.example` domains and placeholder phone numbers.
- The git history was rewritten early on so that no real names, companies or addresses appear in any commit.
- A local-only test reads the real data at run time (never in CI) and fails if an invented demo name happens to
  match a real one; it stores nothing.
- Gmail access is read-only; the refresh token is stored encrypted; only summaries are kept, never full bodies.

## Metrics

| What | Value |
|---|---|
| Real job-related replies (my mailbox) handled by rules vs Gemini | **84% rules / 16% Gemini** (149 / 29) |
| All real incoming mail stored by the sync | 85% rules / 15% Gemini (340 / 59); all 83 sent e-mails by rules |
| Gemini calls on the first full sync day | 114 (99 succeeded; the rest were "model overloaded" errors) |
| Small hand-labelled set (57 e-mails): decided by rules alone | **82%** (47), and **all 47 correct** |
| Same set: the rules' answer, counting the e-mails they would pass to Gemini | right for **95%** (54 of 57) |
| Status-precedence rules | **432 combinations tested exhaustively** |

Accuracy per class is printed by `pytest tests/test_spec_section11.py -s`. The labelled set has no "Recruiter
Reply" examples yet: those are the e-mails that usually go to Gemini, so Gemini's own accuracy is not measured here.

## Run the real app

You need a Supabase project, a Google Cloud project and (optionally) a Gemini API key.

1. **Database:** apply the files in `supabase/migrations/` to your Supabase project in order.
2. **Google:** enable the Gmail API and create an OAuth client (type Web application) with the redirect URI
   `http://localhost:8000/auth/callback`. Consent screen: External, Testing, with your account as a test user;
   scopes `openid`, `email`, `profile`, `gmail.readonly`. (Testing-mode tokens expire after about 7 days, after
   which Settings shows "Reconnect Gmail".)
3. **Backend:**
   ```bash
   cd backend
   python -m venv .venv
   .venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
   pip install -r requirements-dev.txt
   cp .env.example .env              # fill in Supabase, Google, ALLOWED_EMAIL, SESSION_SECRET, optional GEMINI_API_KEY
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
- **Single-user by design.** One allowed Google account; the schema has no per-user separation.
- **Gmail testing-mode tokens expire after about 7 days**, so Gmail needs reconnecting weekly until the Google app is
  verified for production.
- **Ideas for next:** calendar invites for scheduled interviews, configurable follow-up and ghosting thresholds,
  CSV export, and push notifications for interview invites.

## Author

- Portfolio: https://sreeharisuresh.vercel.app
- LinkedIn: http://linkedin.com/in/sreeharisureshofficial
- GitHub: http://github.com/sreeharisureshgithub
