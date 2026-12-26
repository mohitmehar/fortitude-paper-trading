-- Strategies, backtests, paper runs, alerts and the workspace.
--
-- Three rules shape this file:
--   - Nothing overwrites. Every edit is a new version.
--   - Every signal, fill and stop links to the strategy version that produced
--     it, so any result traces back to exact rules.
--   - A run records how funding was treated and which fee card priced it. A
--     perp result without those two facts cannot be interpreted later.

-- ---------------------------------------------------------------------------
-- Strategies
-- ---------------------------------------------------------------------------

create table strategies (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  name        text not null check (length(trim(name)) > 0),
  created_at  timestamptz not null default now(),
  archived_at timestamptz,

  unique (user_id, name)
);

-- The spec is encrypted in the application before it ever reaches Postgres, so
-- a backup, a managed-service engineer or a stolen dump yields ciphertext.
-- Decryption happens in engine memory only and writes an access_log row.
create table strategy_versions (
  id              uuid primary key default gen_random_uuid(),
  strategy_id     uuid not null references strategies (id) on delete cascade,
  version         integer not null check (version >= 1),

  spec_ciphertext bytea not null,
  spec_nonce      bytea not null,
  encryption_key_id text not null,

  -- Enough to list and compare versions without decrypting anything.
  summary         text,
  diff_from_previous jsonb,
  has_unconfirmed_assumptions boolean not null default true,

  -- Denormalised from the spec so a listing can show the risk without a
  -- decrypt. Leverage is the first thing anyone wants to see.
  venue           venue,
  leverage        numeric(8, 2) check (leverage >= 1),
  direction       text check (direction in ('long', 'short')),

  created_at      timestamptz not null default now(),
  created_by      uuid references users (id),
  confirmed_at    timestamptz,

  unique (strategy_id, version)
);

create index strategy_versions_latest_idx on strategy_versions (strategy_id, version desc);

-- The spec is immutable once written: editing it would silently change what a
-- past backtest claims to have run. Confirmation fields may still change,
-- because confirming an assumption is a legitimate update.
create or replace function strategy_version_spec_is_immutable() returns trigger
  language plpgsql
as $$
begin
  if new.spec_ciphertext is distinct from old.spec_ciphertext
     or new.spec_nonce is distinct from old.spec_nonce
     or new.encryption_key_id is distinct from old.encryption_key_id
     or new.version is distinct from old.version
     or new.strategy_id is distinct from old.strategy_id
     or new.created_at is distinct from old.created_at
  then
    raise exception
      'A strategy version is immutable once written; create a new version instead'
      using errcode = 'restrict_violation';
  end if;
  return new;
end;
$$;

create trigger strategy_versions_spec_immutable
  before update on strategy_versions
  for each row execute function strategy_version_spec_is_immutable();

-- ---------------------------------------------------------------------------
-- Backtests
-- ---------------------------------------------------------------------------

create type run_status as enum ('queued', 'running', 'finished', 'failed', 'cancelled');

-- How funding was charged. Stored per run because it changes the answer more
-- than any other setting, and a result card has to be able to say which.
create type funding_treatment as enum ('actual', 'fixed', 'ignored');

create table backtests (
  id            uuid primary key default gen_random_uuid(),
  strategy_version_id uuid not null references strategy_versions (id) on delete cascade,
  user_id       uuid not null references users (id) on delete cascade,
  status        run_status not null default 'queued',

  -- Reproducibility: these let a run be repeated to the same result.
  period_from   timestamptz not null,
  period_to     timestamptz not null,
  engine_version text not null,
  venue         venue not null,
  fee_card_effective_from date not null,
  -- False when the run used placeholder fee rates. Any result card built on
  -- an unverified card must say so.
  fee_rates_verified boolean not null default false,
  funding_mode  funding_treatment not null,

  -- Headline figures, in the margin currency.
  total_return      numeric(38, 8),
  max_drawdown      numeric(38, 8),
  win_rate          numeric(5, 4),
  trade_count       integer,
  avg_holding_hours numeric(12, 2),

  -- Costs split out, because on a perp the balance between them is the
  -- finding: fees say something about entries, funding about holding time.
  total_fees        numeric(38, 8),
  total_funding     numeric(38, 8),
  -- Trades the venue would have closed. A backtest reporting a profit with
  -- liquidations in it is describing a strategy that blew up on the way.
  liquidation_count integer,

  warnings      jsonb not null default '[]'::jsonb,

  started_at    timestamptz,
  finished_at   timestamptz,
  error         text,
  created_at    timestamptz not null default now(),

  constraint backtest_period_is_ordered check (period_to >= period_from)
);

