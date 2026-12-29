-- Separate accounts, step 1 of 2. Run it through backend/scripts/migrate_accounts.py, as ONE transaction.
-- After this step the backend that was live before it keeps working, unchanged: every row is the owner's, and a row
-- written without a user is given to him by a temporary default. Step 2 takes that default away. Until then nobody but
-- the owner can exist in `users`, so no other person's data can ever fall to him.
-- Way back: supabase/rollbacks/accounts_step_1_back.sql.
--
-- The owner's address is not written here (the repository is public). It comes from the setting
-- appltrack.owner_email, which the script sets for this transaction only.
-- Needs PostgreSQL 15 or later (`on delete set null (column)`).

set local lock_timeout = '5s';  -- give up rather than make the live app queue behind a lock that is not coming
-- Everything at once and in this order, so that nothing is written between the copy below and the commit.
lock table public.applications, public.activity_log, public.emails, public.review_items, public.sync_state,
  public.ai_usage in access exclusive mode;

do $$
begin
  if to_regclass('public.users') is not null then
    raise exception 'Step 1 has already been applied.';
  end if;
end $$;

-- 1) people -----------------------------------------------------------------------------------------------

-- Two spellings of one mailbox are one person. For Gmail, dots and "+..." before the @ do not count and
-- googlemail.com is gmail.com; for everybody else only capitals do not. The backend has the same rule
-- (app/people.py email_key).
create function public.email_key(address text)
returns text
language sql
immutable strict parallel safe
set search_path to ''
as $function$
  select case
    when split_part(lower(address collate "C"), '@', 2) in ('gmail.com', 'googlemail.com')
      then replace(split_part(split_part(lower(address collate "C"), '@', 1), '+', 1), '.', '') || '@gmail.com'
    else lower(address collate "C")
  end
$function$;

create table public.users (
  id              uuid primary key default gen_random_uuid(),
  -- printable ASCII on both sides of one @: a look-alike letter from another alphabet is not the same address
  email           text not null check (email ~ '^[!-?A-~]+@[!-?A-~]+$'),
  email_key       text generated always as (public.email_key(email)) stored unique
                  check (email_key !~ '^@'),
  google_id       text unique,           -- set at the first sign-in and compared from then on
  name            text,
  picture         text,
  role            text not null default 'member' check (role in ('owner', 'member')),
  status          text not null default 'invited' check (status in ('invited', 'active', 'blocked')),
  time_zone       text not null default 'Asia/Dubai',
  created_at      timestamptz not null default now(),
  joined_at       timestamptz,
  last_sign_in_at timestamptz,
  constraint users_owner_active check (role <> 'owner' or status = 'active'),
  constraint users_only_owner_until_step_2 check (role = 'owner')
);
create unique index users_one_owner_uidx on public.users (role) where role = 'owner';

-- The number of the last application code handed out to each person.
create table public.app_code_counters (
  user_id     uuid primary key references public.users (id) on delete cascade,
  last_number integer not null check (last_number >= 0)
);

-- One row per signed-in device and per sign-in in progress (both were one shared JSON value in sync_state).
create table public.sessions (
  id_hash    text primary key,
  user_id    uuid not null references public.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  seen_at    timestamptz not null default now()
);
create index sessions_user_idx on public.sessions (user_id, created_at desc);

create table public.sign_ins (
  id_hash      text primary key,
  state        text not null,
  verifier     text not null,
  purpose      text not null check (purpose in ('login', 'connect')),
  session_hash text,
  time_zone    text,
  created_at   timestamptz not null default now()
);
create index sign_ins_created_idx on public.sign_ins (created_at);

-- 2) the owner, and user_id on everything personal ----------------------------------------------------------
-- The column is added WITH the owner's id as a constant default: existing rows get it without being rewritten, so no
-- trigger fires, no updated_at moves and no activity_log row appears. The same default then serves the old backend.
do $$
declare
  address  text := nullif(btrim(current_setting('appltrack.owner_email', true)), '');
  has_rows boolean := exists (select 1 from public.applications) or exists (select 1 from public.emails)
                   or exists (select 1 from public.activity_log) or exists (select 1 from public.review_items)
                   or exists (select 1 from public.sync_state) or exists (select 1 from public.ai_usage);
  owner_id uuid;
  clause   text := '';
  t        text;
