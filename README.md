# Job Tracker AI

Personal job-application tracker: reads Gmail, classifies recruiter replies (rules first, Gemini fallback),
updates application statuses in Supabase, and shows a dashboard. See [spec.md](spec.md) for the full spec.

> Work in progress: build step 4 (Google login + Gmail access).

## Layout
- `backend/` FastAPI (Python 3.11+)
- `frontend/` Next.js (App Router) + TypeScript + Tailwind
- `supabase/migrations/` schema changes (new files only, never edit applied ones)
- `prompts/` versioned Gemini prompts

## Run locally

Backend:
```bash
cd backend
python -m venv .venv
.venv\Scripts\activate            # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt
cp .env.example .env              # then fill SUPABASE_URL and SUPABASE_SECRET_KEY
# Until Google login exists (build step 4), set AUTH_DISABLED=true in .env (localhost only)
uvicorn app.main:app --reload --port 8000
pytest
```

Frontend:
```bash
cd frontend
npm install
cp .env.example .env.local
npm run dev                       # http://localhost:3000
```

## Google sign-in (build step 4)

1. In Google Cloud Console, enable the Gmail API and create an OAuth client (type: Web application) with the
   authorized redirect URI `http://localhost:8000/auth/callback` (add the production URI when deploying).
2. Consent screen: External, publishing status Testing, with the owner's Google account as a test user;
   scopes `openid`, `email`, `profile`, `gmail.readonly`.
3. In `backend/.env` set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `ALLOWED_EMAIL`, a random `SESSION_SECRET`
   (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) and `AUTH_DISABLED=false`.
4. Testing-mode refresh tokens expire after about 7 days; Settings then shows "Reconnect Gmail".

Never commit `.env*` files other than `.env.example`.

## Gmail sync (build step 5)

Opening the app runs a sync (unless one finished in the last 10 minutes); "Sync now" runs one on demand.

1. List mail since the last sync (first run: since the earliest `date_applied`).
2. Pre-filter without AI: tracked thread, tracked contact/company domain, or a known job platform / ATS sender.
3. Match to an application: thread ID, then contact e-mail/domain, then company name. Several equally good
   candidates, or only a weak match (company named in the body, or a near-miss spelling), is never guessed: it
   becomes a review item.
4. Classify with rules (word-boundary phrases, conditional sentences such as "if you are shortlisted…" are
   down-weighted). Unsure emails are stored as `summary_source = pending` for the AI step.
5. Apply the coexistence rules: never touch a locked row, never regress a status, never overwrite a status you or
   Claude set with something less advanced, ask (review item) when a rejection would overwrite an advanced status.
   Writes go through one helper that always sets `updated_by = 'app'` and is optimistic-concurrency checked; a lost
   race becomes a `conflict` review item.

Sent mail has its own path (`backend/app/outbound.py`), separate from incoming replies. It is stored with
`direction = 'out'`, never counts as a reply, never changes a status or reply summary, and never reaches the AI.
A follow-up is a message you sent in the original application's thread (the thread of the first mail you sent
there, which is the application), on a later day than the application, before anyone else has written in that thread.
Mail in other threads, after the company replied, or forwarded ("Fwd:" / "FW:") is never a follow-up. They are counted in order. The count is
derived from the stored sent mail and written as `max(stored, derived)`, so a re-sync or a scheduled task that already
recorded the same follow-up never double counts, and a lower derived value never lowers the stored one. Drafts and
scheduled mail are ignored until actually sent. An application e-mail you sent that matches nothing becomes a `new_application` review
draft (company from the recipient domain, role from the subject).

## AI fallback (build step 6)

Rules classify most mail for free. Gemini is asked only about incoming mail the rules are unsure about (confidence
below 0.8, or two competing strong classes), never about sent mail, and never required: with no key, no quota, a wrong
model or an outage the sync still finishes, rule-based status updates still apply, and the unsure mail waits as
`pending` (shown as "Pending") until AI is available. Pending mail from earlier syncs is picked up first on the next
sync with quota.

