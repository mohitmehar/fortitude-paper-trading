-- Module 8's request (docs/schema-requests/module-8.md): the composer's draft
-- table, the rupees risked per case, and the `readback` eval suite switched on.
--
-- Four of its items are **not schema changes** and are recorded rather than
-- built:
--
--   * request 3 - `time_window` and `us_session` in `rules_spec.v1`, plus the
--     evaluator and hourly bars behind them. That is `packages/schemas` and
--     Module 7's evaluator, not `db/`. Module 8 already refuses those rules
--     with `TIME_OR_SESSION_NOT_YET` and offers the nearest one it can build,
--     which is the right behaviour until they exist.
--   * request 4's per-case `skipped_signals` needs the lab to return it.
--     `backtest_trades.case_id` - the half that *is* schema - landed in 0026.
--   * request 5 - moving `rule_parse.v1.json` and `rule_readback.v1.json` into
--     `packages/schemas/json/` and regenerating. Not this tree.
--   * request 7's seven event names need nothing: `events.name` is free text
--     with a non-blank CHECK (0012), deliberately, so a new event is not a
--     migration. Request 8's `ai_calls.task` is free text for the same reason,
--     so `rules_parse` needs no widening either.

-- ---------------------------------------------------------------------------
-- 1. rule_drafts (spec 08)
-- ---------------------------------------------------------------------------
--
-- Spec 08 lists it; 0008 did not create it.
--
-- **What is deliberately not stored.** No case labels and no other model
-- reply. Rule 3: nothing the model wrote is stored and fed back into a prompt,
-- and a draft is rebuilt by re-reading `user_words`. The two jsonb columns are
-- the exceptions that prove it - `spec` is the *validated* `rules_spec.v1`,
-- which code produced from his words, and `confirmed_values` holds numbers he
-- confirmed or typed. Both are his decisions, not model text.

create table rule_drafts (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references users (id) on delete cascade,
  -- One composer session. Text rather than uuid because `Composer.session_id`
  -- is a string the api hands in.
  session_id       text not null,

  -- **His typed messages only, in order.** `Composer.user_words`. Never a
  -- model reply - that is the whole point of the column.
  user_words       text[] not null default '{}',

  -- The last validated `rules_spec.v1`, or null before the first good read.
  spec             jsonb,
  status           text not null default 'drafting'
                     check (status in ('drafting', 'confirmed', 'abandoned')),

  -- The 20-turn cap is *not* a CHECK here. It is an (Assumption) in spec 08 and
  -- therefore config, so `>= 0` is the invariant and the cap is the composer's
  -- to enforce - a CHECK at 20 would turn raising it into a migration.
  turns            integer not null default 0 check (turns >= 0),

  -- `Draft.confirmed`: `{"case_1.stop": "2.5"}`. Numbers he confirmed or typed,
  -- so a re-read does not turn them amber again (rule 4).
  confirmed_values jsonb not null default '{}'::jsonb,

  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),

  constraint rule_drafts_confirmed_values_is_an_object
    check (jsonb_typeof(confirmed_values) = 'object'),
  -- A confirmed draft has something to have confirmed.
  constraint rule_drafts_confirmed_has_a_spec
    check (status <> 'confirmed' or spec is not null)
);

create index rule_drafts_session_idx on rule_drafts (user_id, session_id, updated_at desc);

comment on table rule_drafts is
  'Spec 08. One plain-words composer session. `user_words` is his typed '
  'messages only and never a model reply (rule 3); a draft is rebuilt by '
  're-reading them.';

