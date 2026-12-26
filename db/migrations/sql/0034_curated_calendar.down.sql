-- 0034 down: back to the reference-data pair as 0018 left it (0013 minus the
-- retired signer) and 0024's seven kinds.
--
-- Rows of kind CLAIMS cannot satisfy the old CHECK, and removed rows would
-- become visible again under the old `using (true)` policy, so both are deleted
-- (as fortitude_system would; the migrator runs this). Going down loses them.

revoke insert, update on calendar_events from fortitude_admin;

drop policy if exists calendar_events_read on calendar_events;
drop policy if exists calendar_events_admin on calendar_events;
drop policy if exists calendar_events_system on calendar_events;

create policy calendar_events_read on calendar_events for select
  to fortitude_app, fortitude_agent, fortitude_admin
  using (true);

create policy calendar_events_system on calendar_events for all to fortitude_system
  using (true) with check (true);

-- FORCE ROW LEVEL SECURITY applies to the migrator too, and it has no policy;
-- the system role's restored `using (true)` is what makes these rows reachable.
set local role fortitude_system;
delete from calendar_events where kind = 'CLAIMS' or removed_at is not null;
reset role;

drop index if exists calendar_events_live_ts_idx;

alter table calendar_events
  drop column removed_at,
  drop column created_by,
  drop column source_note;

alter table calendar_events drop constraint if exists calendar_events_kind_known;
alter table calendar_events
  add constraint calendar_events_kind_known check (
    kind in ('FOMC', 'CPI', 'JOBS', 'EIA', 'OPEC', 'RBI', 'earnings')
  );
