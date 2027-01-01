-- Way back from step 3 (20261231010000_joining.sql): the state after accounts step 2 again. Run it through
-- backend/scripts/migrate_accounts.py (back3), as ONE transaction, with the backend from before step 3 already running.
-- People's own Gemini keys are deleted, since that backend cannot remove them, and so are the sending address of the
-- invitation e-mails with its permission and the notes about those e-mails. Mail that could not be read becomes an
-- ordinary question about an e-mail without an application.

set local lock_timeout = '5s';

do $$
begin
  if to_regclass('public.users') is null or not exists (
      select 1 from pg_attribute
      where attrelid = 'public.users'::regclass and attname = 'welcomed_at' and not attisdropped) then
    raise exception 'Step 3 is not applied.';
  end if;
end $$;

lock table public.users, public.review_items, public.sync_state in access exclusive mode;

drop function public.delete_person(uuid);
delete from public.sync_state where key in ('gemini_key', 'key_offer', 'first_import', 'welcome', 'invite_sender', 'invite_mail');

-- only one open question of a kind per e-mail
update public.review_items u set status = 'dismissed', resolved_at = now()
where u.type = 'unsure_email' and u.status = 'open' and exists (
  select 1 from public.review_items o
  where o.user_id = u.user_id and o.gmail_message_id = u.gmail_message_id
    and o.type = 'unmatched_email' and o.status = 'open');
update public.review_items set type = 'unmatched_email' where type = 'unsure_email';

alter table public.review_items drop constraint review_items_type_check;
alter table public.review_items add constraint review_items_type_check
  check (type in ('unmatched_email', 'blocked_status_change', 'conflict', 'new_application'));

alter table public.users drop column welcomed_at;

notify pgrst, 'reload schema';
