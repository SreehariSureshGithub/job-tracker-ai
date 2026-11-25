-- Step 5 addition: sent mail is stored in `emails` too (follow-ups, applications you sent), so the timeline can show it.
-- direction: 'in' = received, 'out' = sent by you. NULL = rows stored before this column existed (all of them are
-- received mail); the app treats NULL as 'in'. Nothing is backfilled and no existing row is modified.
--
-- Nullable column with a CHECK and no default: metadata-only change, no table rewrite, no application is touched,
-- no UPDATE trigger fires (so no activity_log rows are written).
alter table public.emails add column direction text null check (direction in ('in', 'out'));

-- Rollback (for reference only; NOT part of the migration):
--   alter table public.emails drop column direction;
