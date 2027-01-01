# ApplTrack – Build Spec

## 1. Overview
A personal job-application tracker for an AI engineer's job search in the UAE. It reads the user's Gmail,
detects recruiter replies, classifies them (rules first, Gemini fallback), updates application statuses,
and shows a dashboard of insights.

Goals:
- Daily-use tool for the owner's job search, which the people the owner invites can use for theirs
- Portfolio piece showing backend, frontend, data and applied-AI engineering
- Free to run (free tiers only), except Gemini: mail is personal, so it needs a paid key or none

Key principles:
- **Sync on open** (no background jobs in v1): when the user opens or logs in, the app syncs Gmail (if connected) and shows what changed
- **Supabase is the single source of truth.** The database already exists and contains 169 applications. Do NOT recreate or drop tables
- **Nobody can ever see, change or guess at another person's data.** In doubt: refuse, answer 404, write nothing
- Claude (via the Supabase connector) also edits the same data; the app must coexist with it (see section 5)

## 2. Tech stack
- **Backend:** Python 3.11+, FastAPI, `supabase` Python client (or `psycopg`), `google-api-python-client`, `google-auth-oauthlib`, `google-genai`
- **Frontend:** Next.js (App Router) + TypeScript + Tailwind + shadcn/ui; Recharts for charts
- **Database:** Supabase Postgres (an existing project; its URL and keys live only in `backend/.env` and the host's settings)
- **AI:** Gemini API (Flash / Flash-Lite model, configurable), optional, with a key from a Google project with billing switched on: Google's terms do not allow personal information on the free service
- **Auth:** Google OAuth. Signing in and connecting Gmail are separate steps. Separate accounts, by invitation: the owner (the address in `ALLOWED_EMAIL`) and the people the owner has added, each with their own data
- **Hosting (after local works):** Vercel (frontend), Render free tier (backend)
- Frontend never talks to Supabase or Gemini directly; everything goes through the backend

## 3. Environment variables
Backend `.env` (never commit; add `.env*` to `.gitignore`; provide `.env.example` with blank values):
```
SUPABASE_URL=
SUPABASE_SECRET_KEY=            # sb_secret_... (backend only)
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash   # configurable
GEMINI_RPM_LIMIT=8              # set ~20% below real limits shown in AI Studio
GEMINI_RPD_LIMIT=200
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
GOOGLE_REDIRECT_URI=http://localhost:8000/auth/callback
ALLOWED_EMAIL=you@example.com
SESSION_SECRET=                 # random string
FRONTEND_URL=http://localhost:3000
GHOSTED_AFTER_DAYS=21
FOLLOW_UP_AFTER_DAYS=7
```
Frontend `.env.local`: `NEXT_PUBLIC_API_URL=http://localhost:8000`; optional `NEXT_PUBLIC_CONTACT_EMAIL`, the address shown on `/privacy`

Google OAuth: Cloud project is owned by the dev account; the consent screen is External / Testing, so every person
who is to sign in must also be listed there as a test user, and so must the sending address. Scopes: `openid`, `email`, `profile`,
`https://www.googleapis.com/auth/gmail.readonly`, `https://www.googleapis.com/auth/gmail.send` (sending address only).
All the steps below come back to the one registered redirect URI; the server, never the browser, keeps which one was started
(with its state and PKCE verifier).
- **Sign in** (`GET /auth/login?tz=<IANA zone>`): `openid`, `email`, `profile` only, no offline access. It creates the
  session and neither reads nor writes the Gmail connection. It gets in: a verified address on the People list that is not
  blocked, whose Google account id is the one stored at its first sign-in; and `ALLOWED_EMAIL`, which is always the owner.
  Addresses are compared without capitals and, for Gmail, without dots and "+" parts. Every refusal looks the same
  (`/login?error=not_allowed`) and does not say whether the address is on the list. `tz` sets the time zone at the first
  sign-in only. A successful sign-in also ends, on the server, the session the browser had when it began, whoever's it
  was; a refused one ends none.
- **Connect Gmail** (`GET /auth/connect-gmail`, signed-in users): account chooser, then the permission screen, with those
  scopes plus `gmail.readonly` and offline access. It never ends the session and goes back to Settings with the outcome. A
  person connects only their own mail: the Google account and address they sign in with (for the owner, the address
  connected before if there was one, and the same Google account). For any other, nothing is stored, and the permission is withdrawn unless that account
  belongs to somebody else on the list or is the mailbox the owner's connection names (withdrawing it would end their
  connection), or is the address that sends the invitations. If Gmail access is not ticked, nothing
  changes.