begin
  if address is null and has_rows then
    raise exception 'appltrack.owner_email is not set and there are rows that need an owner. Run scripts/migrate_accounts.py.';
  end if;
  if address is not null then
    -- an owner with rows has been using the app: without joined_at his next sign-in would count as his first
    insert into public.users (email, role, status, joined_at)
    values (address, 'owner', 'active', case when has_rows then now() end)
    returning id into owner_id;
    clause := format('default %L', owner_id);
    -- where the sequence stands, not the highest code: a deleted code is not handed out again
    insert into public.app_code_counters (user_id, last_number)
    select owner_id, case when is_called then last_value else last_value - 1 end from public.app_code_seq;
  end if;
  foreach t in array array['applications', 'emails', 'activity_log', 'review_items', 'sync_state', 'ai_usage'] loop
    execute format('alter table public.%I add column user_id uuid not null %s references public.users (id)', t, clause);
  end loop;
end $$;

-- 3) keys and links carry the user ---------------------------------------------------------------------------
-- A link names (user_id, ...), so the database itself refuses a link from one person's row to another's.
alter table public.activity_log drop constraint activity_log_app_code_fkey;
alter table public.emails       drop constraint emails_app_code_fkey;
alter table public.review_items drop constraint review_items_app_code_fkey;
alter table public.review_items drop constraint review_items_gmail_message_id_fkey;

alter table public.applications drop constraint applications_pkey;
alter table public.applications add constraint applications_pkey primary key (user_id, app_code);
alter table public.emails drop constraint emails_pkey;
alter table public.emails add constraint emails_pkey primary key (user_id, gmail_message_id);
alter table public.sync_state drop constraint sync_state_pkey;
alter table public.sync_state add constraint sync_state_pkey primary key (user_id, key);
-- The old backend stores a mail with ON CONFLICT (gmail_message_id). Step 2 drops this.
create unique index emails_legacy_message_uidx on public.emails (gmail_message_id);

alter table public.activity_log add constraint activity_log_app_code_fkey
  foreign key (user_id, app_code) references public.applications (user_id, app_code) on delete cascade;
-- "set null" names its column: deleting an application or a mail clears the link and never the user
alter table public.emails add constraint emails_app_code_fkey
  foreign key (user_id, app_code) references public.applications (user_id, app_code) on delete set null (app_code);
alter table public.review_items add constraint review_items_app_code_fkey
  foreign key (user_id, app_code) references public.applications (user_id, app_code) on delete set null (app_code);
alter table public.review_items add constraint review_items_gmail_message_id_fkey
  foreign key (user_id, gmail_message_id) references public.emails (user_id, gmail_message_id)
  on delete set null (gmail_message_id);

-- 4) indexes: every query is one person's -----------------------------------------------------------------
drop index public.applications_company_idx, public.applications_status_idx, public.activity_log_app_idx,
  public.emails_app_idx, public.emails_thread_idx, public.emails_pending_idx, public.ai_usage_called_idx,
  public.review_items_open_idx, public.review_items_app_idx, public.review_items_email_idx,
  public.review_items_open_per_email_uidx;

create index applications_company_idx on public.applications (user_id, lower(company));
create index applications_status_idx  on public.applications (user_id, status);
create index activity_log_app_idx     on public.activity_log (user_id, app_code, created_at desc);
create index activity_log_recent_idx  on public.activity_log (user_id, created_at desc);
create index emails_app_idx           on public.emails (user_id, app_code);
create index emails_thread_idx        on public.emails (user_id, gmail_thread_id);
create index emails_received_idx      on public.emails (user_id, received_at desc);
create index emails_pending_idx       on public.emails (user_id, received_at) where summary_source = 'pending';
create index ai_usage_called_idx      on public.ai_usage (user_id, called_at desc);
create index review_items_open_idx    on public.review_items (user_id, created_at desc) where status = 'open';
create index review_items_resolved_idx on public.review_items (user_id, resolved_at desc) where status <> 'open';
create index review_items_app_idx     on public.review_items (user_id, app_code);
create index review_items_email_idx   on public.review_items (user_id, gmail_message_id);
create index review_items_ids_idx     on public.review_items (user_id, id);
create unique index review_items_open_per_email_uidx
  on public.review_items (user_id, type, gmail_message_id)
  where status = 'open' and gmail_message_id is not null;

