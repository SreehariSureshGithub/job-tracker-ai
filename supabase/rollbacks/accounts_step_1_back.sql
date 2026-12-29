-- Way back from accounts step 1: the schema as it was before, with every row of the owner in it. Run it through
-- backend/scripts/migrate_accounts.py (back1), as ONE transaction. After step 2, run back2 first.
-- It refuses once anybody but the owner is on the list: without users their rows would become the owner's.

set local lock_timeout = '5s';

do $$
begin
  if to_regclass('public.users') is null then
    raise exception 'Step 1 is not applied.';
  end if;
  lock table public.applications, public.activity_log, public.emails, public.review_items, public.sync_state,
    public.ai_usage, public.users, public.app_code_counters, public.sessions, public.sign_ins
    in access exclusive mode;
  if not exists (select 1 from pg_constraint
                 where conname = 'users_only_owner_until_step_2' and conrelid = 'public.users'::regclass) then
    raise exception 'Step 2 is still applied: go back from step 2 first (back2).';
  end if;
  if exists (select 1 from public.users where role <> 'owner') then
    raise exception 'Somebody other than the owner is on the list: without users their rows would become the owner''s.';
  end if;
end $$;

drop trigger sync_state_mirror_sessions on public.sync_state;
drop function public.mirror_auth_sessions_trigger();
drop function public.mirror_auth_sessions(uuid, jsonb, jsonb);

-- The old backend reads its sessions from sync_state. Rebuild that value from `sessions`, so that the owner stays signed
-- in: what is still signed in stays (with its own words), what was signed out meanwhile goes, what was made since comes
-- in. Nothing is written when nothing differs.
do $$
declare
  owner_row public.users%rowtype;
  address   text;
  was       jsonb;
  old_      jsonb;
  kept      jsonb;
  added     jsonb;
  iso       constant text := 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"';  -- as Python's isoformat writes it
begin
  select * into owner_row from public.users where role = 'owner';
  if not found then
    return;
  end if;
  -- the old backend compares the address in the session with ALLOWED_EMAIL, which the script passes in
  address := coalesce(nullif(btrim(current_setting('appltrack.owner_email', true)), ''), owner_row.email);
  select value into was from public.sync_state where user_id = owner_row.id and key = 'auth_sessions';
  old_ := case when jsonb_typeof(was -> 'sessions') = 'object' then was -> 'sessions' else '{}'::jsonb end;
  select coalesce(jsonb_object_agg(r.key,
           case when s.seen_at > (r.value ->> 'seen')::timestamptz
                then jsonb_set(r.value, '{seen}', to_jsonb(to_char(s.seen_at at time zone 'UTC', iso)))
                else r.value end), '{}'::jsonb)
    into kept
  from jsonb_each(old_) r
  left join public.sessions s on s.id_hash = r.key and s.user_id = owner_row.id
  where s.id_hash is not null  -- still signed in
     or not coalesce(public.email_key(r.value ->> 'email') = owner_row.email_key  -- or never carried over
                     and (r.value ->> 'created')::timestamptz > now() - interval '30 days'
                     and (r.value ->> 'seen')::timestamptz > now() - interval '14 days', false);
  select coalesce(jsonb_object_agg(s.id_hash, jsonb_build_object(
           'email', address, 'name', owner_row.name, 'picture', owner_row.picture,
           'created', to_char(s.created_at at time zone 'UTC', iso),
           'seen', to_char(s.seen_at at time zone 'UTC', iso))), '{}'::jsonb)
    into added
  from public.sessions s where s.user_id = owner_row.id and not old_ ? s.id_hash;
  if (kept || added) is distinct from old_ then
    insert into public.sync_state (user_id, key, value, updated_at)
    values (owner_row.id, 'auth_sessions', jsonb_build_object('v', 1, 'sessions', kept || added), now())
    on conflict (user_id, key) do update set value = excluded.value, updated_at = excluded.updated_at;
  end if;
end $$;

