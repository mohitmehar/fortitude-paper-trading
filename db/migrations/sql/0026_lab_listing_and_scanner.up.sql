-- Module 7's request (docs/schema-requests/module-7.md): the listing state the
-- marketplace lifecycle runs on, the columns the lab records for
-- reproducibility, and the scanner's evidence tables.
--
-- Module 7 also asked for `orderbook_snapshots`, which 0019 already added -
-- Module 2 asked for the same table. Skipped, not written twice.
--
-- Request 6 ("register job kinds `market_scan` and `idea_scout`") is **not a
-- schema change**: `jobs.kind` is deliberately free text (0012 - a CHECK there
-- would turn a new job kind into a migration), and registering the handlers is
-- `fortitude_worker`'s queue loop. RECONCILE item 6b is where it belongs.
--
-- Request 7 (`strategy_spec.v1.json` still describing the pre-pivot
-- vocabulary) is in `packages/schemas`, which is not this revision's tree.

-- ---------------------------------------------------------------------------
-- 1. strategy_catalogue: the listing state
-- ---------------------------------------------------------------------------

alter table strategy_catalogue
  -- `lifecycle.Status`. `candidate` is the default because a row that appears
  -- with no lifecycle behind it must not be offered to anyone.
  add column status text not null default 'candidate'
    check (status in ('candidate', 'paper', 'listed', 'watch', 'retired')),

  -- Spec L2. The switch-on endpoint, the run-creation check and the
  -- signal-to-card builder all read this, so `not_run` has to mean "no" rather
  -- than "unknown".
  add column gate_status text not null default 'not_run'
    check (gate_status in ('not_run', 'passed', 'did_not_pass', 'stale')),
  add column gate_checked_at timestamptz,
  -- The stored `GateResult`: tests, reasons, robustness lines, seed,
  -- thresholds, spec hash, data hash, engine version, computed_at.
  add column gate_result jsonb,

  -- D5: "Paper, day N of 14" counts from here.
  add column paper_started_at timestamptz,
  add column listed_at timestamptz,

  -- "Replicates: ..." on the card. Where the idea came from, which is a thing
  -- he is entitled to be told.
  add column source_url text,
  add column source_idea text;

-- Spec L2's "API refuses; DB check". A listed strategy whose gate did not pass
-- is the one state that must be unreachable: everything downstream - the menu,
-- the switch-on, the signal-to-card builder - treats `listed` as "this was
-- measured".
alter table strategy_catalogue
  add constraint strategy_catalogue_listed_needs_a_passed_gate check (
    status <> 'listed' or gate_status = 'passed'
  );

-- A gate verdict without the time it was taken cannot expire, and the 35-day
-- staleness rule is the only thing that stops last quarter's pass standing
-- for ever.
alter table strategy_catalogue
  add constraint strategy_catalogue_gate_verdict_has_a_time check (
    gate_status = 'not_run' or gate_checked_at is not null
  );

-- `published` (0008) and `status` are two columns for one fact, and the whole
-- reason this revision exists is seams that were never introduced. Rather than
-- leave them to drift, they are tied: `published` can only be true of a listed
-- strategy. Module 7's lifecycle writes `status`; a code path that sets
-- `published` and forgets `status` now fails instead of quietly offering an
-- ungated strategy.
alter table strategy_catalogue
  add constraint strategy_catalogue_published_is_listed check (
    not published or status = 'listed'
  );

comment on column strategy_catalogue.status is
  'lifecycle.Status. Traders see paper, listed and watch only - enforced by '
  'the restrictive policy below, not by a WHERE clause. D5 adds Paper to the '
  'spec''s Listed + Watch.';

-- **A restrictive policy, not a replacement of `strategy_catalogue_read`.**
-- Same reasoning as 0025's `news_items_clean_only`: a restrictive policy can
-- only narrow, and 0018's downgrade rebuilds every `*_read` policy from the
-- catalogue and asserts it restored exactly 51.
create policy strategy_catalogue_visible_only on strategy_catalogue
  as restrictive for select to fortitude_app, fortitude_agent
  using (status in ('paper', 'listed', 'watch'));

comment on policy strategy_catalogue_visible_only on strategy_catalogue is
  'D5/spec L2. A candidate or retired strategy is not readable by the app or '
  'agent roles at all. fortitude_admin sees every row: deciding what to list '
  'is the desk''s job.';

-- ---------------------------------------------------------------------------
-- 2. strategy_listing_events (append-only, admin)
-- ---------------------------------------------------------------------------
--
-- Mirrors `lifecycle.StatusChange`. Append-only by trigger: it is the record
-- of why a strategy was listed or pulled, and a listing history that can be
-- rewritten is the one a disappointed trader would be right not to believe.