-- 5) a row never changes hands ----------------------------------------------------------------------------
create function public.keep_user_id()
returns trigger
language plpgsql
set search_path to ''
as $function$
begin
  raise exception 'The user of a row cannot be changed.' using errcode = 'check_violation';
end $function$;

do $$
declare t text;
begin
  foreach t in array array['applications', 'emails', 'activity_log', 'review_items', 'sync_state', 'ai_usage'] loop
    execute format('create trigger %I before update on public.%I for each row '
                   'when (old.user_id is distinct from new.user_id) execute function public.keep_user_id()',
                   t || '_keep_user', t);
  end loop;
end $$;

-- 6) application codes, counted per person -----------------------------------------------------------------
-- One upsert takes the person's counter row and holds it until the commit, so two inserts at once get two numbers.
-- A code given explicitly (a restore) moves the counter past it. A code already in use is stepped over: a failed
-- insert rolls the counter back, so without that one taken number would stop every insert after it.
create function public.assign_app_code()
returns trigger
language plpgsql
set search_path to ''
as $function$
declare
  n    integer;
  code text;
begin
  if new.user_id is null then  -- refused here, or the missing code would be the reason given
    raise not_null_violation using message = 'applications.user_id is required';
  end if;
  if new.app_code is not null then
    if new.app_code ~ '^APP-[0-9]{1,9}$' then
      insert into public.app_code_counters as c (user_id, last_number)
      values (new.user_id, substr(new.app_code, 5)::integer)
      on conflict (user_id) do update set last_number = greatest(c.last_number, excluded.last_number);
    end if;
    return new;
  end if;
  loop
    insert into public.app_code_counters as c (user_id, last_number) values (new.user_id, 1)
    on conflict (user_id) do update set last_number = c.last_number + 1
    returning c.last_number into n;
    -- three digits, more when needed: lpad alone would cut APP-1000 to APP-100
    code := 'APP-' || lpad(n::text, greatest(3, length(n::text)), '0');
    exit when not exists (select 1 from public.applications a where a.user_id = new.user_id and a.app_code = code);
  end loop;
  new.app_code := code;
  return new;
end $function$;

create trigger applications_assign_code
  before insert on public.applications
  for each row execute function public.assign_app_code();

alter table public.applications alter column app_code drop default;
drop sequence public.app_code_seq;

-- 7) the history says whose it is ---------------------------------------------------------------------------
-- The old function is put aside, not rewritten, so that going back restores it exactly as it was.
alter function public.log_application_change() rename to log_application_change_before_accounts;

create function public.log_application_change()
returns trigger
language plpgsql
set search_path to ''
as $function$
declare diff jsonb;
begin
  if tg_op = 'INSERT' then
    insert into public.activity_log (user_id, app_code, actor, action, changes)
    values (new.user_id, new.app_code, new.updated_by, 'created', to_jsonb(new) - 'user_id');
    return new;
  elsif tg_op = 'UPDATE' then
    select jsonb_object_agg(n.key, jsonb_build_object('from', o.value, 'to', n.value))
      into diff
    from jsonb_each(to_jsonb(new)) n
    join jsonb_each(to_jsonb(old)) o using (key)
    where n.value is distinct from o.value
      and n.key not in ('updated_at', 'user_id');
    if diff is not null and diff <> '{}'::jsonb then
      insert into public.activity_log (user_id, app_code, actor, action, changes)
      values (new.user_id, new.app_code, new.updated_by, 'updated', diff);
    end if;
    return new;
  end if;
  return null;
end $function$;

create or replace trigger applications_log_change
  after insert or update on public.applications
  for each row execute function public.log_application_change();