do $$
declare t text;
begin
  foreach t in array array['applications', 'emails', 'activity_log', 'review_items', 'sync_state', 'ai_usage'] loop
    execute format('drop trigger %I on public.%I', t || '_keep_user', t);
  end loop;
end $$;
drop function public.keep_user_id();

-- the history trigger: the function that was put aside comes back under its own name
create or replace trigger applications_log_change
  after insert or update on public.applications
  for each row execute function public.log_application_change_before_accounts();
drop function public.log_application_change();
alter function public.log_application_change_before_accounts() rename to log_application_change;

-- the codes: a sequence again, standing where the owner's counter stands
drop trigger applications_assign_code on public.applications;
drop function public.assign_app_code();
create sequence public.app_code_seq;
select setval('public.app_code_seq', greatest(n, 1), n > 0)
from (select coalesce(max(last_number), 0) as n from public.app_code_counters) c;
alter table public.applications alter column app_code
  set default ('APP-' || lpad(nextval('public.app_code_seq')::text, 3, '0'));

alter table public.activity_log drop constraint activity_log_app_code_fkey;
alter table public.emails       drop constraint emails_app_code_fkey;
alter table public.review_items drop constraint review_items_app_code_fkey;
alter table public.review_items drop constraint review_items_gmail_message_id_fkey;
alter table public.applications drop constraint applications_pkey;
alter table public.emails       drop constraint emails_pkey;
alter table public.sync_state   drop constraint sync_state_pkey;

drop index public.emails_legacy_message_uidx, public.applications_company_idx, public.applications_status_idx,
  public.activity_log_app_idx, public.activity_log_recent_idx, public.emails_app_idx, public.emails_thread_idx,
  public.emails_received_idx, public.emails_pending_idx, public.ai_usage_called_idx, public.review_items_open_idx,
  public.review_items_resolved_idx, public.review_items_app_idx, public.review_items_email_idx,
  public.review_items_ids_idx, public.review_items_open_per_email_uidx;

alter table public.applications drop column user_id;
alter table public.activity_log drop column user_id;
alter table public.emails       drop column user_id;
alter table public.review_items drop column user_id;
alter table public.sync_state   drop column user_id;
alter table public.ai_usage     drop column user_id;

alter table public.applications add constraint applications_pkey primary key (app_code);
alter table public.emails       add constraint emails_pkey primary key (gmail_message_id);
alter table public.sync_state   add constraint sync_state_pkey primary key (key);
alter table public.activity_log add constraint activity_log_app_code_fkey
  foreign key (app_code) references public.applications (app_code) on delete cascade;
alter table public.emails add constraint emails_app_code_fkey
  foreign key (app_code) references public.applications (app_code) on delete set null;
alter table public.review_items add constraint review_items_app_code_fkey
  foreign key (app_code) references public.applications (app_code) on delete set null;
alter table public.review_items add constraint review_items_gmail_message_id_fkey
  foreign key (gmail_message_id) references public.emails (gmail_message_id) on delete set null;

create index applications_company_idx on public.applications (lower(company));
create index applications_status_idx  on public.applications (status);
create index activity_log_app_idx     on public.activity_log (app_code, created_at desc);
create index emails_app_idx           on public.emails (app_code);
create index emails_thread_idx        on public.emails (gmail_thread_id);
create index emails_pending_idx       on public.emails (summary_source) where summary_source = 'pending';
create index ai_usage_called_idx      on public.ai_usage (called_at desc);
create index review_items_open_idx    on public.review_items (created_at desc) where status = 'open';
create index review_items_app_idx     on public.review_items (app_code);
create index review_items_email_idx   on public.review_items (gmail_message_id);
create unique index review_items_open_per_email_uidx
  on public.review_items (type, gmail_message_id)
  where status = 'open' and gmail_message_id is not null;

drop table public.sessions, public.sign_ins, public.app_code_counters;
drop table public.users;
drop function public.email_key(text);

notify pgrst, 'reload schema';
