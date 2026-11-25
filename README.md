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
Mail in other threads, or after the company replied, is never a follow-up. They are counted in order. The count is
derived from the stored sent mail and written as `max(stored, derived)`, so a re-sync or a scheduled task that already
recorded the same follow-up never double counts, and a lower derived value never lowers the stored one. Drafts and
scheduled mail are ignored until actually sent. An application e-mail you sent that matches nothing becomes a `new_application` review
draft (company from the recipient domain, role from the subject).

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
