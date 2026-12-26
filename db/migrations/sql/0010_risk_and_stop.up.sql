-- Limits, the record of every risk check, the kill switches and the cooldown
-- state. Handover 5.2 ("Risk, limits and STOP"), K1–K5.
--
-- The theme of this file is that limits can only be tightened. Every ceiling
-- is a CHECK at the default value, so K2's "he can make it stricter" is the
-- only direction the database allows. A bug in the API, a bad migration or
-- someone with a psql prompt cannot loosen them.

-- ---------------------------------------------------------------------------
-- risk_limits (K1, K2)
-- ---------------------------------------------------------------------------

create table risk_limits (
  id                     uuid primary key default gen_random_uuid(),
  user_id                uuid not null references users (id) on delete cascade,

  scope                  text not null check (
                           scope in ('account', 'strategy_run', 'agent', 'manual')
                         ),
  scope_id               uuid,
  version                integer not null default 1 check (version >= 1),

  -- R10. The budget this scope is allowed to risk, in integer paise.
  budget_paise           bigint not null check (budget_paise > 0),

  -- Basis points of the budget. 200 bps = 2%, which on a ₹50,000 budget is
  -- ₹1,000 — the "most you can lose" on one trade.
  per_trade_loss_bps     integer not null default 200
                           check (per_trade_loss_bps > 0 and per_trade_loss_bps <= 200),
  daily_loss_bps         integer not null default 500
                           check (daily_loss_bps > 0 and daily_loss_bps <= 500),
  total_loss_bps         integer not null default 1500
                           check (total_loss_bps > 0 and total_loss_bps <= 1500),
  account_daily_loss_bps integer not null default 800
                           check (account_daily_loss_bps > 0 and account_daily_loss_bps <= 800),

  max_leverage           numeric(38, 18) not null default 5
                           check (max_leverage >= 1 and max_leverage <= 5),
  max_open_positions     integer not null default 3
                           check (max_open_positions >= 1 and max_open_positions <= 3),
  max_trades_per_day     integer not null default 5
                           check (max_trades_per_day >= 1 and max_trades_per_day <= 5),

  -- The two that run the other way: a longer cooldown and fewer stop-outs are
  -- the stricter settings, so the CHECK is a floor and a ceiling respectively.
  cooldown_after_stop_min integer not null default 30
                           check (cooldown_after_stop_min >= 30),
  max_stopouts_per_day   integer not null default 2
                           check (max_stopouts_per_day >= 1 and max_stopouts_per_day <= 2),

  expires_at             timestamptz,
  signed_at              timestamptz,
  created_at             timestamptz not null default now(),

  unique (user_id, scope, scope_id, version)
);

create index risk_limits_scope_idx on risk_limits (user_id, scope, scope_id, version desc);

comment on table risk_limits is
  'K1, K2. Every CHECK sits at the default, so a limit can only be made '
  'tighter. Widening is not an UPDATE anywhere in the system; it would be a '
  'migration, reviewed.';

-- `strategy_runs` lands in 0011 and carries a risk_limits_id, so the foreign
-- key is created there.

-- ---------------------------------------------------------------------------
-- risk_checks (K3)
-- ---------------------------------------------------------------------------

create table risk_checks (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null references users (id) on delete cascade,
  trade_card_id   uuid not null references trade_cards (id) on delete cascade,

  -- Two phases on purpose (6.3). `card_build` sizes the trade and is what he
  -- is shown; `pre_send` runs again against the live price immediately before
  -- the signer is called, because the first answer is already stale.
  phase           text not null check (phase in ('card_build', 'pre_send')),
  passed          boolean not null,

  -- The eight checks plus the guards, each with its own verdict and the
  -- numbers it used. This is what a rejection sentence is generated from, so
  -- it is stored rather than recomputed.
  results         jsonb not null,
  intent_digest   bytea,
  context_snapshot jsonb not null default '{}'::jsonb,
  engine_version  text not null,

  -- Which database role wrote this row, filled by the database and not by the
  -- caller. The signer trusts a `pre_send` row only if it was written by
  -- fortitude_system, and `current_user` is the one claim an application
  -- cannot forge.
  written_by      name not null default current_user,
  created_at      timestamptz not null default now()
);

create index risk_checks_card_idx on risk_checks (trade_card_id, phase, created_at desc);
create index risk_checks_user_idx on risk_checks (user_id, created_at desc);

comment on column risk_checks.written_by is
  'Set by the database from current_user. A restrictive policy in 0013 lets '
  'only fortitude_system insert a pre_send row, and the signer checks both.';

-- ---------------------------------------------------------------------------
-- kill_switches (K5)
-- ---------------------------------------------------------------------------

create table kill_switches (
  id          uuid primary key default gen_random_uuid(),
  scope       text not null check (scope in ('global', 'user', 'strategy_run', 'agent')),
  -- Null for the global switch, which every role can read and no user owns.
  user_id     uuid references users (id) on delete cascade,
  scope_id    uuid,

  engaged     boolean not null default false,
  reason      text,
  engaged_by  text,
  engaged_at  timestamptz,
  released_at timestamptz,
  released_by text,

  created_at  timestamptz not null default now(),

  constraint kill_switches_global_has_no_user
    check ((scope = 'global') = (user_id is null)),
  constraint kill_switches_engaged_has_a_time
    check ((engaged and engaged_at is not null) or not engaged)
);

-- One global switch, and one per scope target. A partial unique index rather
-- than a primary key, because `scope_id` is null for the global and the user
-- scopes and NULLs do not collide in a plain unique index.
create unique index kill_switches_one_global on kill_switches ((true)) where scope = 'global';
create unique index kill_switches_one_per_user on kill_switches (user_id)
  where scope = 'user';
create unique index kill_switches_one_per_scope on kill_switches (scope, scope_id)
  where scope in ('strategy_run', 'agent');

create index kill_switches_engaged_idx on kill_switches (scope) where engaged;

comment on table kill_switches is
  'K5. Every signer call checks the global row and the row for the user. '
  'Engaging one never blocks a cancel, a stop or a reduce-only close (R13).';

-- ---------------------------------------------------------------------------
-- guard_state (K2)
-- ---------------------------------------------------------------------------

-- The cooldown after a stop-out, and the stop-out count for the day. Keyed on
-- the trading day, which R11 defines as the UTC date — so the counter resets
-- at 05:30 IST and not at local midnight.
create table guard_state (
  user_id       uuid not null references users (id) on delete cascade,
  instrument_id uuid not null references instruments (id) on delete cascade,
  trading_day   date not null,

  last_stop_at  timestamptz,
  stopouts_today integer not null default 0 check (stopouts_today >= 0),

  primary key (user_id, instrument_id, trading_day)
);

comment on column guard_state.trading_day is
  'R11. app.trading_day(now()) — the UTC date. A stop-out at 05:00 IST counts '
  'against the previous day, which is the same day the venue counts it in.';
