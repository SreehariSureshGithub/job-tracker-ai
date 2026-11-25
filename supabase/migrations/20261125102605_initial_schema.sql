-- BASELINE (reconstruction): already applied on the live Supabase project (version 20261125102605).
-- DO NOT APPLY to the live project. It exists so the repo can recreate the schema from scratch (e.g. a fresh
-- project or local stack). It was rebuilt read-only from the live catalog (pg_catalog / information_schema),
-- not copied from the original statement, so comments and ordering may differ from what was first run; the
-- resulting objects, constraints, defaults, indexes, triggers and RLS state match the live database.
--
-- Tables: applications, activity_log, emails, sync_state, ai_usage. review_items and applications.interview_at
-- come later, in 20261125162843_review_items_and_interview_at.sql.

-- Application codes: APP-001, APP-002, ... (not owned by a column, as on the live project).
create sequence public.app_code_seq;

-- 1) applications -----------------------------------------------------------------------------------------
create table public.applications (
  app_code             text primary key
                       default ('APP-' || lpad(nextval('public.app_code_seq')::text, 3, '0')),
  date_applied         date not null default current_date,
  company              text not null,
  role                 text not null,
  location             text null,
  platform             text not null default 'Other'
                       check (platform in ('LinkedIn', 'Indeed', 'Direct Email', 'Bayt', 'Naukrigulf',
                                           'Company Website', 'Referral', 'Other')),
  job_ref              text null,
  contact              text null,
  status               text not null default 'Waiting for Reply'
                       check (status in ('Waiting for Reply', 'Under Review', 'Moved to Next Stage',
                                         'Interview Scheduled', 'Offer', 'Rejected', 'Withdrawn', 'Ghosted')),
  last_update_date     date not null default current_date,
  latest_reply_summary text null,
  notes                text null,
  gmail_thread_ids     text[] not null default '{}'::text[],
  follow_up_count      integer not null default 0,
  last_follow_up_date  date null,
  status_locked        boolean not null default false,
  updated_by           text not null default 'app'
                       check (updated_by in ('claude', 'app', 'user')),
  created_at           timestamptz not null default now(),
  updated_at           timestamptz not null default now()
);

create index applications_company_idx on public.applications (lower(company));
create index applications_status_idx  on public.applications (status);
create index applications_threads_idx on public.applications using gin (gmail_thread_ids);

-- 2) activity_log -----------------------------------------------------------------------------------------
create table public.activity_log (
  id         bigint generated always as identity primary key,
  app_code   text null references public.applications (app_code) on delete cascade,
  actor      text not null check (actor in ('claude', 'app', 'user')),
  action     text not null check (action in ('created', 'updated', 'deleted')),
  changes    jsonb null,
  created_at timestamptz not null default now()
);

create index activity_log_app_idx on public.activity_log (app_code, created_at desc);

-- 3) emails -----------------------------------------------------------------------------------------------
create table public.emails (
  gmail_message_id text primary key,
  gmail_thread_id  text not null,
  app_code         text null references public.applications (app_code) on delete set null,
  from_address     text null,
  subject          text null,
  received_at      timestamptz null,
  classification   text null
                   check (classification in ('Rejection', 'Interview', 'Assessment', 'Recruiter Reply',
                                             'Auto-ack', 'Application Confirmation', 'Irrelevant', 'Unknown')),
  confidence       numeric(3, 2) null,
  summary          text null,
  summary_source   text not null default 'pending'
                   check (summary_source in ('ai', 'rules', 'pending')),
  needs_review     boolean not null default false,
  processed_at     timestamptz not null default now()
);

create index emails_app_idx     on public.emails (app_code);
create index emails_thread_idx  on public.emails (gmail_thread_id);
create index emails_pending_idx on public.emails (summary_source) where summary_source = 'pending';

-- 4) sync_state -------------------------------------------------------------------------------------------
create table public.sync_state (
  key        text primary key,
  value      jsonb not null,
  updated_at timestamptz not null default now()
);

-- 5) ai_usage ---------------------------------------------------------------------------------------------
create table public.ai_usage (
  id               bigint generated always as identity primary key,
  called_at        timestamptz not null default now(),
  model            text not null,
  purpose          text null,
  gmail_message_id text null,
  tokens_in        integer null,
  tokens_out       integer null,
  latency_ms       integer null,
  success          boolean not null,
  error            text null
);

create index ai_usage_called_idx on public.ai_usage (called_at desc);

-- 6) Trigger functions ------------------------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path to ''
as $function$
begin
  new.updated_at := now();
  return new;
end $function$;

-- Every insert/update on applications is recorded in activity_log, attributed to new.updated_by.
-- (updated_at is excluded from the diff; an update that changes nothing else logs nothing.)
create or replace function public.log_application_change()
returns trigger
language plpgsql
set search_path to ''
as $function$
declare diff jsonb;
begin
  if tg_op = 'INSERT' then
    insert into public.activity_log (app_code, actor, action, changes)
    values (new.app_code, new.updated_by, 'created', to_jsonb(new));
    return new;
  elsif tg_op = 'UPDATE' then
    select jsonb_object_agg(n.key, jsonb_build_object('from', o.value, 'to', n.value))
      into diff
    from jsonb_each(to_jsonb(new)) n
    join jsonb_each(to_jsonb(old)) o using (key)
    where n.value is distinct from o.value
      and n.key not in ('updated_at');
    if diff is not null and diff <> '{}'::jsonb then
      insert into public.activity_log (app_code, actor, action, changes)
      values (new.app_code, new.updated_by, 'updated', diff);
    end if;
    return new;
  end if;
  return null;
end $function$;

create trigger applications_set_updated_at
  before update on public.applications
  for each row execute function public.set_updated_at();

create trigger applications_log_change
  after insert or update on public.applications
  for each row execute function public.log_application_change();

-- 7) Row level security -----------------------------------------------------------------------------------
-- RLS is enabled on every table and there are NO policies: the anon / authenticated API roles can read and
-- write nothing. Only the backend (service/secret key, which bypasses RLS) can access the data.
alter table public.applications enable row level security;
alter table public.activity_log enable row level security;
alter table public.emails       enable row level security;
alter table public.sync_state   enable row level security;
alter table public.ai_usage     enable row level security;

-- Note: Supabase's default privileges also grant table privileges to anon/authenticated; RLS (above) is what
-- blocks them. The live project has those default grants and they are intentionally not changed here.