- **Connect sending address** (`GET /auth/connect-sending`, owner only; a member goes to `/`): account chooser and permission
  screen with `openid`, `email` and `gmail.send` only, offline, without `include_granted_scopes`. Any Google account may be
  chosen. Its state begins with `send.`, which tells the callback which flow it was (`sign_ins` knows only login and connect);
  the stored state decides, never the browser's. Ends at `/settings?sending=` connected, cancelled, not_granted, expired, failed or
  no_refresh_token. Nothing is stored unless connected, and a refusal withdraws nothing. No other flow asks for `gmail.send`.
- **Disconnect** (`POST /gmail/disconnect`): stops a running sync between two e-mails, deletes the stored token, records
  the date and withdraws the permission at Google (if Google cannot be reached the token is deleted anyway, and Settings says
  how to remove the access in the Google account). The account, applications and history stay.

Testing-mode refresh tokens expire after ~7 days, so handle `invalid_grant` with a "Reconnect Gmail" prompt (for the sending
address: "Sending has stopped. Connect the address again.", which shows only once the next e-mail has been tried). Disconnected
on purpose is a different state from expired: no warning and no error.
Tell the user exactly which redirect URIs to add in Google Cloud Console.

## 4. Database (already exists in Supabase; inspect before coding)

### users, and `user_id` everywhere
`users`: id (uuid), email (unique by `email_key`: capitals and, for Gmail, dots and "+" parts do not count), google_id
(set at the first sign-in), name, picture, role (`owner`, at most one, or `member`), status (`invited`, `active`,
`blocked`), time_zone (default `Asia/Dubai`), created_at, joined_at, last_sign_in_at.
`applications`, `emails`, `activity_log`, `review_items`, `ai_usage` and `sync_state` have `user_id` (NOT NULL, can never
change). Keys and links are per person: applications (user_id, app_code), emails (user_id, gmail_message_id), sync_state
(user_id, key), and every link between tables includes user_id, so the database refuses a link between two people.
`sessions` and `sign_ins` (sign-ins in progress) have one row each; `app_code_counters` holds each person's last code
number.
The accounts come in two migrations so that going back stays possible (`supabase/rollbacks/`), run with
`backend/scripts/migrate_accounts.py`. Step 1 adds everything and gives the existing rows, and by default every new one, to
the owner, so the single-user backend keeps working. Step 2, only with the new backend running, removes the default and
allows other people. Step 3 (`20261231010000_joining.sql`) adds `users.welcomed_at` (empty: the welcome steps are shown), the
review item type `unsure_email`, and `delete_person(p_user)`, which deletes every row of one person in one transaction and
refuses the owner.

