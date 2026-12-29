-- Way back from accounts step 2: the state after step 1 again, so that the old backend can write. Run it through
-- backend/scripts/migrate_accounts.py (back2), as ONE transaction.
-- It refuses once anybody but the owner is on the list: the old backend knows no people and would show their rows to
-- the owner.

set local lock_timeout = '5s';

do $$
begin
  if to_regclass('public.users') is null then
    raise exception 'Step 1 has not been applied, so there is no step 2 to go back from.';
  end if;
  lock table public.applications, public.activity_log, public.emails, public.review_items, public.sync_state,
    public.ai_usage, public.users, public.sessions in access exclusive mode;
  if exists (select 1 from pg_constraint
             where conname = 'users_only_owner_until_step_2' and conrelid = 'public.users'::regclass) then
    raise exception 'Step 2 is not applied.';
  end if;
  if exists (select 1 from public.users where role <> 'owner') then
    raise exception 'Somebody other than the owner is on the list. The old backend would show their rows to the owner: '
      'their rows and their entry in users have to be removed first, on purpose, or stay on this schema.';
  end if;
end $$;

do $$
declare
  owner_id uuid := (select id from public.users where role = 'owner');
  t        text;
begin
  if owner_id is null then
    return;
  end if;
  foreach t in array array['applications', 'emails', 'activity_log', 'review_items', 'sync_state', 'ai_usage'] loop
    execute format('alter table public.%I alter column user_id set default %L', t, owner_id);
  end loop;
end $$;

create unique index emails_legacy_message_uidx on public.emails (gmail_message_id);
alter table public.users add constraint users_only_owner_until_step_2 check (role = 'owner');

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

-- as in step 1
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

create trigger sync_state_mirror_sessions
  after insert or update or delete on public.sync_state
  for each row execute function public.mirror_auth_sessions_trigger();

revoke all on function public.mirror_auth_sessions(uuid, jsonb, jsonb), public.mirror_auth_sessions_trigger()
  from public, anon, authenticated;
grant execute on function public.mirror_auth_sessions(uuid, jsonb, jsonb), public.mirror_auth_sessions_trigger()
  to service_role;

notify pgrst, 'reload schema';
