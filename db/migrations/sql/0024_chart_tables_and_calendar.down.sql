-- Undo 0024.
--
-- `calendar_events` survives, so its three columns and its CHECK are put back
-- by hand; the kind CHECK returns under its original auto-generated name.
-- Narrowing it fails on a database that has a JOBS, OPEC or RBI row, which is
-- the honest outcome - the alternative is deleting calendar rows to make a
-- rollback tidy.

drop table if exists explainer_seen;
drop table if exists nudge_events;
drop table if exists trade_pattern_tags;
drop table if exists chart_drawings;

alter table calendar_events
  drop column if exists result,
  drop column if exists updated_at,
  drop column if exists importance;

alter table calendar_events drop constraint if exists calendar_events_kind_known;
-- NOT VALID on purpose. A downgrade restores the old *rules* without
-- falsifying the old *data*: code from before this revision can no longer
-- write the widened values, while rows that already carry them stay as they
-- are and stay true. Narrowing without this fails outright the moment the
-- table holds one such row, which is exactly when a downgrade is most needed.
-- The same mistake in 0012 is what broke test_up_down_up once the api started
-- committing non-uuid actor ids.
alter table calendar_events
  add constraint calendar_events_kind_check
  check (kind in ('FOMC', 'CPI', 'EIA', 'earnings')) not valid;
