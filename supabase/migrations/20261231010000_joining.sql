-- Joining and leaving: the welcome steps, mail that could not be read as a question, and deleting a person.
-- Runs after accounts step 2, through backend/scripts/migrate_accounts.py (step3), as ONE transaction. The backend that
-- was live before it keeps working, unchanged. Way back: supabase/rollbacks/joining_back.sql.

set local lock_timeout = '5s';

do $$
begin
  if to_regclass('public.users') is null or exists (
      select 1 from pg_constraint
      where conname = 'users_only_owner_until_step_2' and conrelid = 'public.users'::regclass) then
    raise exception 'This runs after accounts step 2.';
  end if;
  if exists (select 1 from pg_attribute
             where attrelid = 'public.users'::regclass and attname = 'welcomed_at' and not attisdropped) then
    raise exception 'Step 3 has already been applied.';
  end if;
end $$;

lock table public.users, public.review_items in access exclusive mode;

-- 1) the welcome steps -------------------------------------------------------------------------------------
-- Empty: this person has not been through them. Whoever is set up already never sees them.
alter table public.users add column welcomed_at timestamptz;

update public.users u set welcomed_at = now()
where u.role = 'owner'
   or exists (select 1 from public.applications a where a.user_id = u.id)
   or exists (select 1 from public.sync_state s where s.user_id = u.id and s.key = 'gmail_connection');

-- 2) "We could not read this for sure" ----------------------------------------------------------------------
alter table public.review_items drop constraint review_items_type_check;
alter table public.review_items add constraint review_items_type_check
  check (type in ('unmatched_email', 'blocked_status_change', 'conflict', 'new_application', 'unsure_email'));

-- 3) deleting a person ---------------------------------------------------------------------------------------
-- Everything of one person or nothing: one call is one transaction. The row in users is locked first. A row written for
-- this person at the same moment needs that row to exist, so it waits, and is refused once they are gone.
create function public.delete_person(p_user uuid)
returns boolean
language plpgsql
set search_path to ''
set lock_timeout to '5s'
as $function$
declare held_role text;
begin
  select u.role into held_role from public.users u where u.id = p_user for update;
  if not found then
    return false;
  end if;
  if held_role = 'owner' then
    raise exception 'The owner cannot be deleted.' using errcode = 'check_violation';
  end if;
  delete from public.review_items where user_id = p_user;
  delete from public.emails where user_id = p_user;
  delete from public.activity_log where user_id = p_user;
  delete from public.applications where user_id = p_user;
  delete from public.sync_state where user_id = p_user;
  delete from public.ai_usage where user_id = p_user;
  delete from public.sign_ins i using public.sessions s where s.user_id = p_user and i.session_hash = s.id_hash;
  delete from public.sessions where user_id = p_user;
  delete from public.app_code_counters where user_id = p_user;
  delete from public.users where id = p_user;
  return true;
end $function$;

-- a function in `public` can otherwise be called by anybody over the REST API
revoke all on function public.delete_person(uuid) from public, anon, authenticated;
grant execute on function public.delete_person(uuid) to service_role;

notify pgrst, 'reload schema';
