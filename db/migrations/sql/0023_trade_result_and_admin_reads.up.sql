-- Module 6's request (docs/schema-requests/module-6.md): the daily summary, the
-- bake-off's one hand-entered figure, the columns a closed trade's *net* result
-- is read from, and the narrow reads the admin screens need.
--
-- `services/api` is written against exactly this SQL and
-- `services/api/tests/pg/`'s `pg6` fixture skips without it, naming
-- `daily_summaries`, `bakeoff_fix_hours`, `alerts.held` and
-- `positions.exit_reason`.
--
-- Every admin grant here is **column-level** wherever a column could hold
-- something the admin must not read: what the model wrote (`ai_calls.output`,
-- R4) and free text in `alerts`. A column-level grant is the same restriction
-- as a view, enforced by the database rather than by the shape of a query, so
-- an admin at a psql prompt is held to it too - the reasoning 0013 already
-- used for `venue_connections`.
--
-- RECONCILE item 6c is the other half of request 8: Module 2 closes positions
-- and does not write these columns, because they did not exist when it was
-- built. Until it does, the daily summary and the trades CSV show gross rather
-- than net - but the defaults below make that a zero rather than a null, so
-- "net" and "gross" differ by a number and not by a crash.

-- ---------------------------------------------------------------------------
-- 1. daily_summaries (spec 06)
-- ---------------------------------------------------------------------------
--
-- One row per trader per trading day. `body` is the rendered summary: the
-- figures are computed by code at build time and frozen, because a summary
-- recomputed next week against today's prices is a different summary.
--
-- Keyed on the trading day, which starts 00:00 UTC (rule: `app.trading_day`).

create table daily_summaries (
  user_id     uuid not null references users (id) on delete cascade,
  trading_day date not null,
  body        jsonb not null,
  built_at    timestamptz not null default now(),

  primary key (user_id, trading_day)
);

comment on table daily_summaries is
  'Spec 06. The 20:00 IST summary, built once per trader per trading day and '
  'frozen. The trading day is the UTC date (app.trading_day), so a trade at '
  '05:00 IST belongs to the previous one.';

alter table daily_summaries enable row level security;
alter table daily_summaries force row level security;

create policy daily_summaries_owner on daily_summaries for all
  to fortitude_app
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());
create policy daily_summaries_system on daily_summaries for all to fortitude_system
  using (true) with check (true);

-- No UPDATE: a summary is built once. If the build has to be re-run, the row
-- is rebuilt by `fortitude_system`, which has the `_system` policy and the
-- grant below.
grant select, insert on daily_summaries to fortitude_app;
grant select, insert, update on daily_summaries to fortitude_system;

-- ---------------------------------------------------------------------------
-- 2. bakeoff_fix_hours (spec 06, Z2)
-- ---------------------------------------------------------------------------
--
-- The one figure in the bake-off readout that cannot be measured: how long the
-- owner spent fixing each mode. Hand-entered, admin-only, and it has no
-- `user_id` because it is a property of the mode and not of a trader.

create table bakeoff_fix_hours (
  mode       text primary key check (mode in ('manual', 'chart', 'rules', 'agent', 'strategy')),
  hours      numeric(6, 2) not null check (hours >= 0),
  updated_by uuid not null references users (id),
  updated_at timestamptz not null default now()
);

comment on table bakeoff_fix_hours is
  'Z2. Hours the owner spent fixing each way in, entered by hand. The rest of '
  'the readout is measured; this is the column that is not, which is why it '
  'records who entered it and when.';

alter table bakeoff_fix_hours enable row level security;
alter table bakeoff_fix_hours force row level security;

create policy bakeoff_fix_hours_admin on bakeoff_fix_hours for all to fortitude_admin
  using (true) with check (true);
create policy bakeoff_fix_hours_system on bakeoff_fix_hours for all to fortitude_system
  using (true) with check (true);

grant select, insert, update on bakeoff_fix_hours to fortitude_admin, fortitude_system;

-- ---------------------------------------------------------------------------
-- 3. The admin reads the AI cost, never what the model wrote (R4)
-- ---------------------------------------------------------------------------

create policy ai_calls_admin_read on ai_calls for select to fortitude_admin using (true);
grant select (id, user_id, ts, task, model, tier, cost_paise, outcome)
  on ai_calls to fortitude_admin;

-- ---------------------------------------------------------------------------
-- 4. alerts.held, and the kill switch's alert
-- ---------------------------------------------------------------------------
--
-- A held alert is one that arrived in his quiet hours: `held = true` with
-- `push_sent_at` null. The 07:00 sweep flips `held` and stamps the push. A
-- critical alert is never held - `alerts_critical_ignores_quiet_hours` from
-- 0012 already makes that a constraint rather than a convention.

alter table alerts add column held boolean not null default false;

-- Partial, because the sweep asks "whose alerts are still held" and all but a
-- handful of rows are not.
create index alerts_held_idx on alerts (user_id) where held;

comment on column alerts.held is
  'N2. Raised during his quiet hours and not pushed yet. The 07:00 IST sweep '
  'releases it and stamps push_sent_at. A critical alert ignores quiet hours '
  'and is therefore never held.';

-- The global kill switch alerts every trader in the same transaction as the
-- switch, so this INSERT is across users - without it the switch engages and
-- nobody is told, and because the alert is part of the same transaction the
-- engage itself fails.
create policy alerts_admin_insert on alerts for insert to fortitude_admin with check (true);
create policy alerts_admin_read on alerts for select to fortitude_admin using (true);