create index backtests_user_idx on backtests (user_id, created_at desc);

create type trade_side as enum ('long', 'short');

create type exit_reason as enum (
  'take_profit', 'stop_loss', 'trailing_stop', 'max_holding',
  'funding_too_expensive', 'rule', 'liquidation', 'run_ended'
);

create table backtest_trades (
  id              uuid primary key default gen_random_uuid(),
  backtest_id     uuid not null references backtests (id) on delete cascade,
  contract_id     uuid not null references contracts (id),
  side            trade_side not null,

  entry_at        timestamptz not null,
  entry_price     numeric(38, 8) not null,
  exit_at         timestamptz,
  exit_price      numeric(38, 8),
  quantity        numeric(38, 8) not null check (quantity > 0),

  leverage        numeric(8, 2) not null check (leverage >= 1),
  margin          numeric(38, 8) not null,
  liquidation_price numeric(38, 8),

  -- Itemised so every figure on the results card rebuilds from this list.
  gross_pnl       numeric(38, 8),
  fees            numeric(38, 8),
  funding         numeric(38, 8),
  net_pnl         numeric(38, 8),
  funding_settlements integer,
  reason          exit_reason,

  constraint trade_exit_is_after_entry check (exit_at is null or exit_at >= entry_at)
);

create index backtest_trades_run_idx on backtest_trades (backtest_id, entry_at);

-- ---------------------------------------------------------------------------
-- Paper runs
-- ---------------------------------------------------------------------------

create type paper_status as enum (
  'running', 'stopped_by_user', 'stopped_by_guard_rail', 'finished', 'failed'
);

create table paper_runs (
  id            uuid primary key default gen_random_uuid(),
  strategy_version_id uuid not null references strategy_versions (id),
  user_id       uuid not null references users (id) on delete cascade,
  status        paper_status not null default 'running',

  -- Guard rails. Enforced, never merely displayed; a breach stops the run.
  capital             numeric(38, 8) not null check (capital > 0),
  max_notional_per_position numeric(38, 8) check (max_notional_per_position > 0),
  max_daily_loss      numeric(38, 8) check (max_daily_loss > 0),
  max_open_positions  integer check (max_open_positions > 0),
  -- A ceiling independent of the strategy's own leverage, so one edit to a
  -- spec cannot quietly raise the risk of a running strategy.
  max_leverage        numeric(8, 2) check (max_leverage >= 1),

  engine_version text not null,
  started_at    timestamptz not null default now(),
  stopped_at    timestamptz,
  stop_reason   text,

  realised_pnl   numeric(38, 8) not null default 0,
  unrealised_pnl numeric(38, 8) not null default 0,
  funding_paid   numeric(38, 8) not null default 0
);

create index paper_runs_active_idx on paper_runs (user_id) where status = 'running';

comment on table paper_runs is
  'Must survive a server restart with positions intact, so all run state lives '
  'here rather than in engine memory. Perps run 24/7, so a restart is far more '
  'likely to happen mid-position than on an exchange that closes overnight.';

create table paper_positions (
  id            uuid primary key default gen_random_uuid(),
  paper_run_id  uuid not null references paper_runs (id) on delete cascade,
  contract_id   uuid not null references contracts (id),
  side          trade_side not null,
  quantity      numeric(38, 8) not null check (quantity > 0),
  entry_price   numeric(38, 8) not null,

  leverage      numeric(8, 2) not null check (leverage >= 1),
  margin        numeric(38, 8) not null,
  -- Recomputed as funding accrues: every payment eats margin and walks the
  -- liquidation price closer.
  liquidation_price numeric(38, 8),
  funding_paid  numeric(38, 8) not null default 0,

  opened_at     timestamptz not null default now(),
  closed_at     timestamptz
);