-- 8) keeping the owner signed in ---------------------------------------------------------------------------
-- Until step 2 the old backend keeps its sessions in sync_state ('auth_sessions') and the new one in `sessions`.
-- Only what CHANGED in the old value is carried over, so that a session the new backend made is left alone and one it
-- signed out does not come back.
create function public.mirror_auth_sessions(owner_id uuid, was jsonb, is_now jsonb)
returns void
language plpgsql
set search_path to ''
as $function$
declare
  before_ jsonb := case when jsonb_typeof(was -> 'sessions') = 'object' then was -> 'sessions' else '{}'::jsonb end;
  after_  jsonb := case when jsonb_typeof(is_now -> 'sessions') = 'object' then is_now -> 'sessions' else '{}'::jsonb end;
begin
  delete from public.sessions s where s.user_id = owner_id and before_ ? s.id_hash and not after_ ? s.id_hash;
  update public.sessions s set seen_at = (after_ -> s.id_hash ->> 'seen')::timestamptz
  where s.user_id = owner_id and after_ -> s.id_hash ->> 'seen' is not null
    and (after_ -> s.id_hash) is distinct from (before_ -> s.id_hash);
  -- new ones: the owner's own address, and still alive by the backend's limits (30 days, 14 idle)
  insert into public.sessions (id_hash, user_id, created_at, seen_at)
  select r.key, owner_id, (r.value ->> 'created')::timestamptz, (r.value ->> 'seen')::timestamptz
  from jsonb_each(after_) r
  join public.users u on u.id = owner_id and u.email_key = public.email_key(r.value ->> 'email')
  where not before_ ? r.key
    and (r.value ->> 'created')::timestamptz > now() - interval '30 days'
    and (r.value ->> 'seen')::timestamptz > now() - interval '14 days'
  on conflict (id_hash) do nothing;
  update public.users u
  set name = coalesce(newest.value ->> 'name', u.name), picture = coalesce(newest.value ->> 'picture', u.picture)
  from (select r.value from jsonb_each(after_) r
        join public.users o on o.id = owner_id and o.email_key = public.email_key(r.value ->> 'email')
        order by (r.value ->> 'created')::timestamptz desc nulls last limit 1) newest
  where u.id = owner_id;
end $function$;

create function public.mirror_auth_sessions_trigger()
returns trigger
language plpgsql
set search_path to ''
as $function$
begin
  if tg_op = 'DELETE' then
    if old.key = 'auth_sessions' then
      perform public.mirror_auth_sessions(old.user_id, old.value, '{}'::jsonb);
    end if;
  elsif new.key = 'auth_sessions' then
    perform public.mirror_auth_sessions(new.user_id, case when tg_op = 'UPDATE' then old.value end, new.value);
  end if;
  return null;
end $function$;

select public.mirror_auth_sessions(user_id, null, value) from public.sync_state where key = 'auth_sessions';

create trigger sync_state_mirror_sessions
  after insert or update or delete on public.sync_state
  for each row execute function public.mirror_auth_sessions_trigger();

-- 9) access -------------------------------------------------------------------------------------------------
-- As everywhere else: RLS on and no policies, so only the backend (secret key) reads or writes. The new tables and
-- functions are closed to the API roles as well: a function in `public` is otherwise callable over the REST API.
alter table public.users             enable row level security;
alter table public.app_code_counters enable row level security;
alter table public.sessions          enable row level security;
alter table public.sign_ins          enable row level security;

revoke all on table public.users, public.app_code_counters, public.sessions, public.sign_ins
  from public, anon, authenticated;
grant all on table public.users, public.app_code_counters, public.sessions, public.sign_ins to service_role;

revoke all on function public.email_key(text), public.keep_user_id(), public.assign_app_code(),
  public.log_application_change(), public.mirror_auth_sessions(uuid, jsonb, jsonb),
  public.mirror_auth_sessions_trigger() from public, anon, authenticated;
grant execute on function public.email_key(text), public.keep_user_id(), public.assign_app_code(),
  public.log_application_change(), public.mirror_auth_sessions(uuid, jsonb, jsonb),
  public.mirror_auth_sessions_trigger() to service_role;

notify pgrst, 'reload schema';