### applications
| column | type | notes |
|---|---|---|
| app_code | text, key with user_id | `APP-###`, counted per person by a trigger (everybody starts at APP-001; the owner's numbering goes on). Never set manually for new rows |
| date_applied | date | |
| company, role | text | required |
| location | text | |
| platform | text | one of: LinkedIn, Indeed, Direct Email, Bayt, Naukrigulf, Company Website, Referral, Other |
| job_ref | text | job URL or platform job ID |
| contact | text | |
| status | text | one of: Waiting for Reply, Under Review, Moved to Next Stage, Interview Scheduled, Offer, Rejected, Withdrawn, Ghosted |
| last_update_date | date | |
| latest_reply_summary | text | |
| notes | text | |
| gmail_thread_ids | text[] | GIN indexed; used for matching emails |
| follow_up_count | int | |
| last_follow_up_date | date | |
| status_locked | bool | if true, automation may NOT change status |
| updated_by | text | 'claude' / 'app' / 'user'. **Must be set explicitly on EVERY insert and update** (see below) |
| created_at, updated_at | timestamptz | updated_at maintained by trigger |

**Actor attribution:** the `applications_log_change` trigger records `new.updated_by` as the actor. If an UPDATE
does not set `updated_by`, the previous value is carried over and the change is attributed to the wrong actor
(all 169 existing rows currently have `updated_by='claude'`). All app writes go through a single write helper
that always sets `updated_by`; cover this with a unit test.
The backend reaches the six personal tables only through a view tied to one person (`app/user_db.py`), which adds the
user to every read, change and delete and sets it on every insert. The unscoped client is used for sign-in, sessions, the
People list, the readiness probe and scripts, and nowhere else.

### activity_log (auto-filled by trigger; app only reads it)
id, user_id, app_code, actor (claude/app/user), action (created/updated/deleted), changes jsonb (`{field: {from, to}}`), created_at.
Note: the trigger only fires on INSERT/UPDATE (deletes are not logged), and the FKs from `activity_log` and `emails`
have no ON DELETE action, so deleting an application would fail. v1 has no delete; use status Withdrawn instead.

### emails (app-owned)
gmail_message_id PK, gmail_thread_id, app_code (nullable FK), from_address, subject, received_at,
classification (Rejection, Interview, Assessment, Recruiter Reply, Auto-ack, Application Confirmation, Irrelevant, Unknown),
confidence numeric(3,2), summary, summary_source (ai/rules/pending), needs_review bool, processed_at.

### ai_usage (app-owned)
id, called_at, model, purpose, gmail_message_id, tokens_in, tokens_out, latency_ms, success, error.

### sync_state (app-owned key/value)
Per person. Keys to use: `last_sync_at`, `last_history_id`, `gmail_refresh_token` (encrypted at rest with a key derived from
`TOKEN_ENCRYPTION_KEY`; `{}` once disconnected), `gmail_connection` (the address connected, when, and if disconnected since
when) and `gmail_caught_up` (the connection whose first sync has finished). The token and the connection are written in one
statement. The owner's rows also hold `invite_sender` (the sending address, its token encrypted the same way, when it was
connected and, if Google no longer accepts it, when it stopped) and `invite_mail` (by person id what became of the last invitation
e-mail, and the times of those of the last 24 hours; never an address).

RLS is enabled on all tables with no policies: only the backend (secret key) can access. Keep it that way.
Any schema change must be a new migration file in `supabase/migrations/`; never drop existing data.
Show each migration to the user before applying it.

### Schema additions (new migration, applied at the start of build step 5)
These do not exist yet and are required by the spec:
- **`review_items`** (backs the Needs review page and `/review` endpoints): `id bigint identity PK`,
  `type text` check in (`unmatched_email`, `blocked_status_change`, `conflict`, `new_application`),
  `app_code text null FK → applications`, `gmail_message_id text null FK → emails`,
  `payload jsonb` (e.g. suggested status + reason, or draft application fields), `reason text`,
  `status text default 'open'` check in (`open`, `approved`, `dismissed`, `reassigned`),
  `created_at timestamptz default now()`, `resolved_at timestamptz null`. RLS enabled, no policies.
- **`applications.interview_at timestamptz null`**: set from Gemini's `interview_datetime` (or user edit);
  powers "upcoming interviews". Column add only; existing rows untouched.

## 5. Coexistence rules (Claude, app, user)
1. Reference applications by `user_id` and `app_code`. A code alone names nobody's row: everybody has an APP-001.
2. The app sets `updated_by='app'` for automated writes and `'user'` for writes from the UI.
3. Optimistic concurrency, done atomically: `UPDATE applications SET ... WHERE user_id = $0 AND app_code = $1 AND updated_at = $2`
   using the `updated_at` the app read. If 0 rows are affected, the row changed in between: skip the automated
   write and create a `conflict` review item instead. (Do not re-read then update in two steps.)
