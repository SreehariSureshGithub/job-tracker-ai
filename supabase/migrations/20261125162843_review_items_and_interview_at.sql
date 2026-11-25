-- Step 5 schema additions: backs the Needs review page and "upcoming interviews".
-- Additive only: creates one new table and adds one nullable column. No existing rows or columns are touched.

-- 1) review_items ------------------------------------------------------------------------------------------
create table public.review_items (
  id               bigint generated always as identity primary key,
  type             text not null
                   check (type in ('unmatched_email', 'blocked_status_change', 'conflict', 'new_application')),
  app_code         text null references public.applications (app_code) on delete set null,
  gmail_message_id text null references public.emails (gmail_message_id) on delete set null,
  payload          jsonb not null default '{}'::jsonb,   -- e.g. suggested status + reason, or draft application fields
  reason           text null,
  status           text not null default 'open'
                   check (status in ('open', 'approved', 'dismissed', 'reassigned')),
  created_at       timestamptz not null default now(),
  resolved_at      timestamptz null,
  -- an item is resolved exactly when it has left the 'open' state
  constraint review_items_resolved_consistent check ((status = 'open') = (resolved_at is null))
);

-- Needs review page: open items, newest first.
create index review_items_open_idx on public.review_items (created_at desc) where status = 'open';
create index review_items_app_idx on public.review_items (app_code);
create index review_items_email_idx on public.review_items (gmail_message_id);
-- Re-running a sync must not create a second open item of the same type for the same email.
create unique index review_items_open_per_email_uidx
  on public.review_items (type, gmail_message_id)
  where status = 'open' and gmail_message_id is not null;

-- Same access model as every other table: RLS on, no policies => only the backend (secret key) can read/write.
alter table public.review_items enable row level security;

-- 2) applications.interview_at ----------------------------------------------------------------------------
-- Set from Gemini's interview_datetime (or a user edit); powers "upcoming interviews".
-- Nullable column with no default: metadata-only change, existing rows stay NULL, no UPDATE trigger fires
-- (so no activity_log rows are written and updated_at is not bumped on any application).
alter table public.applications add column interview_at timestamptz null;

-- Rollback (for reference only; NOT part of the migration):
--   alter table public.applications drop column interview_at;
--   drop table public.review_items;