create unique index paper_positions_one_open_per_contract
  on paper_positions (paper_run_id, contract_id)
  where closed_at is null;

create table paper_fills (
  id             uuid primary key default gen_random_uuid(),
  paper_run_id   uuid not null references paper_runs (id) on delete cascade,
  position_id    uuid references paper_positions (id) on delete set null,
  contract_id    uuid not null references contracts (id),
  side           text not null check (side in ('buy', 'sell')),
  quantity       numeric(38, 8) not null check (quantity > 0),
  -- After slippage: the price the engine believes it would really have got.
  fill_price     numeric(38, 8) not null,
  fees           numeric(38, 8) not null default 0,
  is_maker       boolean not null default false,
  filled_at      timestamptz not null default now()
);

create index paper_fills_run_idx on paper_fills (paper_run_id, filled_at desc);

-- Each funding settlement charged against a live paper position, so the
-- trader can see where the money went rather than only a net figure.
create table paper_funding_payments (
  id            uuid primary key default gen_random_uuid(),
  paper_run_id  uuid not null references paper_runs (id) on delete cascade,
  position_id   uuid not null references paper_positions (id) on delete cascade,
  settled_at    timestamptz not null,
  rate          numeric(18, 10) not null,
  notional      numeric(38, 8) not null,
  -- Positive means the trader paid.
  amount        numeric(38, 8) not null,

  unique (position_id, settled_at)
);

create table signals (
  id             uuid primary key default gen_random_uuid(),
  paper_run_id   uuid not null references paper_runs (id) on delete cascade,
  strategy_version_id uuid not null references strategy_versions (id),
  contract_id    uuid not null references contracts (id),
  action         text not null check (action in ('enter', 'exit')),
  bar_at         timestamptz not null,
  price          numeric(38, 8) not null,
  reason         text,
  created_at     timestamptz not null default now()
);

create index signals_run_idx on signals (paper_run_id, created_at desc);

-- ---------------------------------------------------------------------------
-- Alerts
-- ---------------------------------------------------------------------------

create table alerts (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  signal_id     uuid references signals (id) on delete cascade,
  channel       text not null default 'in_app'
    check (channel in ('in_app', 'telegram', 'whatsapp', 'email')),

  body          text not null,
  chart_snapshot_url text,

  -- All four, so signal-to-alert delay is measurable rather than asserted.
  tick_at       timestamptz,
  signal_at     timestamptz,
  sent_at       timestamptz,
  seen_at       timestamptz,

  created_at    timestamptz not null default now()
);

create index alerts_user_idx on alerts (user_id, created_at desc);
create index alerts_unseen_idx on alerts (user_id) where seen_at is null;

comment on column alerts.tick_at is
  'When the venue stamped the tick - not when we received it. The delay the '
  'trader cares about is measured from here.';

-- ---------------------------------------------------------------------------
-- Workspace
-- ---------------------------------------------------------------------------

create table chat_messages (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  role        text not null check (role in ('user', 'assistant', 'system')),
  body        text not null,
  card        jsonb,
  strategy_version_id uuid references strategy_versions (id) on delete set null,
  created_at  timestamptz not null default now()
);

create index chat_messages_user_idx on chat_messages (user_id, created_at);

comment on table chat_messages is
  'Nothing secret is stored here. Sign-in codes and venue API keys are cards, '
  'never messages, and a key typed as a message is rejected unstored.';

create table saved_views (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  name        text not null,
  definition  jsonb not null,
  created_at  timestamptz not null default now(),

  unique (user_id, name)
);

create table pinned_widgets (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  kind        text not null,
  definition  jsonb not null,
  position    integer not null default 0,
  created_at  timestamptz not null default now()
);

comment on table pinned_widgets is
  'Home board. The definition is stored rather than a rendered snapshot, so a '
  'pinned card survives a reload and keeps updating.';