4. Automation never overwrites a status set by `user` or `claude` with a less-advanced status, and never touches rows with `status_locked = true`. It may only suggest (needs_review).
5. Status progression order for "less advanced": Waiting for Reply < Under Review < Moved to Next Stage < Interview Scheduled < Offer. Rejected/Withdrawn are terminal; Ghosted can be overridden by any real reply.
   **Ghosted is computed, not written by automation:** an application counts as ghosted in stats/UI when status is
   Waiting for Reply and there has been no reply for `GHOSTED_AFTER_DAYS` since `last_update_date`. Only the user
   (or Claude) may set `status = 'Ghosted'` explicitly. While Gmail is disconnected, this and the follow-up reminders are
   calculated as of the day of disconnection, on every page, until the first sync after reconnecting has finished.
6. Only update the specific columns that change; never rewrite whole rows.
7. Dedup emails by `gmail_message_id` within one person's mail; skip any already in `emails`.
8. **Edits made directly in the database, by hand or by an assistant (Claude through the Supabase connector):**
   application codes and message ids are no longer unique, so **every statement must name the owner's `user_id`**: in the
   WHERE of every read, update and delete, and as a column of every insert. Look the id up first
   (`SELECT id FROM users WHERE role = 'owner'`). A WHERE on `app_code` alone can read or change another person's rows,
   and nothing in the database stops it. Read and change no other person's rows. Do not write `users`, `sessions`,
   `sign_ins` or `app_code_counters` by hand. After migration step 2 an insert without `user_id` fails.

## 6. Gmail sync (runs on app open / login and via "Sync now")
Everything here is one person's: their connection, their applications, their mail, their state. At most 2 syncs run at
once on the server and the others wait in line, never two of one person. One person's error, limit, disconnect or block
changes nothing for anybody else. Blocking ends that person's sessions and stops their running or waiting sync.

1. Load last sync time/historyId; fetch messages received since then (fallback: `after:` query). First run starts
   from the person's earliest `date_applied` (for the owner 2026-11-10), not a fixed 14 days, so no replies are missed; a
   person with no applications yet starts 14 days back.
   All 169 existing rows already have `gmail_thread_ids`, so thread matching should cover most replies.
2. Pre-filter (no AI): keep only messages whose thread ID is in any `gmail_thread_ids`, OR sender domain matches a tracked company/contact, OR sender is a known job platform/ATS (linkedin.com, indeed.com, workablemail.com, ashbyhq.com, greenhouse-mail.io, teamtailor, smartrecruiters, myworkday, oraclecloud, taleo, bayt.com, naukrigulf.com, applytojob.com, hibob.com, recruitee). Ignore everything else.
3. Match to an application: thread ID → contact email/domain → company name fuzzy match in subject/body. Unmatched job-related emails → `needs_review = true`.
4. Classify (section 7), store in `emails`, update the application per section 5: status, `latest_reply_summary`, `last_update_date`, append thread ID.
5. "Application Confirmation" emails with no matching application → create a draft suggestion in Needs review (user confirms → new application row).
6. Save new sync state. Return a summary for the "While you were away" panel.
No sync starts while Gmail is not connected; asking for one answers that it is not connected and records nothing. The first
sync after reconnecting reads from the last completed sync, however long ago (the `after:` query does not depend on Gmail's
change history), so nothing is skipped or stored twice. Mail waiting for the AI stays waiting meanwhile.
Strip signatures, quoted replies and HTML before processing. Never store full email bodies; store summary only.

## 7. Classification
**Rules first** (keyword/regex, case-insensitive, **word-boundary matches** so "test" does not hit "latest"/"contest";
prefer phrases over single words for weak signals like "availability"; tune against the labelled fixture set),
output classification + confidence:
- Rejection: "unfortunately", "not moving forward", "other candidates", "will not move forward", "not selected", "did not select"
- Interview: "interview", "schedule a call", "availability", "meet with", "calendly"
- Assessment: "assessment", "hackerrank", "codility", "test", "assignment", "hirevue"
- Auto-ack: "we have received your application", "thank you for applying", "application received"
- Application Confirmation: LinkedIn "application was sent", Indeed "application submitted"
Rule-based summary: a rejection, interview, assessment, reminder or message that a template or confident rules decided gets a sentence of ours saying what happened (company, role, any stated deadline, and for a message the sentence that asks something); otherwise the first 1–2 meaningful sentences of the cleaned body.

