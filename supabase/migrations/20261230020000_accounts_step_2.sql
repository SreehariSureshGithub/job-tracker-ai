-- Separate accounts, step 2 of 2: from here on every write has to say whose row it is, and other people can be added.
-- Apply it only when the new backend is the one running: the old one cannot write after this. Run it through
-- backend/scripts/migrate_accounts.py, as ONE transaction. Way back: supabase/rollbacks/accounts_step_2_back.sql.
-- Note for anything else that writes to these tables (the Supabase connector): after this, name user_id on every
-- insert, and name it in the WHERE of every update and delete: two people can both have an APP-001.

set local lock_timeout = '5s';
lock table public.applications, public.activity_log, public.emails, public.review_items, public.sync_state,
  public.ai_usage, public.users in access exclusive mode;

do $$
begin
  if not exists (select 1 from pg_constraint
                 where conname = 'users_only_owner_until_step_2' and conrelid = 'public.users'::regclass) then
    raise exception 'Step 2 has already been applied, or step 1 has not.';
  end if;
end $$;

alter table public.applications alter column user_id drop default;
alter table public.activity_log alter column user_id drop default;
alter table public.emails       alter column user_id drop default;
alter table public.review_items alter column user_id drop default;
alter table public.sync_state   alter column user_id drop default;
alter table public.ai_usage     alter column user_id drop default;

drop index public.emails_legacy_message_uidx;
alter table public.users drop constraint users_only_owner_until_step_2;

-- The mirror goes first: removing the old rows below must not sign the owner out of the new sessions.
drop trigger sync_state_mirror_sessions on public.sync_state;
drop function public.mirror_auth_sessions_trigger();
drop function public.mirror_auth_sessions(uuid, jsonb, jsonb);
delete from public.sync_state where key in ('auth_sessions', 'oauth_pending');

notify pgrst, 'reload schema';
