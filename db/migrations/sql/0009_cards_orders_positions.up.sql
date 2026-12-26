-- The one order path, as tables. Handover 5.2 ("Cards, orders and positions")
-- and 6.4 (the state machine).
--
-- R1: card → risk engine → approval → order manager → risk engine → signer →
-- Delta. Every row here is a step on that path, and the constraints are the
-- parts of it the database can hold on its own:
--
--   * leverage <= 5, always, everywhere (R6)
--   * a stop order triggers on mark price or it is not a stop (R6)
--   * one owner per instrument per user per environment (risk check R1), which
--     is a primary key rather than a query the engine remembers to run
--   * a Fortitude order id exists before the order does, because it is NOT
--     NULL and unique

-- ---------------------------------------------------------------------------
-- trade_cards (T1)
-- ---------------------------------------------------------------------------

create table trade_cards (
  id                  uuid primary key default gen_random_uuid(),
  user_id             uuid not null references users (id) on delete cascade,

  -- Where it came from and who owns it. Both are polymorphic by design: the
  -- point of the card is that four very different ways in produce the same
  -- object, so there is no single table to reference.
  source_kind         text not null check (
                        source_kind in ('manual', 'chart', 'strategy', 'rules',
                                        'agent', 'link_image', 'news')
                      ),
  source_ref_id       uuid,
  owner_kind          text not null check (owner_kind in ('manual', 'strategy_run', 'agent')),
  owner_id            uuid,

  env                 text not null check (env in ('paper', 'testnet', 'live')),
  instrument_id       uuid not null references instruments (id),
  side                text not null check (side in ('long', 'short')),

  -- `trade_card.v1` from packages/schemas: the numbers and the sentence he is
  -- shown, validated before insert.
  body                jsonb not null,

  -- R10. The three figures on the card, in integer paise. "Most you can lose"
  -- is rounded up, so the number he agreed to is never smaller than the truth.
  max_loss_paise      bigint not null check (max_loss_paise > 0),
  target_gain_paise   bigint,
  funding_per_day_paise bigint,

  status              text not null default 'proposed' check (
                        status in ('proposed', 'awaiting_approval', 'approved',
                                   'repriced', 'expired', 'rejected', 'sent',
                                   'cancelled')
                      ),
  -- 10 minutes intraday, 60 for a daily card (6.4). Set by the writer, which
  -- knows the resolution.
  expires_at          timestamptz not null,
  approved_at         timestamptz,
  approval_kind       text check (approval_kind in ('tap', 'mandate')),
  approval_ref        uuid,
  created_at          timestamptz not null default now(),

  constraint trade_cards_approved_has_a_kind
    check ((approved_at is null) = (approval_kind is null))
);

create index trade_cards_user_idx on trade_cards (user_id, created_at desc);
create index trade_cards_live_idx on trade_cards (user_id, status)
  where status in ('proposed', 'awaiting_approval', 'approved');
create index trade_cards_owner_idx on trade_cards (owner_kind, owner_id);

comment on column trade_cards.status is
  'The agent role may only insert `proposed`, enforced by a restrictive policy '
  'in 0013. Everything else is the engine or the api moving it along.';

-- ---------------------------------------------------------------------------
-- intent_receipts (C1)
-- ---------------------------------------------------------------------------

-- C1 is the promise that he can always see what he agreed to: his words, the
-- card as it was on screen, the tap or the mandate that approved it, and the
-- orders that went out. The snapshot is stored rather than joined, because the
-- card can be repriced afterwards and the receipt must not change with it.
create table intent_receipts (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  trade_card_id uuid not null references trade_cards (id) on delete cascade,

  user_words    text,
  card_snapshot jsonb not null,
  card_hash     bytea not null,

  approval_kind text not null check (approval_kind in ('tap', 'mandate')),
  approval_ref  uuid,
  order_ids     uuid[] not null default '{}',

  created_at    timestamptz not null default now()
);

create index intent_receipts_user_idx on intent_receipts (user_id, created_at desc);
create index intent_receipts_card_idx on intent_receipts (trade_card_id);

