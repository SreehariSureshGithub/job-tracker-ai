-- BASELINE (reconstruction): already applied on the live Supabase project (version 20261125102945).
-- DO NOT APPLY to the live project. Rebuilt read-only from the live catalog, not copied from the original.
--
-- public.rls_auto_enable() is a Supabase-provided SECURITY DEFINER event-trigger function (event trigger
-- "ensure_rls" enables RLS on every new table in `public`). Functions in `public` are exposed over the REST API
-- as RPC, so EXECUTE was revoked from the API roles. Live ACL after this migration:
--   {postgres=X/postgres, service_role=X/postgres}
-- The event trigger itself keeps working: event triggers run as the DDL caller and do not need an EXECUTE grant.
revoke execute on function public.rls_auto_enable() from public, anon, authenticated;
