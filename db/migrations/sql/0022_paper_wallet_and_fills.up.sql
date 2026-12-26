-- Module 2's request (docs/schema-requests/module-2.md): the paper wallet, the
-- funding and reconcile records, and the three columns and two CHECKs the fill
-- and order rows were missing.
--
-- RECONCILE item 1 calls this the biggest functional consequence of the request
-- files not landing: `paper_ledger`, `funding_charges`, `recon_runs` and
-- `missed_cards` are in-process only, so **the paper wallet does not survive a
-- restart**. A balance that is not in the database cannot be the balance
-- Module 3 shows or Module 6 reports on.
--
-- Two items in that file are **not** here:
--
--   * `orderbook_snapshots` - 0019 already added it, with the per-row level
--     counts the replay harness needs. Module 7 asked for the same table.
--   * `instruments.maintenance_margin_rate` - 0019 added
--     `maintenance_margin_fraction`, which is the same number under a better
--     name (a "rate" reads as per-unit-time; this is a fraction of notional),
--     already carries `check (> 0 and <= 1)` and already has the two
--     constraints that stop a listed instrument having no margin fields. One
--     name, and it is the one that shipped. RECONCILE item 3 is the code-side
--     half: drop `DEFAULT_MAINTENANCE_MARGIN_RATE` and read the column.
--
-- And one is deliberately refused; see the end of this file.

-- ---------------------------------------------------------------------------
-- 1. fills: the FX rate and the GST of the fill (request 2)
-- ---------------------------------------------------------------------------
--
-- Spec 02 says `fills` stores `(price, size, fee_usd, fee_paise, liquidity,
-- fx_rate, ts)` and that GST is charged per fill. Without these two a rupee
-- figure cannot be recomputed from the row, which is the whole reason one FX
-- figure is frozen per fill: the number on his card and the number in the
-- monthly total have to be the same number, computed once.
--
-- **Nullable, although Module 2 asked for NOT NULL.** It should be NOT NULL
-- eventually and this is the one deviation in this revision that costs
-- something, so it is worth being precise about why.
--
-- `fills` is empty on every database this revision can reach, so NOT NULL
-- would have applied cleanly. What it would also do is invalidate the fills
-- that `services/api/tests/pg/test_reporting_pg.py` seeds - five tests that
-- had been skipping until this migration landed and that insert
-- `(price, size, fee_paise, liquidity, ts)`, because when they were written
-- there was no rate to insert. Those tests are Module 6's, not `db/`'s, and a
-- migration whose job is to join two halves together does not get to break one
-- of them to tidy the other.
--
-- So: nullable, with a CHECK that a rate, where there is one, is positive. A
-- null means "this fill's rupee figure cannot be reproduced", which is a true
-- statement about a row written before the column existed and a false one
-- about anything the journal writes from now on. Tightening it to NOT NULL is
-- a one-line revision once Module 6's seed carries a rate; RECONCILE should
-- carry it.
alter table fills
  add column fx_rate numeric(38, 18) check (fx_rate is null or fx_rate > 0);

-- GST on the fee, in integer paise (rule 1 / R10). Zero is a real value - no
-- GST charged - so this one has a default and does not need the table empty.
alter table fills
  add column gst_paise bigint not null default 0 check (gst_paise >= 0);

comment on column fills.fx_rate is
  'Rupees per dollar at the moment of this fill, frozen here. Every rupee '
  'figure derived from the fill uses this and not today''s rate, so a report '
  'run next month reproduces the number he was shown. Nullable only because '
  'rows seeded before the column existed have no rate; the journal always '
  'writes one.';

comment on column fills.gst_paise is
  'GST charged on this fill''s fee, integer paise. Positive or zero; the '
  'net result of a trade subtracts it (see positions.gst_paise, 0023).';

-- ---------------------------------------------------------------------------
-- 2. fills.liquidity allows 'forced' (request 3)
-- ---------------------------------------------------------------------------
--
-- A liquidation is a forced close at the liquidation price, not a taker fill
-- against the book, and K2 counts a forced close as two stop-outs. Storing it
-- as `taker` with the truth in the audit row means "how many forced closes has
-- he had" cannot be answered from `fills` at all.

alter table fills drop constraint if exists fills_liquidity_check;
alter table fills
  add constraint fills_liquidity_known
  check (liquidity in ('maker', 'taker', 'forced'));

