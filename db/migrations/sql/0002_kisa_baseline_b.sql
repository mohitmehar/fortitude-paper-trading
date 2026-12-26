-- Venues, perpetual contracts, candles and funding rates.
--
-- Money and prices are `numeric(38, 8)`, not bigint and not float.
--
--   - Not float: binary floating point cannot hold 0.1 exactly, and a ledger
--     that drifts cannot be reconciled against a venue statement.
--   - Not bigint-of-minor-units: that works when every amount is rupees to two
--     places. A platform quoting BTC to eight decimals and small-caps to more
--     would have to pick a scale in advance, and a notional scaled to eight
--     places overflows a 64-bit integer sooner than is comfortable.
--
-- `numeric` is arbitrary-precision exact decimal, so it satisfies the rule
-- "money is never a float" while leaving the scale open.

create type venue as enum ('other', 'delta', 'mocha');

-- ---------------------------------------------------------------------------
-- Venue connections
-- ---------------------------------------------------------------------------

create table venue_connections (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references users (id) on delete cascade,
  venue          venue not null,

  -- Encrypted in the application, not by the database: keys live in a secrets
  -- manager and plaintext never reaches Postgres.
  credentials_ciphertext bytea not null,
  credentials_nonce      bytea not null,
  encryption_key_id      text not null,

  -- The beta reads prices and never places orders, so a key with trading
  -- permission is more access than we need. Recorded here so the UI can say so.
  is_read_only   boolean not null default true,

  connected_at   timestamptz not null default now(),
  last_ok_at     timestamptz,
  last_error     text,

  unique (user_id, venue)
);

comment on table venue_connections is
  'One connection per venue per user. Kisa never routes orders in the beta.';

-- ---------------------------------------------------------------------------
-- Contracts
-- ---------------------------------------------------------------------------

create type underlying_class as enum ('crypto', 'commodity', 'index', 'fx');

-- LINEAR contracts are margined in the quote currency and their PnL is linear
-- in price. INVERSE contracts are margined in the base asset and every formula
-- differs; the engine rejects them rather than computing plausible-looking
-- wrong numbers, so the column exists to make that check possible.
create type settlement_style as enum ('linear', 'inverse');

create table contracts (
  id              uuid primary key default gen_random_uuid(),
  venue           venue not null,
  symbol          text not null,
  name            text not null,

  underlying      underlying_class not null,
  settlement      settlement_style not null default 'linear',

  base            text not null,
  quote           text not null,
  margin_asset    text not null,

  tick_size       numeric(38, 8) not null check (tick_size > 0),
  step_size       numeric(38, 8) not null check (step_size > 0),
  contract_size   numeric(38, 8) not null default 1 check (contract_size > 0),

  max_leverage    numeric(8, 2) not null check (max_leverage >= 1),
  -- Fraction of notional that must remain as margin before liquidation.
  -- Venues tier this by position size; this is the base tier and the engine
  -- treats it as a floor rather than the whole truth.
  maintenance_margin_rate numeric(10, 8) not null
    check (maintenance_margin_rate > 0 and maintenance_margin_rate < 1),

  funding_interval_hours  integer not null default 8
    check (funding_interval_hours > 0 and 24 % funding_interval_hours = 0),
  funding_offset_hours    integer not null default 0
    check (funding_offset_hours >= 0),

  is_active       boolean not null default true,
  updated_at      timestamptz not null default now(),

  unique (venue, symbol),
  constraint funding_offset_within_interval
    check (funding_offset_hours < funding_interval_hours)
);

create index contracts_lookup_idx on contracts (venue, symbol) where is_active;
create index contracts_class_idx on contracts (underlying) where is_active;

comment on column contracts.funding_interval_hours is
  'Hours between funding settlements. Must divide 24 evenly, or the schedule '
  'drifts against the UTC day and a backtest charges funding at the wrong times.';

-- ---------------------------------------------------------------------------
-- Funding rates
-- ---------------------------------------------------------------------------

-- Without this table a backtest cannot charge real funding, and on anything
-- held beyond a few hours funding is usually the largest cost. A strategy
-- backtested without it is not slightly optimistic; it is a different strategy.
create table funding_rates (
  contract_id  uuid not null references contracts (id) on delete cascade,
  settled_at   timestamptz not null,
  -- Decimal fraction applied to notional, e.g. 0.0001 for 1 basis point.
  -- Positive means longs paid shorts.
  rate         numeric(18, 10) not null,
  -- The mark price at settlement, which is what notional was measured on.
  mark_price   numeric(38, 8),

  primary key (contract_id, settled_at)
);

create index funding_rates_recent_idx on funding_rates (contract_id, settled_at desc);

-- ---------------------------------------------------------------------------
-- Candles
-- ---------------------------------------------------------------------------

-- Perps trade continuously, so there are no session gaps, no holidays and no
-- trading-day concept. Bars are anchored to the UTC epoch.
create table candles_1d (
  contract_id  uuid not null references contracts (id) on delete cascade,
  bar_date     date not null,
  open         numeric(38, 8) not null,
  high         numeric(38, 8) not null,
  low          numeric(38, 8) not null,
  close        numeric(38, 8) not null,
  volume       numeric(38, 8) not null default 0,
  turnover     numeric(38, 8),
  open_interest numeric(38, 8),
  ingested_at  timestamptz not null default now(),

  primary key (contract_id, bar_date),
  constraint daily_high_is_highest check (high >= low)
);

create table candles_1m (
  contract_id  uuid not null references contracts (id) on delete cascade,
  bar_at       timestamptz not null,
  open         numeric(38, 8) not null,
  high         numeric(38, 8) not null,
  low          numeric(38, 8) not null,
  close        numeric(38, 8) not null,
  volume       numeric(38, 8) not null default 0,
  turnover     numeric(38, 8),
  ingested_at  timestamptz not null default now(),

  primary key (contract_id, bar_at),
  constraint minute_high_is_highest check (high >= low)
) partition by range (bar_at);

comment on table candles_1m is
  'One-minute bars, partitioned by month. A 24/7 market produces 1,440 bars a '
  'day per contract - about 525,600 a year - so the partitions matter sooner '
  'here than they would on an exchange that closes.';

create table candles_1m_2026_10 partition of candles_1m
  for values from ('2026-10-01') to ('2026-11-01');
create table candles_1m_2026_11 partition of candles_1m
  for values from ('2026-11-01') to ('2026-12-01');
create table candles_1m_2026_12 partition of candles_1m
  for values from ('2026-12-01') to ('2027-01-01');

-- Tracks how far history has been loaded, so a restarted loader resumes
-- instead of paging through everything again.
create table candle_load_state (
  contract_id  uuid not null references contracts (id) on delete cascade,
  timeframe    text not null check (timeframe in ('1m', '1d', 'funding')),
  loaded_from  timestamptz,
  loaded_to    timestamptz,
  updated_at   timestamptz not null default now(),

  primary key (contract_id, timeframe)
);

-- ---------------------------------------------------------------------------
-- Watchlists
-- ---------------------------------------------------------------------------

create table watchlists (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  -- Stable handle a strategy spec references: {"type":"watchlist","id":"majors"}.
  slug        text not null,
  name        text not null,
  created_at  timestamptz not null default now(),

  unique (user_id, slug)
);

create table watchlist_items (
  watchlist_id uuid not null references watchlists (id) on delete cascade,
  contract_id  uuid not null references contracts (id) on delete cascade,
  position     integer not null default 0,
  added_at     timestamptz not null default now(),

  primary key (watchlist_id, contract_id)
);
