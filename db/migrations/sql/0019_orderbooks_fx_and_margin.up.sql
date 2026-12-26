-- The three things D7 asks Module 1 to leave behind for Module 2:
-- recorded order books, a rupee rate, and the margin and liquidation fields on
-- `instruments`.
--
-- All three are reference data: the same for everyone, written only by the
-- engine and the worker, read by everyone. So they get the `_read` / `_system`
-- policy pair from 0013 rather than the user-scoped one, and no `user_id`.

-- ---------------------------------------------------------------------------
-- orderbook_snapshots (D7, and Module 2's replay harness)
-- ---------------------------------------------------------------------------
--
-- D7: every 30 s, 20 levels, kept 30 days. The interval, the depth and the
-- retention are all in config (ORDERBOOK_SNAPSHOT_*), not here and not in the
-- code, because the retention is marked (Assumption) in D7 and OPEN-QUESTIONS
-- Q10 - at 8 instruments this is roughly 700k snapshots a month, and Module 2
-- is the only consumer that can say whether 30 days is enough.
--
-- `levels` is stored per row rather than assumed, because a thin book at 03:00
-- may simply not have 20 levels on both sides, and a replay that quietly
-- treated a 6-level book as a 20-level one would model fills that could not
-- have happened.

create table orderbook_snapshots (
  instrument_id uuid not null references instruments (id) on delete cascade,
  ts            timestamptz not null,

  -- `[["118432.5", "14"], ...]`, best first. Prices and sizes are strings
  -- because they are Decimal: a JSON number is a float, and a float in the
  -- book is a float in the fill price (the money rule).
  bids          jsonb not null,
  asks          jsonb not null,

  -- How many levels each side actually carried, so a replay knows when it has
  -- run out of book rather than inferring an empty one.
  bid_levels    integer not null check (bid_levels >= 0),
  ask_levels    integer not null check (ask_levels >= 0),

  -- The venue's own book sequence number where it publishes one. Two snapshots
  -- can share a timestamp to the second; this is what orders them, and what
  -- shows a gap if the socket dropped a message.
  venue_sequence bigint,

  primary key (instrument_id, ts),

  constraint orderbook_snapshots_sides_are_arrays
    check (jsonb_typeof(bids) = 'array' and jsonb_typeof(asks) = 'array'),

  -- The arrays and the counts have to agree, or `bid_levels` is decoration.
  --
  -- Each side is guarded by its own `jsonb_typeof` rather than leaning on the
  -- constraint above. Postgres does not promise an order between two CHECKs on
  -- one row, so an object in `bids` reached `jsonb_array_length` first and
  -- raised "cannot get array length of a non-array" - a real error, but one
  -- that names no constraint and tells the adapter author nothing. Guarded,
  -- this constraint passes on a non-array and lets `sides_are_arrays` be the
  -- one that fails.
  constraint orderbook_snapshots_levels_match_the_arrays
    check (
      (jsonb_typeof(bids) <> 'array' or jsonb_array_length(bids) = bid_levels)
      and (jsonb_typeof(asks) <> 'array' or jsonb_array_length(asks) = ask_levels)
    )
);

-- Spec 01 acceptance test 6: "recorded book snapshots read back in order for
-- any hour". That is a range scan on (instrument_id, ts), which the primary key
-- already serves.
--
-- This second index is for the other access pattern: the retention sweep, which
-- asks "every snapshot older than N days" across all instruments and would
-- otherwise scan the table every night.
create index orderbook_snapshots_ts_idx on orderbook_snapshots (ts);

comment on table orderbook_snapshots is
  'D7. The 20-level book every 30 s, kept for ORDERBOOK_SNAPSHOT_RETENTION_DAYS '
  '(config, Assumption: 30). Module 2 replays these to decide what a paper '
  'order would really have filled at, which is why the book shape is recorded '
  'rather than just the best bid and ask.';

-- ---------------------------------------------------------------------------
-- fx_rates (D7)
-- ---------------------------------------------------------------------------
--
-- Rule 1: every figure the trader acts on is in rupees. Everything the venue
-- quotes is in dollars. So this table is on the critical path of every size
-- calculation, and spec 01 says a rate older than 48 h blocks sizing
-- (Assumption, FX_RATE_MAX_AGE_HOURS) rather than being used anyway.
--
-- `source` is recorded per row because D7 leaves the choice open: the venue's
-- public rate if its API exposes one, else a daily reference rate. Which one a
-- given rupee figure came from is a question the trader is entitled to an
-- answer to, and it cannot be reconstructed later from config.

create table fx_rates (
  -- One pair in the beta. A CHECK rather than a free text column, so a typo is
  -- a failed insert and not a silently unused rate.
  pair       text not null check (pair in ('USDINR')),
  ts         timestamptz not null,

  -- Rupees per dollar. numeric(38,18), never float: this multiplies into every
  -- "most you can lose" figure.
  rate       numeric(38, 18) not null check (rate > 0),

  source     text not null check (source in ('venue_public', 'reference_daily')),
  -- Where it actually came from, for the audit trail. Not shown to the trader.
  source_ref text,
  fetched_at timestamptz not null default now(),

  primary key (pair, ts)
);

-- "The latest rate for this pair", which is what sizing asks on every card.
create index fx_rates_latest_idx on fx_rates (pair, ts desc);

comment on table fx_rates is
  'D7. Rupees per dollar, refreshed daily. A rate older than '
  'FX_RATE_MAX_AGE_HOURS (config, Assumption: 48) blocks sizing rather than '
  'being used anyway - an out-of-date rate makes every rupee figure on the '
  'card wrong in the same direction.';

-- ---------------------------------------------------------------------------
-- The margin and liquidation fields Module 2 needs (D7)
-- ---------------------------------------------------------------------------
--
-- D7: "Module 1's `instruments` table holds the margin and liquidation fields
-- Module 2 needs, from the venue's product data." CLAUDE.md's non-negotiables
-- say every position carries leverage, margin and a liquidation price, and that
-- a backtest that cannot liquidate is fiction.
--
-- **(Assumption) These five columns are named for what they mean, not for what
-- the venue calls them.** There are no credentials in this environment and the
-- IP is not whitelisted, so the product payload has not been read. The adapter
-- maps the venue's field names onto these; when the real payload is seen, the
-- mapping changes in one place and these names do not. A column that turns out
-- to have no source stays null, and the constraint below stops a null reaching
-- a tradeable instrument.
--
-- All nullable, because the product sync fills them and an instrument starts
-- `listed = false`.

alter table instruments
  add column initial_margin_fraction numeric(38, 18)
    check (initial_margin_fraction > 0 and initial_margin_fraction <= 1),
  add column maintenance_margin_fraction numeric(38, 18)
    check (maintenance_margin_fraction > 0 and maintenance_margin_fraction <= 1),
  -- Charged on a forced close, on top of the taker fee. It makes the real cost
  -- of being liquidated worse than the position's loss, which is the whole
  -- reason the trader is shown a liquidation price at all.
  add column liquidation_fee_rate numeric(38, 18)
    check (liquidation_fee_rate >= 0),
  -- Above this notional the venue caps leverage lower than max_leverage_venue.
  -- Null means no tier, which is not the same as a tier of zero.
  add column max_leverage_notional numeric(38, 18)
    check (max_leverage_notional > 0),
  -- The depth the venue marks against. Module 2 needs it to know how far into
  -- the recorded book a fill of a given size should reach.
  add column impact_size_contracts integer
    check (impact_size_contracts > 0);

-- Maintenance margin above initial margin would mean a position is liquidatable
-- the instant it opens. No venue publishes that; a sync that produced it has
-- misread the payload, and the database should say so rather than let Module 2
-- compute a liquidation price above the entry.
alter table instruments
  add constraint instruments_maintenance_margin_below_initial check (
    initial_margin_fraction is null
    or maintenance_margin_fraction is null
    or maintenance_margin_fraction <= initial_margin_fraction
  );

-- Rule 11, fail closed, as a constraint rather than a hope. `listed` is what
-- the risk engine checks before it will allow an entry; an instrument cannot
-- become tradeable until the two fields a liquidation price is computed from
-- are actually known.
alter table instruments
  add constraint instruments_listed_needs_margin_fields check (
    not listed
    or (initial_margin_fraction is not null and maintenance_margin_fraction is not null)
  );

comment on column instruments.initial_margin_fraction is
  'Fraction of notional needed to open, from the venue product data. '
  '(Assumption) named for its meaning, not the venue field - the payload has '
  'not been read from this environment. A listed instrument cannot have it '
  'null; see instruments_listed_needs_margin_fields.';

comment on column instruments.maintenance_margin_fraction is
  'Fraction of notional below which the venue force-closes. Module 2 computes '
  'the liquidation price from this. (Assumption) see initial_margin_fraction.';

-- ---------------------------------------------------------------------------
-- R7: forced RLS and a policy on both new tables, in the same revision
-- ---------------------------------------------------------------------------
--
-- 0013's reference-table pattern, unchanged: everyone reads, only
-- fortitude_system writes, and DELETE is granted here (and only on reference
-- data) because this is exactly the data that gets corrected - a retention
-- sweep on the books, a reprocessed rate.

do $$
declare
  t text;
begin
  foreach t in array array['orderbook_snapshots', 'fx_rates'] loop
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
    execute format('grant select, insert, update, delete on %I to fortitude_system', t);
  end loop;
end
$$;