**Gemini fallback** only when rules have confidence < 0.8 or conflicting matches. Send trimmed body (max ~2,000 chars), sender domain and subject; remove phone numbers and personal names where possible. Request JSON only:
```json
{"classification": "Rejection|Interview|Assessment|Recruiter Reply|Auto-ack|Application Confirmation|Irrelevant",
 "confidence": 0.0, "summary": "one or two sentences", "action_needed": "string or null",
 "interview_datetime": "ISO string or null"}
```
Validate JSON (Pydantic); on invalid output, retry once, then fall back to rules. Version prompts in `prompts/` with a version tag logged in `ai_usage.purpose`.

## 8. Gemini rate limiter
- **The server's Gemini key is used for the owner only.** Anybody else can add a key of their own in a pop-up after the welcome
  steps or in Settings (`app/own_key.py`): used for them only, 8 calls a minute, 200 a day and 40 per sync, encrypted in their
  `sync_state` row `gemini_key` and bound to them. Without it nothing of theirs is sent: an unclear mail stays `pending`
  with an open `unsure_email` question (`app/unsure.py`), and their weekly insight and job-link extraction work without
  AI. A key added later reads only mail whose question is still open. The key has to be from a Google project with billing
  switched on (Google's terms do not allow personal information on the free service) and its person 18 or older; without
  such a key the app works without it. Two ticks are required and checked on the server: the text
  was read and agreed to, and "This key belongs to a Google project with billing switched on." The version of the text and
  the second tick are stored with the key (`agreed`, `billing`).
- **The pop-up is shown once per person:** `GET /ai/key` answers `offer`, true for an invited person whose welcome steps are over
  while they have neither a key nor a `sync_state` row `key_offer`. That row is written when the pop-up is closed
  (`POST /ai/key/later`), with a saved key, and when a key is removed.
- **The owner without a server key** (`GEMINI_API_KEY` empty) is asked in the same way: unclear mail becomes an
  `unsure_email` question, also mail that was waiting already. With a server key it waits for the AI as before, and questions
  from the time without one close once their mail is read.
- The limiter and its counts are per person. Names removed before text is sent come from the person's own profile (`OWN_NAME` for the
  owner only).