-- ---------------------------------------------------------------------------
-- orders (O2–O6)
-- ---------------------------------------------------------------------------

create table orders (
  id                uuid primary key default gen_random_uuid(),
  user_id           uuid not null references users (id) on delete cascade,
  venue_connection_id uuid references venue_connections (id),
  trade_card_id     uuid references trade_cards (id),
  -- The bracket this order belongs to. The foreign key is added at the end of
  -- this file, because brackets point back at their entry order.
  bracket_id        uuid,

  role              text not null check (
                      role in ('entry', 'stop', 'target', 'close', 'protective_stop')
                    ),

  -- R12. Ours, assigned before the request goes out, which is what makes a
  -- retry safe and a reconcile possible.
  client_order_id   text not null unique,
  venue_order_id    text,

  instrument_id     uuid not null references instruments (id),
  side              text not null check (side in ('long', 'short')),
  order_type        text not null check (order_type in ('limit', 'stop_market', 'market')),

  size_contracts    integer not null check (size_contracts > 0),
  filled_contracts  integer not null default 0 check (filled_contracts >= 0),

  limit_price       numeric(38, 18),
  stop_price        numeric(38, 18),
  -- R6. Delta can trigger a stop on last price or mark price; last price can
  -- be wicked by a thin book and would stop him out at a price that never
  -- really traded.
  trigger_method    text not null default 'mark_price'
                      check (trigger_method in ('mark_price')),
  reduce_only       boolean not null default false,
  leverage          numeric(38, 18) not null,

  -- 6.4. Terminal: protected, rejected, cancelled.
  state             text not null default 'proposed' check (
                      state in ('proposed', 'checked', 'approved', 'rejected',
                                'cancelled', 'sent', 'partly_filled', 'filled',
                                'protected')
                    ),
  state_reason      text,
  reprice_count     integer not null default 0 check (reprice_count >= 0),

  env               text not null check (env in ('paper', 'testnet', 'live')),
  sent_at           timestamptz,
  acked_at          timestamptz,
  last_synced_at    timestamptz,
  created_at        timestamptz not null default now(),

  -- R6, and the one constraint in this schema most worth having: 5x is the
  -- ceiling everywhere, and no code path can write past it.
  constraint orders_leverage_ceiling check (leverage >= 1 and leverage <= 5),
  constraint orders_stop_triggers_on_mark
    check (role <> 'stop' or trigger_method = 'mark_price'),
  constraint orders_filled_within_size check (filled_contracts <= size_contracts)
);

create index orders_user_idx on orders (user_id, created_at desc);
create index orders_open_idx on orders (user_id, state)
  where state in ('sent', 'partly_filled', 'filled');
create index orders_card_idx on orders (trade_card_id);
create index orders_venue_idx on orders (venue_order_id) where venue_order_id is not null;

comment on constraint orders_leverage_ceiling on orders is
  'R6. Leverage is set explicitly on every entry and never exceeds 5x. A '
  'CHECK, so a bug in the risk engine cannot write a sixth.';

-- ---------------------------------------------------------------------------
-- brackets (O5)
-- ---------------------------------------------------------------------------

create table brackets (
  id                  uuid primary key default gen_random_uuid(),
  user_id             uuid not null references users (id) on delete cascade,

  entry_order_id      uuid not null references orders (id) on delete cascade,
  stop_order_id       uuid references orders (id),
  target_order_id     uuid references orders (id),

  status              text not null default 'pending' check (
                        status in ('pending', 'resting', 'stop_confirmed',
                                   'stop_missing', 'user_cancelled_once', 'closed')
                      ),
  stop_qty            integer not null default 0 check (stop_qty >= 0),
  stop_confirmed_at   timestamptz,
  -- O5: the stop is re-placed once without asking. A second cancellation is a
  -- decision for him, not for us, so the counter is on the row.
  stop_replaced_count integer not null default 0 check (stop_replaced_count >= 0),

  created_at          timestamptz not null default now(),

  unique (entry_order_id)
);