grant insert on alerts to fortitude_admin;
-- Not `title` or `body`: the queue-age metric needs timestamps and a kind, not
-- the sentence the trader was shown.
grant select (id, user_id, kind, severity, created_at, push_sent_at, read_at, held)
  on alerts to fortitude_admin;

-- ---------------------------------------------------------------------------
-- 5. "cause missing": the admin's integrity count over orders
-- ---------------------------------------------------------------------------
--
-- Spec 06's integrity panel counts order transitions with no recorded cause.
-- Read-only, across users, and only the columns that count: no prices, no
-- sizes, no leverage.

create policy orders_admin_read on orders for select to fortitude_admin using (true);
grant select (id, user_id, client_order_id, role, state, trade_card_id, instrument_id,
              side, created_at)
  on orders to fortitude_admin;

create policy order_transitions_admin_read on order_transitions for select
  to fortitude_admin using (true);
grant select (order_id, user_id, to_state, cause, at) on order_transitions to fortitude_admin;

-- ---------------------------------------------------------------------------
-- 6. Health: push, heartbeats and paper fidelity
-- ---------------------------------------------------------------------------
--
-- Whether a device works, never its keys or its endpoint. A push endpoint is a
-- capability URL: anyone holding it can send to that device.

create policy push_subscriptions_admin_read on push_subscriptions for select
  to fortitude_admin using (true);
grant select (id, user_id, fail_count, last_ok_at) on push_subscriptions to fortitude_admin;

create table service_heartbeats (
  service text primary key,
  beat_at timestamptz not null,
  detail  jsonb not null default '{}'::jsonb
);

comment on table service_heartbeats is
  'Spec 06. One row per service (`engine`, `reconciler`, `feed:<symbol>`, '
  '`worker`, `push`), upserted as it beats. The admin health panel reads the '
  'age; the api checks to_regclass first, so a missing table is not a 500.';

alter table service_heartbeats enable row level security;
alter table service_heartbeats force row level security;

create policy service_heartbeats_system on service_heartbeats for all to fortitude_system
  using (true) with check (true);
create policy service_heartbeats_admin_read on service_heartbeats for select
  to fortitude_admin using (true);

grant select, insert, update on service_heartbeats to fortitude_system;
grant select on service_heartbeats to fortitude_admin;

-- Where the paper venue's own fill, fee or funding figure disagreed with what
-- the venue would have done. Append-only: it is the evidence that paper
-- fidelity is being measured at all, and a fidelity log that can be tidied
-- measures nothing.
create table fidelity_alerts (
  id         bigint generated always as identity primary key,
  ts         timestamptz not null default now(),
  kind       text not null check (kind in ('fill', 'fee', 'funding')),
  symbol     text,
  diff_paise bigint not null,
  detail     text not null default ''
);

comment on table fidelity_alerts is
  'Spec 06. A paper fill, fee or funding figure that differed from what the '
  'venue would have done, in paise. Append-only.';

create trigger fidelity_alerts_no_change
  before update or delete on fidelity_alerts
  for each row execute function app.block_mutation();
create trigger fidelity_alerts_no_truncate
  before truncate on fidelity_alerts
  for each statement execute function app.block_mutation();

alter table fidelity_alerts enable row level security;
alter table fidelity_alerts force row level security;

create policy fidelity_alerts_system on fidelity_alerts for all to fortitude_system
  using (true) with check (true);
create policy fidelity_alerts_admin_read on fidelity_alerts for select
  to fortitude_admin using (true);

grant select, insert on fidelity_alerts to fortitude_system;
grant select on fidelity_alerts to fortitude_admin;

-- ---------------------------------------------------------------------------
-- 8. A closed trade's result in one place (request 8, RECONCILE 6c)
-- ---------------------------------------------------------------------------
--
--   realised_paise   gross result, price move only (0009 already has it)
--   fees_paise, gst_paise, funding_paise   what the trade cost, all positive
--   net = realised_paise - fees_paise - gst_paise - funding_paise
--
-- The three cost columns are `not null default 0` and CHECKed positive, so the
-- net calculation is arithmetic on known numbers rather than a coalesce over
-- nulls - and so a trade closed before Module 2 writes them reads as "no costs
-- recorded" rather than "costs unknown", which is the same thing said in a
-- form the export can print.

alter table positions
  add column if not exists peak_contracts integer,
  add column if not exists exit_price     numeric(38, 18),
  add column if not exists fees_paise     bigint not null default 0 check (fees_paise >= 0),
  add column if not exists gst_paise      bigint not null default 0 check (gst_paise >= 0),
  add column if not exists funding_paise  bigint not null default 0 check (funding_paise >= 0),
  add column if not exists exit_reason    text
    check (exit_reason in ('stop', 'target', 'manual', 'stop_button', 'forced', 'reset'));

comment on column positions.peak_contracts is
  'The largest absolute size this position ever held. The trades export reads '
  'it because `size_contracts` is zero once the position is closed.';

comment on column positions.exit_reason is
  'Why it closed. `forced` is a liquidation (see fills.liquidity = forced, '
  '0022); `reset` is a paper-account reset closing it out, which is not a '
  'trading outcome and is excluded from the bake-off.';