create table strategy_listing_events (
  id          bigint generated always as identity primary key,
  slug        text not null,
  version     integer not null check (version >= 1),

  from_status  text not null check (
                 from_status in ('candidate', 'paper', 'listed', 'watch', 'retired')
               ),
  to_status    text not null check (
                 to_status in ('candidate', 'paper', 'listed', 'watch', 'retired')
               ),
  -- Not blank, as the request asks. A status change with no reason is the one
  -- row nobody can explain later.
  reason       text not null check (length(btrim(reason)) > 0),
  -- `StatusChange.actor` is a string: an admin's id, or the name of the job
  -- that moved it.
  actor        text not null check (length(btrim(actor)) > 0),
  at           timestamptz not null default now(),

  constraint strategy_listing_events_something_changed check (from_status <> to_status)
);

create index strategy_listing_events_slug_idx
  on strategy_listing_events (slug, version, at desc);

comment on table strategy_listing_events is
  'Spec L2. Every listing status change, with the reason and who made it. '
  'Append-only.';

create trigger strategy_listing_events_no_change
  before update or delete on strategy_listing_events
  for each row execute function app.block_mutation();
create trigger strategy_listing_events_no_truncate
  before truncate on strategy_listing_events
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- 3. strategy_run_updates
-- ---------------------------------------------------------------------------
--
-- A row exists only once he has confirmed, which is why `confirmed_at` is NOT
-- NULL and `applied_at` is not: `lifecycle.confirm_update` records the
-- confirmation and changes nothing, and `apply_update` swaps the version only
-- while the strategy is flat.
--
-- `user_id` is denormalised from `strategy_runs` so RLS can scope this table on
-- its own, the way `strategy_versions` does (0008).

create table strategy_run_updates (
  id           bigint generated always as identity primary key,
  run_id       uuid not null references strategy_runs (id) on delete cascade,
  user_id      uuid not null references users (id) on delete cascade,

  from_version integer not null check (from_version >= 1),
  to_version   integer not null check (to_version >= 1),
  -- The limits he confirmed with the update. `limits_not_looser` is checked in
  -- code, because "not looser" is a comparison between two rows and not
  -- something a CHECK on one of them can see.
  limits       jsonb not null default '{}'::jsonb,

  confirmed_at timestamptz not null,
  applied_at   timestamptz,

  constraint strategy_run_updates_moves_forward check (to_version > from_version),
  constraint strategy_run_updates_applied_after_confirmed
    check (applied_at is null or applied_at >= confirmed_at)
);

create index strategy_run_updates_pending_idx
  on strategy_run_updates (run_id) where applied_at is null;

comment on table strategy_run_updates is
  'A confirmed version update for a running strategy. strategy_runs.version '
  'may change only when one of these is applied while the run is flat '
  '(lifecycle.confirm_update / apply_update).';

-- ---------------------------------------------------------------------------
-- 4. The columns the lab records
-- ---------------------------------------------------------------------------
--
-- L3: a result card without the inputs that produced it is an anecdote.
-- `backtests.robustness` already holds the `GateResult` JSON as it is, so it
-- is not touched.

alter table backtests
  add column data_hash text,
  add column indicator_version text,
  add column skipped_signals integer check (skipped_signals >= 0),
  -- The spec hash *the lab* computed (`spec_hash(spec)`), which is not Module
  -- 8's `strategy_hash`; that one lives on strategy_versions (0027).
  add column spec_hash bytea,
  add column seed integer;

comment on column backtests.spec_hash is
  'The lab''s own sha256 of the spec it ran. Deliberately distinct from '
  'strategy_versions.spec_hash (same value, different owner) and from '
  'Module 8''s strategy_hash, which also covers the per-case risk map.';

alter table backtest_trades
  -- What `fortitude_rules.backtest` splits a per-case report on.
  add column case_id text,
  -- Whole contracts. `size` stays numeric(38,18) because 0008 made it so and
  -- the lab writes both; this is the integer the card shows.
  add column contracts integer check (contracts > 0),
  -- Rule 2's ceiling applies in a backtest too: a strategy that only works at
  -- 8x is not a strategy this product can run.
  add column leverage integer check (leverage >= 1 and leverage <= 5),

  add column gst_usd numeric(38, 18) not null default 0,
  add column slippage_usd numeric(38, 18) not null default 0,

  -- The rupee halves, integer paise, all positive costs.
  add column fees_paise bigint not null default 0 check (fees_paise >= 0),
  add column gst_paise bigint not null default 0 check (gst_paise >= 0),
  add column funding_paise bigint not null default 0 check (funding_paise >= 0),
  add column slippage_paise bigint not null default 0 check (slippage_paise >= 0),
  -- The worst the trade was ever down, in paise. Negative or zero.
  add column worst_paise bigint check (worst_paise <= 0),

  add column exit_reason text check (
    exit_reason in ('stop', 'target', 'time', 'signal', 'forced', 'end_of_data')
  ),
  -- True when funding was estimated rather than read from a recorded rate,
  -- which is the difference between a backtest that priced the real cost of
  -- holding and one that guessed it.
  add column funding_estimated boolean not null default false;