- Track per-minute calls in memory and per-day calls from `ai_usage` (count today's rows; day resets at midnight America/Los_Angeles).
- Minute limit hit → pause, show "Waiting Ns" in the UI (the page polls the sync job), resume automatically.
- Daily limit hit → stop calling Gemini; remaining emails get rule summaries with `summary_source='pending'`; processed first on the next sync after reset.
- Gemini 429 → retry up to 3 times with exponential backoff (honor retry delay if provided), then treat as daily limit.
- Priority when quota is low: unmatched-but-job-related replies > replies on tracked applications > confirmations.
- Log every call to `ai_usage`.
- Sync never fails because of AI; status updates from rules always apply.

## 9. UI
**Global:** sidebar (Dashboard, Applications, Needs review, Settings), "Last synced X min ago" + Sync now button, dark mode, toasts, loading skeletons, empty states. Keyboard: `/` focuses search, `n` opens Add application.

**Responsive layout (mobile + laptop), applies to every page from build step 2 onward:**
- Laptop: fixed sidebar, full table view, charts in a grid.
- Mobile (<768px): sidebar becomes a bottom nav or hamburger drawer; applications table becomes a card list
  (company, role, status chip, date); Kanban scrolls horizontally one column at a time; charts stack in a single
  column; forms are full-screen.
- Tap targets at least 44px; no hover-only actions.
- Sync status bar and toasts must not cover the bottom nav.
- Check every page at 375px and 1440px widths before marking a step done.

**Sync status bar:** "Syncing… 12 of 18 emails"; "AI rate limit reached, resuming in 0:42"; "Daily AI limit reached; 5 emails got quick summaries, AI will finish after 11:00 AM (Dubai time)." Times, "today" and weeks follow the person's time zone. A sync waiting for
its turn says "Your sync starts in a moment." A member's Settings, AI usage has their key on top and the
calls made with it below (meter, 7-day chart); without a key: "Add a key to see your usage here."

**While you were away panel:** new replies since last visit grouped by type (interview first, celebration toast/confetti for Interview/Offer), each linking to the application.

**Dashboard (home):**
- Stat cards: Total applications (+this week), Waiting, Replies (human replies) & response rate, In progress (Under Review / Next Stage / Interview), Rejected, Ghosted (no reply after GHOSTED_AFTER_DAYS)
- Charts: applications per week; replies you got (bars for Rejected, Under review, Next stage or interview, Offer, as shares of all replies, with a line giving answered, no reply, ghosted and withdrawn); response rate by platform; status breakdown donut; average days to first reply
- Action panel: follow-ups due (Direct Email apps with no reply after FOLLOW_UP_AFTER_DAYS since last contact), upcoming interviews, needs-review count
- Weekly insight: one short Gemini-generated (or template-based when quota is out) insight from aggregated stats only

**Applications page:** table view (sortable, filter by status/platform/date, search; the search text is not in the address, so the browser's history does not keep it) and Kanban view (drag between statuses → updates status with updated_by='user'). Status chips: green interview/offer, blue in progress, grey waiting, amber ghosted, red rejected.

**Application detail:** all fields editable; timeline from `activity_log` + `emails` with actor chips (🤖 Claude, ⚙️ App, ✋ You) and summary-source badges (✨ AI, ⚡ Quick, ⏳ Pending); lock-status toggle; follow-up count.

**Add application:** manual form with all fields; duplicate warning (same company + similar role; note 3 duplicate company+role pairs already exist, so the warning must not block saving); optional "paste job URL/text" → Gemini extracts company, role, location, platform to prefill.

**Needs review:** unmatched emails, suggested status changes blocked by rules, conflicts, detected new applications. Each has Approve / Reassign / Dismiss. For invited people also mail nobody could read for sure, with six answers (Received, Rejection, Interview, Test, Needs a reply, Not about a job). The e-mail beside the form is read from Gmail; without a connection it is the stored summary, and says so.

**Settings:** Gmail connection (status; Connect, Reconnect, Disconnect with a confirmation; "Gmail not connected since <date>"), AI usage meter ("47/200 today, resets in 6h"), 7-day usage chart, thresholds, demo mode toggle, CSV export, time zone. For the owner also **People**: add an address,
see invited / active / blocked, joined and last sign-in, block, unblock and remove (with everything about the person). It shows nothing of anybody's applications or
mail. After Invite the person gets the invitation e-mail if a sending address is connected (see below). The mailbox of the owner's own Gmail connection, connected or disconnected,
cannot be added as another person, also when it is not the address the owner signs in with (409). For everybody: download
my data, privacy. For invited people: import older mail (up to 365 days back), your Gemini key and the calls made with it, delete my account.

**Invitation e-mails** (Settings, People; owner only): connect one Google account to send from. People shows something
about it only while it is not connected ("Invitation e-mails are off.", Connect) or has stopped ("Invitation e-mails have stopped.", Connect
again); a test e-mail and a disconnect exist as routes only. Each person is one row with a menu: Send again and Copy invitation text
(until they have joined), Block or Unblock, Remove. The person is stored first; whatever happens to the e-mail they stay invited. The row of every person not joined shows "sent", "not
sent" with the reason, or "not sure" when no answer came back. The app never repeats an e-mail by itself. Limits: one per
person in 10 minutes (also after removing and adding the address again, kept in memory only), 50 in 24 hours with the test
e-mail; what was certainly not sent does not count. Each try is noted before Google is asked, and nothing is sent if that fails.
Google can end every permission of an account when one is withdrawn: the app warns before the owner's Gmail is disconnected or a person
removed whose account also sends. When a person whose Google account is the sending address is removed or deletes their
account, the address is disconnected too, after their rows are gone: the row goes and the permission is withdrawn. If Google does not
confirm it, the deletion stands and the answer says that a permission may remain. The sending permission is used for `messages.send` only. The owner can copy the text at any time.

**Welcome** (`/welcome`, invited people only, until finished): about, Gmail, first import, done. Each step can be
skipped; the step is kept on the server, so a closed tab comes back to it. After it the app offers once, in a pop-up, to add a Gemini key.

**Privacy** (`/privacy`, no sign-in): every statement has to match the code. Of an invited person's sent mail that has nothing to
do with an application only the fact and the time are stored.

## 10. API (FastAPI)
- `GET /auth/login?tz=`, `GET /auth/connect-gmail`, `GET /auth/connect-sending`, `GET /auth/callback`, `POST /auth/logout`, `GET /auth/me`
  (id, email, name, picture, role, time_zone), `PATCH /auth/me` (time_zone)
- `GET /people` (the people, each with `invitation` and `sends_invitations`; `sending`; `invitation_text`), `POST /people`,
  `POST /people/{id}/block`, `POST /people/{id}/unblock`, `POST /people/{id}/invitation` (send again: 409 for somebody who has joined, is
  blocked or is the owner, and without a sending address; 429 over a limit), `POST /people/sending/test`, `POST /people/sending/disconnect`
  (owner only; not in the demo)
- `GET /gmail/status` (connected, disconnected, not_connected, reconnect or unreachable), `POST /gmail/disconnect`
- `POST /sync` (starts a background sync job), `GET /sync/status` (the job's progress, polled every 2 s; last error)
- `GET /applications` (filters, search, pagination), `POST /applications`, `GET /applications/{code}`, `PATCH /applications/{code}`
- `GET /applications/{code}/timeline`
- `GET /stats/overview`, `GET /stats/charts`, `GET /stats/insight`
- `GET /review`, `POST /review/{id}/resolve`
- `POST /extract-job` (paste URL/text → prefill)
- `GET /ai/usage`
- `GET /export.csv`
All endpoints except `/health`, `/health/ready` and signing in require the session of an active person (except demo
mode), and answer with that person's data only. Another person's code or id answers exactly like one that does not exist.
The ids of review items and history rows are numbered for everybody together in the database, so they are never sent as
they are: each is an opaque number, different for every person, that says nothing about order (`app/public_ids.py`; the
stored notification read marks keep the database ids).
A request may carry `X-ApplTrack-User: <person id>`; if the session is somebody else's, the answer is 409 `other_person`
and nothing is done (an old tab after somebody else signed in). Every API answer is `Cache-Control: no-store`.
An open tab is left at once when another tab signs out or finds somebody else signed in, and is covered while another
tab shows the login page, until `/auth/me` has answered that it is still the same person.

## 11. Security, demo mode, quality
- Secrets only in env vars; secret key and Gemini key never reach the browser; CORS limited to FRONTEND_URL
- Gmail scope read-only, except for the owner's sending address, whose permission can only send; store only the refresh token (encrypted) and summaries; disconnecting deletes the token and withdraws the permission
- **Demo mode:** a SEPARATE deployment (demo backend + demo frontend build) showing an invented seven-week UAE AI-engineer job search, so the app can be shown to recruiters safely. The real site's `/demo` only links to it.
  - **Switching it on:** the demo backend runs with `DEMO_MODE=true` in its own environment; the demo frontend is built with `NEXT_PUBLIC_DEMO=true` and points only at the demo backend. Demo mode is never a fallback: a real backend with missing Supabase settings fails to start.
  - **No way to real services:** a demo process never reads `backend/.env` and refuses to start if any real credential is set (Supabase, Gemini, Google client, `ALLOWED_EMAIL`, `SESSION_SECRET`, `OWN_NAME`). The data access returns an in-memory store; the real Supabase client, Gmail, Google sign-in, Gemini and URL fetching all raise in demo mode, and the real auth/Gmail/sync/AI/extraction routes are not mounted. A test runs every endpoint in demo mode with network connections and `supabase.create_client` blocked.
  - **Seed (`backend/app/demo/seed.py`):** 64 applications over seven weeks (Waiting 30, Ghosted 6, Rejected 13, Under Review 6, Next Stage 3, Interview 3 with 2 timed, Offer 1, Withdrawn 2; 2 locked), about 55 invented companies and 18 invented recruiters, about 130 e-mails, 6 open review items (every group has at least one) and 6 resolved ones, and about 125 history rows (an import by Claude, sync updates, the user's edits, Claude's corrections). Only `*.example` domains and `+971 50 000 0xxx` numbers; dates relative to today. A local-only test (skipped in CI and without credentials) reads the real data at run time and fails if any invented name also occurs there; nothing real is stored in the repo.
  - **Edits and reset:** each browser sends a random visitor id; the backend keeps a private in-memory copy per visitor (dropped after 1 hour idle, at most 200 kept, least recently used first). "Reset demo data" restores the seed; a restart or the host sleeping resets everyone.
  - **Limits per visitor:** 240 requests/min (600/min per address), 15 new applications/hour, 6 syncs/hour, 6 resets/hour, 30 link extractions/hour, 120 edits/hour, 60 review decisions/hour, 100 new visitor ids per address per hour (the limits lift by themselves when their window passes; the page retries), at most 150 applications per copy.
  - **AI and Gmail in the demo:** no Gemini calls ever. Disconnect and Connect work on the visitor's sample data (`POST /gmail/connect` stands in for Google's screen). The weekly insight is the built-in template from the demo's own numbers; the AI usage card shows invented sample history, labelled as such. "Sync now" plays a scripted sync that adds two pre-written e-mails once per visitor. Link extraction returns pre-written results for four sample `.example` links and "link extraction is disabled in the demo" for anything else; nothing is fetched.
  - Every portfolio screenshot, README image and public demo comes from demo mode, never from the real data.
- Tests: unit tests for rule classifier, matcher, rate limiter, status-precedence rules; a small labelled fixture set of anonymised emails for classifier accuracy
- README: architecture diagram, screenshots, setup steps, design decisions (rules-first AI, rate limiting, coexistence with Claude), metrics (% handled by rules, AI calls/day, classifier accuracy)

## 12. Build order (stop and let the user test after each)
1. Repo scaffold (backend + frontend), env handling, `.env.example`, `.gitignore`; connect to Supabase and list applications
2. Applications page: table, filters, search, detail view, edit, manual add (with updated_by); responsive layout shell (sidebar / bottom nav)
3. Dashboard: stat cards + charts from real data (responsive)
4. Google OAuth login restricted to ALLOWED_EMAIL; Gmail read access
5. Schema-additions migration (`review_items`, `interview_at`), then sync on open: fetch, pre-filter, match, rule classification, While-you-were-away panel
6. Gemini fallback + rate limiter + ai_usage logging + usage meter
7. Needs review page, Kanban, follow-ups, insights, paste-URL extraction
8a. Demo mode with seeded, invented data (applications, recruiters, e-mails, review items, activity), as described in section 11. Must be finished before the repo is made public.
8b. Tests, README (all screenshots taken in demo mode)
9. Deploy (Render + Vercel), add production redirect URI. The demo frontend shows a "Waking up the demo server, about 30–60 seconds" screen while the sleeping free-tier demo backend starts (it checks `/health` and continues as soon as it answers).

Before the repo is made public: 8a is done, README and portfolio screenshots come only from demo mode, and a scan of the files and full git history finds no real recruiter names, e-mail addresses, phone numbers or company names.

Acceptance: 169 existing applications visible and correct; Claude edits made in Supabase appear on refresh; app never overwrites a locked or manually-set status; sync works with AI quota at zero.