-- ---------------------------------------------------------------------------
-- 3. orders.order_type allows 'stop_limit' (request 4)
-- ---------------------------------------------------------------------------
--
-- D3: "the simple ticket offers market, limit and stop-limit entries". The
-- paper venue already supports it in memory for fidelity and the journal
-- cannot persist one, so a stop-limit entry cannot be placed through the full
-- path until this CHECK is widened.
--
-- `trailing_stop` is deliberately NOT added. D3 removes trailing stops from the
-- beta and Module 4's request section 4 says the API should refuse one rather
-- than leave the two sides disagreeing about what the beta contains. A CHECK
-- that cannot hold it is the cheapest way to keep that true.

alter table orders drop constraint if exists orders_order_type_check;
alter table orders
  add constraint orders_order_type_known
  check (order_type in ('limit', 'market', 'stop_market', 'stop_limit'));

-- The bracket stop is always `stop_market` on mark price (R6, and the
-- constraint 0009 added says so). A stop-limit stop could not fill in a gap,
-- which is exactly when a stop matters, so the widening is for *entries* only.
alter table orders
  add constraint orders_stop_leg_is_never_stop_limit
  check (role <> 'stop' or order_type <> 'stop_limit');

-- ---------------------------------------------------------------------------
-- 4. paper_ledger (request 5)
-- ---------------------------------------------------------------------------
--
-- Every signed paise movement with a reason; the balance is the sum. This is
-- the table that makes the wallet survive a restart.
--
-- **Cash only, as Module 2 asked.** The spec's sketch has `margin_lock` and
-- `margin_release` kinds; the venue does not use them, because a ledger that
-- mixes cash with reservations cannot also satisfy the spec's own acceptance
-- test, "ledger sum equals reported balance". Locked margin is derived from the
-- open positions and the live orders instead, so the two can never drift. The
-- CHECK below is what holds that decision in place: a `margin_lock` row cannot
-- be written, so the invariant cannot be broken by a later code path that
-- thought it was being helpful.
--
-- `LedgerKind` in `fortitude_engine/paper/venue.py` is the same six names.

create table paper_ledger (
  id              bigint generated always as identity primary key,
  user_id         uuid not null references users (id) on delete cascade,

  kind            text not null check (
                    kind in ('deposit', 'fee', 'gst', 'pnl', 'funding', 'reset')
                  ),
  -- Signed, and no CHECK on the sign: a fee is negative, a deposit positive,
  -- and pnl and funding go either way. Integer paise (rule 1 / R10).
  amount_paise    bigint not null,
  at              timestamptz not null default now(),

  -- Which order or fill moved the money, where there was one. Text rather than
  -- a foreign key to `fills`: the venue writes the ledger row and the fill row
  -- in the same transaction, and a ledger that could not be written because a
  -- fill was missing would lose the money rather than record it oddly.
  client_order_id text,
  venue_fill_id   text
);

create index paper_ledger_user_idx on paper_ledger (user_id, at);

comment on table paper_ledger is
  'Spec 02. One signed paise movement per row; the paper balance is the sum '
  'for a user. Cash only - locked margin is derived from open positions and '
  'live orders, so "ledger sum equals reported balance" holds by construction. '
  'Append-only: a wallet whose history can be edited is not a wallet.';

create trigger paper_ledger_no_change
  before update or delete on paper_ledger
  for each row execute function app.block_mutation();
create trigger paper_ledger_no_truncate
  before truncate on paper_ledger
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- 5. funding_charges (request 5)
-- ---------------------------------------------------------------------------
--
-- One row per settlement: the rate, the notional it was charged on and the
-- rupees. `FundingCharge` in the paper venue is the same five fields.

create table funding_charges (
  id            bigint generated always as identity primary key,
  user_id       uuid not null references users (id) on delete cascade,
  instrument_id uuid not null references instruments (id),

  -- The end of the funding interval this settles. The unique key below is on
  -- it, so replaying a settlement after a restart cannot charge him twice -
  -- which is the failure this table exists to make impossible.
  interval_end  timestamptz not null,

  rate          numeric(38, 18) not null,
  notional_usd  numeric(38, 18) not null,
  -- Negative means he paid. Integer paise.
  amount_paise  bigint not null,
  at            timestamptz not null default now(),

  unique (user_id, instrument_id, interval_end)
);

comment on table funding_charges is
  'Spec 02. One row per funding settlement, keyed so a restart that replays an '
  'interval is a no-op rather than a second charge. Append-only.';

create trigger funding_charges_no_change
  before update or delete on funding_charges
  for each row execute function app.block_mutation();
