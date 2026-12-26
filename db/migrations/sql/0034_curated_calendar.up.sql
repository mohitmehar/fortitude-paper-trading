-- The hand-curated calendar (PRD T6): "calendar curated by hand each week".
--
-- **Why this extends `calendar_events` instead of creating `scheduled_events`.**
-- The calendar already exists (0007, kinds and importance in 0024) and four
-- readers depend on it: the agent's event wake-ups and past-move facts
-- (`fortitude_agent.store`), Module 5's "what happened around the move"
-- (`fortitude_worker.pg.market`), the habit profile's event link
-- (`store_pg_trader`) and `event_cards` (0028, a foreign key). A second table
-- would mean the event a trader sees on Home is not the event the agent wakes
-- for or the nudge checks against. One calendar, so this revision adds what the
-- curator needs to it:
--
--   * `source_note`  where the date and time were checked (the primary source:
--                    BLS, the Federal Reserve, EIA, DOL, a company's IR page).
--                    Required for every row the curator writes; old rows may
--                    have none, so the column is nullable and the api requires it.
--   * `created_by`   the admin who entered the row. Null for rows written
--                    before this revision or by a system job.
--   * `removed_at`   removal. Not a DELETE: `event_cards` cascades on delete,
--                    so a hard delete would take the agent's cards for that
--                    event with it. A removed row is invisible to every reader
--                    by policy, not by a WHERE clause each reader must remember.
--   * kind `CLAIMS`  weekly jobless claims. Not `JOBS`: that is the monthly
--                    payrolls report, and an agent that wakes for JOBS must not
--                    start waking every Thursday.
--
-- Writes: `fortitude_admin` only (the curator's /v1/admin/calendar routes and the
-- seed CLI), plus `fortitude_system` as before. Every write writes its
-- `audit_events` row on the same transaction (the api does it; rule 6).

alter table calendar_events drop constraint if exists calendar_events_kind_known;
alter table calendar_events
  add constraint calendar_events_kind_known check (
    kind in ('FOMC', 'CPI', 'JOBS', 'CLAIMS', 'EIA', 'OPEC', 'RBI', 'earnings')
  );

alter table calendar_events
  add column source_note text,
  add column created_by  uuid references users (id) on delete set null,
  add column removed_at  timestamptz;

comment on column calendar_events.source_note is
  'Where the date and time were verified (BLS, Federal Reserve, EIA, DOL, '
  'company IR). The curator api refuses a row without one.';
comment on column calendar_events.created_by is
  'The admin who entered the row. Null for rows from before 0034 or a system job.';
comment on column calendar_events.removed_at is
  'Removed by the curator. Hidden from every non-admin reader by policy. Not a '
  'DELETE, because event_cards cascades on delete.';

create index calendar_events_live_ts_idx on calendar_events (ts) where removed_at is null;

-- ---------------------------------------------------------------------------
-- Policies (rule 7). RLS is already enabled and forced on this table (0013);
-- these replace 0013's reference-data pair.
-- ---------------------------------------------------------------------------

drop policy if exists calendar_events_read on calendar_events;
drop policy if exists calendar_events_system on calendar_events;

-- Traders and the agent read what is live, and nothing else. (No signer: 0018
-- retired it from every policy.)
create policy calendar_events_read on calendar_events for select
  to fortitude_app, fortitude_agent
  using (removed_at is null);

-- The curator reads everything, removed rows included, and writes.
create policy calendar_events_admin on calendar_events for all
  to fortitude_admin
  using (true) with check (true);

-- System jobs keep their write, but a removed row is gone for them too: Module
-- 5's research view reads as fortitude_system and must not cite a removed event.
create policy calendar_events_system on calendar_events for all
  to fortitude_system
  using (removed_at is null) with check (true);

-- INSERT and UPDATE, never DELETE: removal is `removed_at`.
grant insert, update on calendar_events to fortitude_admin;