create index brackets_user_idx on brackets (user_id, created_at desc);
create index brackets_unprotected_idx on brackets (user_id, status)
  where status in ('pending', 'resting', 'stop_missing');

alter table orders add constraint orders_bracket_fk
  foreign key (bracket_id) references brackets (id) on delete set null;

-- ---------------------------------------------------------------------------
-- order_transitions and fills
-- ---------------------------------------------------------------------------

-- 6.4: every transition writes a row here and an audit row in the same
-- transaction. This is what S28 walks to show how an order got where it is.
create table order_transitions (
  id         uuid primary key default gen_random_uuid(),
  order_id   uuid not null references orders (id) on delete cascade,
  user_id    uuid not null references users (id) on delete cascade,
  from_state text,
  to_state   text not null,
  cause      text not null,
  at         timestamptz not null default now()
);

create index order_transitions_order_idx on order_transitions (order_id, at);
create index order_transitions_user_idx on order_transitions (user_id);

create table fills (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references users (id) on delete cascade,
  order_id       uuid not null references orders (id) on delete cascade,

  -- Delta's id, unique so replaying the websocket or a reconcile cannot
  -- double-count a fill.
  venue_fill_id  text not null unique,

  price          numeric(38, 18) not null,
  size_contracts integer not null check (size_contracts > 0),
  fee_usd        numeric(38, 18) not null default 0,
  fee_paise      bigint not null default 0,
  liquidity      text not null check (liquidity in ('maker', 'taker')),
  ts             timestamptz not null
);

create index fills_order_idx on fills (order_id, ts);
create index fills_user_idx on fills (user_id, ts desc);

-- ---------------------------------------------------------------------------
-- positions and instrument_owners
-- ---------------------------------------------------------------------------

create table positions (
  id                    uuid primary key default gen_random_uuid(),
  user_id               uuid not null references users (id) on delete cascade,
  venue_connection_id   uuid references venue_connections (id),
  instrument_id         uuid not null references instruments (id),
  env                   text not null check (env in ('paper', 'testnet', 'live')),

  owner_kind            text not null check (owner_kind in ('manual', 'strategy_run', 'agent')),
  owner_id              uuid,

  -- Signed: negative is short. No CHECK, because zero is a closed position and
  -- the reconciler writes it before it sets closed_at.
  size_contracts        integer not null default 0,
  avg_entry             numeric(38, 18),

  protected             boolean not null default false,
  protecting_bracket_id uuid references brackets (id),

  -- The handover calls this `foreign`. That is a reserved word in SQL and
  -- cannot be an unquoted column name, and a column you have to quote
  -- everywhere is a column someone will eventually get wrong.
  is_foreign            boolean not null default false,

  unrealised_paise      bigint not null default 0,
  realised_paise        bigint not null default 0,

  opened_at             timestamptz not null default now(),
  closed_at             timestamptz,
  last_reconciled_at    timestamptz
);

create index positions_user_idx on positions (user_id, env);
create unique index positions_one_open_per_instrument
  on positions (user_id, env, instrument_id)
  where closed_at is null;

comment on column positions.is_foreign is
  'True when the position was not opened by Fortitude — he traded on Delta '
  'directly. The risk engine refuses to trade that instrument while it is '
  'true, because we cannot reason about a stop we did not place.';

-- Risk check R1: one owner per instrument. A manual trade and a strategy run
-- fighting over the same instrument is how a stop gets cancelled by something
-- that did not place it, so the database holds the rule rather than the engine
-- remembering to ask.
create table instrument_owners (
  user_id       uuid not null references users (id) on delete cascade,
  env           text not null check (env in ('paper', 'testnet', 'live')),
  instrument_id uuid not null references instruments (id) on delete cascade,
  owner_kind    text not null check (owner_kind in ('manual', 'strategy_run', 'agent')),
  owner_id      uuid,
  since         timestamptz not null default now(),

  primary key (user_id, env, instrument_id)
);