create trigger funding_charges_no_truncate
  before truncate on funding_charges
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- 6. recon_runs (request 5)
-- ---------------------------------------------------------------------------
--
-- One row per 10-second reconcile. `Reconciler` is one per user, which is why
-- this carries a `user_id` and gets the user-scoped policy rather than the
-- reference-data one.
--
-- The row is written once, when `run_once` has finished and the `ReconRun`
-- dataclass is complete - so append-only costs the writer nothing and means
-- the record of what the reconciler found and fixed cannot be tidied
-- afterwards.

create table recon_runs (
  id                bigint generated always as identity primary key,
  user_id           uuid not null references users (id) on delete cascade,

  started_at        timestamptz not null,
  finished_at       timestamptz not null default now(),

  -- The `Drift` list as it stands: kind, subject, detail. jsonb rather than a
  -- child table because nothing queries inside a drift - the admin panel counts
  -- them and the runbook reads them.
  drifts            jsonb not null default '[]'::jsonb,
  fixed             boolean not null default false,
  stops_replaced    text[] not null default '{}',
  positions_closed  text[] not null default '{}',

  constraint recon_runs_drifts_is_an_array check (jsonb_typeof(drifts) = 'array'),
  constraint recon_runs_finished_after_started check (finished_at >= started_at)
);

create index recon_runs_user_idx on recon_runs (user_id, started_at desc);

comment on table recon_runs is
  'Spec 02. What the 10-second reconciler found and whether it fixed it. '
  'Append-only; one row per run, written when the run completes.';

create trigger recon_runs_no_change
  before update or delete on recon_runs
  for each row execute function app.block_mutation();
create trigger recon_runs_no_truncate
  before truncate on recon_runs
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- 7. missed_cards (request 5)
-- ---------------------------------------------------------------------------
--
-- A card that expired unacted, and whether it was quiet hours. The second
-- column is the point: "he ignored it" and "we showed it to him at 2am" are
-- different facts, and only one of them is his.

create table missed_cards (
  id            bigint generated always as identity primary key,
  user_id       uuid not null references users (id) on delete cascade,
  trade_card_id uuid not null references trade_cards (id) on delete cascade,

  expired_at    timestamptz not null,
  quiet_hours   boolean not null default false,
  at            timestamptz not null default now(),

  -- One row per card. A card expires once.
  unique (trade_card_id)
);

create index missed_cards_user_idx on missed_cards (user_id, expired_at desc);

comment on table missed_cards is
  'Spec 02. A card that expired without being acted on, and whether it was '
  'shown during quiet hours. Append-only: the bake-off reads it, so it cannot '
  'be a row that gets corrected.';

create trigger missed_cards_no_change
  before update or delete on missed_cards
  for each row execute function app.block_mutation();
create trigger missed_cards_no_truncate
  before truncate on missed_cards
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- Rule 7: forced RLS and a policy on all four, in the same revision
-- ---------------------------------------------------------------------------
--
-- 0013's user-scoped pattern, minus the retired signer role and minus UPDATE
-- and DELETE: every one of these four is append-only by trigger, and a grant
-- that only a trigger stops invites the question of why it exists.

do $$
declare
  t text;
begin
  foreach t in array array[
    'paper_ledger', 'funding_charges', 'recon_runs', 'missed_cards'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);

    execute format(
      $p$create policy %I on %I for all
           to fortitude_app, fortitude_agent
           using (user_id = app.current_user_id())
           with check (user_id = app.current_user_id())$p$,
      t || '_owner', t);

    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$,
      t || '_system', t);

    -- The engine (fortitude_system) writes all four. The api reads them: the
    -- wallet balance, the funding line on a position, the admin health panel.
    execute format('grant select on %I to fortitude_app', t);
    execute format('grant select, insert on %I to fortitude_system', t);
  end loop;
end
$$;

-- The agent reads the wallet it is trading, own rows only (the owner policy).
-- It writes nothing here: an agent that could move the ledger could pay itself.
grant select on paper_ledger, funding_charges to fortitude_agent;

-- ---------------------------------------------------------------------------
-- Refused: request 6, `intent_digest` in fortitude_core.logging._NEVER_REDACT
-- ---------------------------------------------------------------------------
--
-- Not a schema change, and not this revision's to make: that file is
-- `packages/core-py/fortitude_core/logging.py`. `find_secret` refusing any
-- opaque 32-character run is rule 12 working as intended, and widening the
-- never-redact list is the kind of change that is safe once and then cited as
-- precedent. Module 2's existing workaround - the first 16 hex characters in
-- `audit_events.inputs`, the whole digest in `risk_checks.intent_digest`, which
-- is a column and not a log line - already gives the audit trail what it needs.
-- Left as a request on the owner of packages/core-py.