comment on column backtest_trades.worst_paise is
  'The deepest unrealised loss during the trade, in paise, zero or negative. '
  'L4 shows it because a trade that ended +1,000 after being -8,000 is not '
  'the same trade as one that went straight up.';

-- ---------------------------------------------------------------------------
-- 5. The scanner's evidence (new tables, admin only)
-- ---------------------------------------------------------------------------
--
-- Read by the desk, not by traders: these are unverified figures scraped from
-- public endpoints, and showing one to a trader would make it look like ours.

create table market_observations (
  id         bigint generated always as identity primary key,
  venue      text not null,
  symbol     text not null,
  metric     text not null,
  value      numeric(38, 18) not null,
  unit       text not null,
  -- Where it came from, so a figure can be checked rather than trusted.
  source_url text not null,
  fetched_at timestamptz not null default now(),
  -- The venue's own timestamp where it publishes one. Null means we only know
  -- when we fetched it, which is a weaker claim and is stored as one.
  venue_time timestamptz,
  -- True when we computed it from other figures rather than reading it.
  derived    boolean not null default false
);

create index market_observations_lookup_idx
  on market_observations (venue, symbol, metric, fetched_at desc);

comment on table market_observations is
  'Spec L5. The daily scan''s raw figures, kept 90 days (Assumption: '
  'MARKET_OBSERVATION_RETENTION_DAYS, config). Admin only - an unverified '
  'third-party figure on a trader''s screen would read as ours.';

create table strategy_ideas (
  id          bigint generated always as identity primary key,
  source_name text not null,
  source_url  text not null,
  title       text not null,
  one_liner   text not null default '',
  -- Rule 10. `unknown` until someone checks, and nothing may be ported from an
  -- idea whose licence is unknown.
  licence     text not null default 'unknown',
  state       text not null default 'scouted'
                check (state in ('scouted', 'reading', 'rejected', 'candidate')),
  found_on    timestamptz not null default now(),

  unique (source_url)
);

comment on table strategy_ideas is
  'Spec L5. Ideas the weekly scout found. There is deliberately **no** column '
  'for code or rules: rule 10 says GPL and unlicensed code is ideas only, and '
  'a table that could hold the code is a table that eventually does.';

-- ---------------------------------------------------------------------------
-- Rule 7: forced RLS and a policy on every new table
-- ---------------------------------------------------------------------------

-- strategy_run_updates is user data: 0013's scoped pattern, minus the retired
-- signer role. UPDATE for fortitude_app because `apply_update` stamps
-- `applied_at` on the row it already confirmed.
alter table strategy_run_updates enable row level security;
alter table strategy_run_updates force row level security;
create policy strategy_run_updates_owner on strategy_run_updates for all
  to fortitude_app
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());
create policy strategy_run_updates_system on strategy_run_updates for all to fortitude_system
  using (true) with check (true);
grant select, insert, update on strategy_run_updates to fortitude_app, fortitude_system;

-- The three desk tables: fortitude_system writes, fortitude_admin reads.
-- `strategy_listing_events` gets no UPDATE for anyone - the triggers above
-- refuse it, and a grant only a trigger stops invites the question of why it
-- is there. The other two are scan output, which gets corrected and swept.
do $$
declare
  t text;
begin
  foreach t in array array[
    'strategy_listing_events', 'market_observations', 'strategy_ideas'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);

    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$,
      t || '_system', t);
    execute format(
      $p$create policy %I on %I for select to fortitude_admin using (true)$p$,
      t || '_admin_read', t);

    execute format('grant select, insert on %I to fortitude_system', t);
    execute format('grant select on %I to fortitude_admin', t);
  end loop;

  execute 'grant update, delete on market_observations to fortitude_system';
  execute 'grant update on strategy_ideas to fortitude_system';
end
$$;

-- The admin also writes a listing decision and an idea's state, through the
-- admin screens rather than through a job.
create policy strategy_listing_events_admin_write on strategy_listing_events
  for insert to fortitude_admin with check (true);
grant insert on strategy_listing_events to fortitude_admin;

create policy strategy_ideas_admin_write on strategy_ideas for update to fortitude_admin
  using (true) with check (true);
grant update (state, licence, one_liner) on strategy_ideas to fortitude_admin;
