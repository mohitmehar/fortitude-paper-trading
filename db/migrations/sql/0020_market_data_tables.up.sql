-- The last three tables spec 01's "Data tables" names and the schema did not
-- have: `instrument_spec_log`, `binance_symbol_map` and `series_checks`.
--
-- All three are reference data, so they take 0013's `_read` / `_system` policy
-- pair and carry no `user_id`.

-- ---------------------------------------------------------------------------
-- instrument_spec_log (O1)
-- ---------------------------------------------------------------------------
--
-- Spec 01's market-data feature emits `spec.changed (instrument, field, old,
-- new)`. This is where that event's substance lives.
--
-- **Why a log and not just the current value.** A contract value or a fee rate
-- that changed under us invalidates every rupee figure computed before it: a
-- card sized at yesterday's taker fee says the wrong "most you can lose", and
-- a backtest run across the change is priced on two different instruments. The
-- current spec is on `instruments`; this says when it became the current one,
-- so an answer given last Tuesday can be explained rather than merely
-- apologised for.
--
-- Append-only by convention rather than by trigger: the audit tables earn the
-- trigger because rule 6 names them, and a spec log that could be corrected is
-- a smaller problem than an audit trail that could be. The grants below give
-- the system role no DELETE for the same reason the user tables have none.

create table instrument_spec_log (
  id            bigint generated always as identity primary key,
  instrument_id uuid not null references instruments (id) on delete cascade,
  at            timestamptz not null default now(),

  -- The column on `instruments` that moved. Text rather than an enum: the set
  -- grows whenever a product field starts mattering, and a CHECK here would
  -- turn "we noticed a new field change" into a failed sync.
  field         text not null,
  old_value     text,
  new_value     text,

  -- Which sync saw it. The product list is read hourly, so this is how a
  -- change is traced to the run that found it.
  observed_by   text not null default 'product_sync',

  constraint instrument_spec_log_something_changed
    check (old_value is distinct from new_value)
);

create index instrument_spec_log_instrument_idx
  on instrument_spec_log (instrument_id, at desc);
create index instrument_spec_log_field_idx on instrument_spec_log (field, at desc);

comment on table instrument_spec_log is
  'O1. Every change to an instrument''s specs, with the sync that saw it. A fee '
  'or contract value that moved invalidates every rupee figure computed before '
  'it, so the question "what was this worth on Tuesday" has to be answerable.';

-- ---------------------------------------------------------------------------
-- binance_symbol_map (O1)
-- ---------------------------------------------------------------------------
--
-- Which Binance symbol stands in for each instrument, or none. The code's
-- `BINANCE_SYMBOL_MAP` is the default; this table is what the owner edits.
--
-- Every row is an (Assumption): Binance's symbol list could not be read from
-- the build environment, so the mapping is deliberately data rather than code.
-- See docs/adr/0006-underlying-daily-history.md for the seven instruments that
-- have no Binance symbol and no settled source for their daily history either.

create table binance_symbol_map (
  instrument_id      uuid primary key references instruments (id) on delete cascade,

  source             text not null check (source in ('binance', 'underlying')),
  -- Set only when source = 'binance'. The CHECK below is the point: a symbol
  -- recorded against an `underlying` row would be read by nothing and believed
  -- by someone.
  binance_symbol     text,
  underlying_symbol  text not null,

  -- False for every `underlying` row, because that fallback is daily. It is
  -- what Module 7 reads to say "daily-only backtest" rather than silently
  -- running a minute strategy on daily bars.
  minute_candles     boolean not null default false,

  -- R16/rule 10. `internal` may feed a calculation and may never reach a
  -- screen. The conservative default, because a wrong `displayable` is a
  -- licence breach and a wrong `internal` is only a missing chart.
  licence_tag        text not null default 'internal'
                       check (licence_tag in ('displayable', 'internal')),

  updated_at         timestamptz not null default now(),

  constraint binance_symbol_map_symbol_matches_source
    check ((source = 'binance') = (binance_symbol is not null)),
  constraint binance_symbol_map_minute_candles_need_binance
    check (not minute_candles or source = 'binance')
);

comment on table binance_symbol_map is
  'O1. Deep history and the backup chart feed. Data rather than code because '
  'the mapping is unconfirmed (no network at build): a wrong row is a row to '
  'correct. Nothing here ever prices a paper fill - import-linter bars '
  'fortitude_engine.paper from the Binance module.';

-- ---------------------------------------------------------------------------
-- series_checks (O1)
-- ---------------------------------------------------------------------------
--
-- The agreement check's results. A backup series is used only once it has
-- passed: 15-minute return correlation at least 0.95 and median gap at most
-- 50 bps (both Assumption, both config).
--
-- `passed` is stored rather than recomputed because the window moves: a series
-- approved on a fortnight of quiet data should not silently un-approve itself
-- because today's comparison is noisy, and a series that failed should not
-- quietly pass on the next re-run without anyone seeing it happen. One row per
-- check, and the latest row decides.

create table series_checks (
  id              bigint generated always as identity primary key,
  instrument_id   uuid not null references instruments (id) on delete cascade,
  -- The backup series being judged. `series` holds both the venue's own and
  -- the backup; this names the one on trial.
  series_id       uuid not null references series (id) on delete cascade,

  at              timestamptz not null default now(),
  window_days     integer not null check (window_days > 0),

  -- Both measures, whether it passed or not: the admin screen shows them, and
  -- "0.94 correlation" is a different problem from "0.99 correlation, 300 bps
  -- gap". The first is noise; the second is a different instrument.
  -- Nullable because a flat series has no defined correlation, and an overlap
  -- too short to judge has neither.
  correlation     numeric(38, 18),
  median_gap_bps  numeric(38, 18),
  compared_points integer not null default 0 check (compared_points >= 0),

  passed          boolean not null,
  reason          text,

  constraint series_checks_a_failure_says_why
    check (passed or reason is not null)
);

create index series_checks_latest_idx on series_checks (instrument_id, at desc);
create unique index series_checks_one_per_series_per_run
  on series_checks (series_id, at);

comment on table series_checks is
  'O1. Tagged internal: only the result is shown, never the comparison. A '
  'backup series is `approved` for a backtest once the latest row passed, and '
  'unapproved is the default.';

-- ---------------------------------------------------------------------------
-- R7: forced RLS and a policy on all three, in the same revision
-- ---------------------------------------------------------------------------

do $$
declare
  t text;
begin
  foreach t in array array[
    'instrument_spec_log', 'binance_symbol_map', 'series_checks'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);

    execute format(
      $p$create policy %I on %I for select
           to fortitude_app, fortitude_agent, fortitude_admin
           using (true)$p$,
      t || '_read', t);

    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$,
      t || '_system', t);

    execute format('grant select on %I to fortitude_app, fortitude_admin', t);
    execute format('grant select on %I to fortitude_agent', t);
    -- No DELETE on the spec log or the check history: both are a record of
    -- what we observed, and a record that can be tidied is not one. The symbol
    -- map is a mapping the owner maintains, so it gets the usual reference-data
    -- DELETE.
    execute format('grant select, insert, update on %I to fortitude_system', t);
  end loop;

  execute 'grant delete on binance_symbol_map to fortitude_system';
end
$$;