- **What is sent** (`backend/app/prompting.py`): the sender's domain (never the address), the subject and at most
  ~2,000 characters of the cleaned body, with e-mail addresses, phone numbers, known names (yours, the sender's,
  recipients'), greeting names and signature blocks removed. Best effort, not a guarantee: set `OWN_NAME` in
  `backend/.env` to always strip your name, and run `python -m scripts.ai_preview` to see exactly what would be sent
  and a leak check (it calls nothing and uses no quota).
- **Prompt** is versioned in `backend/prompts/` (current: `classify_v2.md`); the version is logged in `ai_usage.purpose`.
  v2 spells out that acknowledgements, account / candidate-profile invitations, match scores and platform marketing are
  never a "Recruiter Reply" (v1 let the AI promote three such mails to Under Review). The
  e-mail text is treated as data (the prompt says to ignore instructions inside it) and the answer must validate against
  a strict schema (fixed class list, confidence 0-1) or it is discarded after one retry. A hostile e-mail can still
  mislead the classification, so AI-driven status changes go through the same coexistence rules as rule-driven ones
  (never touches locked rows, never regresses a status, asks before overwriting an advanced one).
- **A "Recruiter Reply" needs a person** (`backend/app/senders.py`): it only moves an application when the sender looks
  human (a personal name or a personal address, not noreply / info / shortlist / careers / system mailboxes). Job-board
  relays of a person's message ("New Message from <Company>", "<Name> sent you a message") count as a person. Otherwise
  the e-mail is stored with its summary and the application is left alone. Rejections, interviews and assessments from
  ATS mailers still count as before.
- **One call per e-mail, written immediately**: AI answers are requested one e-mail at a time in date order and each is
  written before the next call, so an interrupted sync never pays twice for the same e-mail. When quota is low, the
  most important e-mails are chosen first (see priority below); progress updates per e-mail.
- **Rate limiter** (`ai_limiter.py`, `ai.py`): per-minute calls in memory (the sync pauses, shows "resuming in 0:42"
  and resumes), per-day calls counted from `ai_usage` with the day ending at midnight America/Los_Angeles. HTTP 429:
  retry up to 3 times with exponential backoff (Gemini's own delay when given), then treated as the daily limit. 5xx:
  retried with backoff. 401/403/404 (bad key, model not available to your key): stop at once. Every HTTP request is
  logged to `ai_usage`. Priority when quota is low: unmatched job-related replies, then replies on tracked
  applications, then everything else.
- **Config** (`backend/.env`): `GEMINI_API_KEY`, `GEMINI_MODEL` (default `gemini-3.5-flash-lite`: high free-tier
  limits and enough for classification; model names retire, `gemini-2.5-flash` no longer works for new keys),
  `GEMINI_THINKING_LEVEL` (default `minimal`; the older `thinkingBudget: 0` is rejected by Flash-Lite with HTTP 400 and
  full Flash spends ~350 thinking tokens per e-mail without it; blank sends no thinking setting),
  `GEMINI_RPM_LIMIT` and `GEMINI_RPD_LIMIT` (set about 20% below the limits AI Studio shows for your project and model;
  0 turns AI off). Settings shows today's usage ("47 / 200 today, resets in 6 h"), a 7-day chart and the last AI error.
- Free-tier data can be used by Google to improve its products; that is the trade-off accepted for the free tier.

**One-time sent-mail backfill.** Sent mail used to be skipped, and the incremental window (since the last sync) never
reaches back to it. Until it has completed once, a sync also lists all sent mail from the earliest `date_applied`
(already-stored mail is skipped) and, after a clean run, records `sent_backfill_done` in `sync_state` so it never
repeats. A rate-limited or failed run does not record it and simply resumes next time. Follow-ups are counted once at the
end of a clean run from all stored mail of an application, never while mail is still arriving: the stored count is never
lowered, so a count made from half-fetched data (a follow-up that looks like it came before the company replied only
because the reply had not been fetched yet) would otherwise stay wrong forever. After an unclean run the affected
applications are remembered (`followups_dirty`) and counted by the next clean one.

Preview what a sync would do without writing anything (reads Gmail and Supabase, prints counts only):

```bash
cd backend
python -m scripts.sync_dry_run
```

Migrations live in `supabase/migrations/`. The first two (`initial_schema`, `revoke_public_rpc_rls_auto_enable`)
are reconstructions of what is already applied on the live project and are for recreating the schema elsewhere;
do not re-apply them to the live project.

Backend tests: `cd backend && python -m pytest`. The classifier is tested against a small labelled fixture set
(`backend/tests/fixtures/emails.json`).

## Review, Kanban, follow-ups, insight, job extraction (build step 7)

- **Needs review** (`/review`): every item the sync left for you, with Approve / Reassign / Dismiss. Approving an
  unmatched e-mail attaches it (thread added; a reply's status applies when it is a step forward or a rejection, never on
  a locked row); a blocked status change applies the suggested status as your decision; a conflict re-applies the change
  on top of the current row (thread lists merged); a detected application opens the add form prefilled and creates it.
  Every write is yours (`updated_by='user'`), optimistic-concurrency checked, and nothing is ever deleted.
- **Kanban** (Applications → Board): one column per status; drag a card on a laptop or use its "Move to" menu anywhere,
  with Undo. On a phone the columns scroll one at a time.
- **Dashboard action panel**: Direct Email follow-ups due (no reply `FOLLOW_UP_AFTER_DAYS` after your last contact) with
  "Mark followed up", upcoming interviews, open review items.
- **Weekly insight**: one sentence from aggregated numbers only (never e-mail content), written by Gemini when quota allows
  and rejected if it contains any number not in the input; otherwise a template. Cached per week.
- **Paste a job link or text** in Add application to prefill company, role, location and platform (page structured data
  first, then Gemini). The server fetches only public http(s) pages: private, loopback and link-local addresses are refused,
  also after redirects, with size and time limits. Sites that block fetching (LinkedIn usually) need the text pasted.