-- ---------------------------------------------------------------------------
-- 2. The rupees risked per case
-- ---------------------------------------------------------------------------
--
-- `rules_spec.v1` has no size field, so the risk per case lives beside the
-- spec. Module 8's request offers two ways and prefers the first - adding
-- `risk_paise` to each case *in the schema* - but `packages/schemas` is not
-- this tree, and a migration cannot be conditional on a schema change landing
-- elsewhere. So the stated fallback is built, which is also exactly what
-- `StrategyVersion.risk_paise` already is.
--
-- `{"case_1": 50000}` - integer paise per case key (rule 1 / R10). jsonb and
-- not a child table because nothing queries inside it: the lab reads the whole
-- map to size each case, and the hash covers it whole.
--
-- **Named `risk_per_case`, not `risk_paise`.** The request and
-- `StrategyVersion.risk_paise` both use the second name, but the `*_paise`
-- suffix is reserved: the convention is that such a column is a `BIGINT`, the
-- Python side keys on it to round-trip through `Paise = NewType('Paise', int)`,
-- and `db/tests/test_schema_invariants.py::test_every_paise_column_is_a_bigint`
-- enforces it from the catalogue. A jsonb map called `risk_paise` would be the
-- first column in the schema to claim that suffix and not honour it, which is
-- how a convention stops being one. The values inside it are still integer
-- paise, and the comment says so.

alter table strategy_versions
  add column risk_per_case jsonb not null default '{}'::jsonb;

alter table strategy_versions
  add constraint strategy_versions_risk_per_case_is_an_object
    check (jsonb_typeof(risk_per_case) = 'object');

comment on column strategy_versions.risk_per_case is
  'StrategyVersion.risk_paise: {"case_1": 50000} - the rupees risked per case '
  'as **integer paise** values, keyed by case. Not named *_paise because that '
  'suffix means a BIGINT column (see test_every_paise_column_is_a_bigint). '
  'Module 8''s strategy_hash covers this map as well as the spec, which is '
  'why a change here is a new version and not an edit.';

-- `spec_hash`, clarified rather than duplicated. There are two hashes in play
-- and the request is explicit that they are not the same:
--
--   * the lab's `spec_hash(spec)`, which lives on `backtests.spec_hash` (0026);
--   * Module 8's `fortitude_rules.versions.strategy_hash` - sha256 of the spec
--     without `version`, plus the risk map above.
--
-- This column holds the second, as `bytea` (`bytes.fromhex`). It is the one a
-- run records, because it is the one that changes when the risk map changes -
-- and a version whose risk moved is a different strategy even though its rules
-- read the same.
comment on column strategy_versions.spec_hash is
  'sha256 of what this version actually is. For a rules-origin version that is '
  'fortitude_rules.versions.strategy_hash: the spec without `version`, plus '
  'risk_per_case. Not the lab''s spec_hash(spec), which is backtests.spec_hash.';

-- `assumptions_confirmed` stays a boolean, which the request allows: a version
-- cannot be made with an amber value left, so it is always true, and the list
-- of confirmed paths is carried by `readback`. Changing the column to jsonb
-- would move the same information into a second place.

-- ---------------------------------------------------------------------------
-- Rule 7: forced RLS and a policy on rule_drafts
-- ---------------------------------------------------------------------------
--
-- 0013's user-scoped pattern, minus the retired signer role. UPDATE because a
-- composer session is edited turn by turn - it is a draft, and the one table
-- here where mutation is the point.

alter table rule_drafts enable row level security;
alter table rule_drafts force row level security;

create policy rule_drafts_owner on rule_drafts for all
  to fortitude_app
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());
create policy rule_drafts_system on rule_drafts for all to fortitude_system
  using (true) with check (true);

grant select, insert, update on rule_drafts to fortitude_app, fortitude_system;

-- `fortitude_agent` gets nothing. His half-finished words to the composer are
-- not an input to a thesis agent run.

-- ---------------------------------------------------------------------------
-- 6. eval_suites: readback goes active
-- ---------------------------------------------------------------------------
--
-- 0014 seeded it at 0.95, inactive, because a suite with no cases is skipped
-- with a reason rather than passing. `evals/suites/readback/cases.jsonl` has
-- the 50 cases now, so the suite is switched on. (The `eval_cases` loader is
-- still to be written - request 6 - which is a worker job, not a migration.)

set local role fortitude_system;

update eval_suites set active = true where suite = 'readback';

reset role;
