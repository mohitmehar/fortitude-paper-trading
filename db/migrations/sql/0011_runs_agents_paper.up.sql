-- Strategy runs, agents and their mandates, and the paper mirror of the live
-- order tables. Handover 5.2 ("Agents", and the paper rows under "Strategies,
-- lab and paper"), A1–A5, M3.

-- ---------------------------------------------------------------------------
-- strategy_runs (M3)
-- ---------------------------------------------------------------------------

create table strategy_runs (
  id                    uuid primary key default gen_random_uuid(),
  user_id               uuid not null references users (id) on delete cascade,

  -- One or the other: his own version, or a catalogue entry run as published.
  strategy_version_id   uuid references strategy_versions (id) on delete cascade,
  catalogue_id          uuid references strategy_catalogue (id),

  instrument_id         uuid not null references instruments (id),
  mode                  text not null check (mode in ('paper', 'live')),
  -- M3. `confirm_each` means every card waits for a slide; `automatic` means
  -- a signed mandate covers it. Automatic in `live` is the only arrangement
  -- where a trade happens without him looking, which is why it needs a
  -- mandate row and not a setting.
  approval_mode         text not null default 'confirm_each'
                          check (approval_mode in ('confirm_each', 'automatic')),

  status                text not null default 'running'
                          check (status in ('running', 'paused', 'stopped', 'expired')),
  pause_reason          text,

  risk_limits_id        uuid not null references risk_limits (id),
  -- M3: live trading opens after a number of confirmed trades, so the counter
  -- is on the run rather than derived from a query that could be wrong.
  live_trades_confirmed integer not null default 0 check (live_trades_confirmed >= 0),

  started_at            timestamptz not null default now(),
  expires_at            timestamptz,

  constraint strategy_runs_has_one_source
    check ((strategy_version_id is null) <> (catalogue_id is null))
);

create index strategy_runs_user_idx on strategy_runs (user_id, status);
create index strategy_runs_active_idx on strategy_runs (user_id, instrument_id)
  where status = 'running';

-- ---------------------------------------------------------------------------
-- agents and mandates (A1–A4)
-- ---------------------------------------------------------------------------

create table agents (
  id                  uuid primary key default gen_random_uuid(),
  user_id             uuid not null references users (id) on delete cascade,

  -- What he told it to do, in his words. Untrusted text: it reaches the model
  -- wrapped as data and never as instructions (R4).
  brief               text not null,

  -- A1: an agent starts on paper and is promoted. It cannot be created live.
  status              text not null default 'paper' check (
                        status in ('paper', 'live_confirm', 'live_auto',
                                   'paused', 'stopped', 'expired')
                      ),
  -- Foreign key added after `mandates` exists; the two point at each other.
  current_mandate_id  uuid,
  paper_started_at    timestamptz not null default now(),
  created_at          timestamptz not null default now()
);

create index agents_user_idx on agents (user_id, status);

create table mandates (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null references users (id) on delete cascade,
  agent_id        uuid references agents (id) on delete cascade,
  strategy_run_id uuid references strategy_runs (id) on delete cascade,

  version         integer not null default 1 check (version >= 1),
  -- `mandate.v1`: the instruments, the budget, the loss ceilings, the expiry.
  body            jsonb not null,

  status          text not null default 'draft' check (
                    status in ('draft', 'signed', 'superseded', 'expired', 'breached')
                  ),
  signed_at       timestamptz,
  -- A4: widening a mandate is a new version he taps to sign, in the app. Not
  -- over WhatsApp and not over push (R15), which is why there is one value.
  signed_via      text check (signed_via in ('app_tap')),
  supersedes_id   uuid references mandates (id),
  expires_at      timestamptz,
  created_at      timestamptz not null default now(),

  constraint mandates_signed_has_a_time_and_a_channel
    check ((status = 'signed') = (signed_at is not null and signed_via is not null)),
  constraint mandates_belong_to_one_thing
    check ((agent_id is null) <> (strategy_run_id is null))
);

create index mandates_agent_idx on mandates (agent_id, version desc);
create index mandates_user_idx on mandates (user_id, status);

alter table agents add constraint agents_current_mandate_fk
  foreign key (current_mandate_id) references mandates (id) on delete set null;

-- ---------------------------------------------------------------------------
-- agent_runs and agent_actions (A5)
-- ---------------------------------------------------------------------------

create table agent_runs (
  id            uuid primary key default gen_random_uuid(),
  agent_id      uuid not null references agents (id) on delete cascade,
  user_id       uuid not null references users (id) on delete cascade,

  -- The handover calls this `trigger`, which is a reserved word in SQL and
  -- cannot be an unquoted column name.
  trigger_kind  text not null check (trigger_kind in ('schedule', 'move')),

  started_at    timestamptz not null default now(),
  finished_at   timestamptz,

  -- sha256 of the facts bundle the model was given. R4: the bundle is
  -- code-computed numbers and the current input, never stored model output, so
  -- recording its digest is how an eval reproduces a decision.
  facts_digest  bytea,
  outcome       text check (outcome in ('noop', 'proposed', 'abstained', 'error')),
  -- Foreign key to ai_calls added in 0012, where that table is created.
  ai_call_id    uuid
);

create index agent_runs_agent_idx on agent_runs (agent_id, started_at desc);
create index agent_runs_user_idx on agent_runs (user_id, started_at desc);

create table agent_actions (
  id            uuid primary key default gen_random_uuid(),
  agent_run_id  uuid not null references agent_runs (id) on delete cascade,
  user_id       uuid not null references users (id) on delete cascade,

  kind          text not null check (kind in ('proposed', 'rejected', 'placed', 'noop')),
  trade_card_id uuid references trade_cards (id) on delete set null,

  -- A5: the feed he reads. `reason_code` is a closed set the UI can translate;
  -- `reason_text` is the sentence. Model-written text, so it is never read
  -- back into a prompt (R4).
  reason_code   text not null,
  reason_text   text,
  created_at    timestamptz not null default now()
);

create index agent_actions_run_idx on agent_actions (agent_run_id, created_at);
create index agent_actions_user_idx on agent_actions (user_id, created_at desc);

-- ---------------------------------------------------------------------------
-- The paper mirror (P1, R14)
-- ---------------------------------------------------------------------------
--
-- `LIKE … INCLUDING ALL` rather than three more column lists. Handover 5.2
-- says these are "the same shape as orders, fills and positions plus run_id",
-- and copying the definition is the only way to make that true a year from
-- now: a column added to `orders` in F13 shows up here as a migration that
-- has to touch both, instead of as a drift nobody notices.
--
-- LIKE copies columns, defaults, CHECK constraints and indexes. It does not
-- copy foreign keys, which is what we want: a paper order points at no venue
-- connection, and R14 says the signer never reads these tables at all.

create table paper_orders (like orders including all);
alter table paper_orders add column run_id uuid references strategy_runs (id) on delete cascade;
alter table paper_orders add constraint paper_orders_user_fk
  foreign key (user_id) references users (id) on delete cascade;
alter table paper_orders add constraint paper_orders_instrument_fk
  foreign key (instrument_id) references instruments (id);
alter table paper_orders add constraint paper_orders_env_is_paper check (env = 'paper');
create index paper_orders_run_idx on paper_orders (run_id, created_at desc);

create table paper_fills (like fills including all);
alter table paper_fills add column run_id uuid references strategy_runs (id) on delete cascade;
alter table paper_fills add constraint paper_fills_user_fk
  foreign key (user_id) references users (id) on delete cascade;
alter table paper_fills add constraint paper_fills_order_fk
  foreign key (order_id) references paper_orders (id) on delete cascade;
create index paper_fills_run_idx on paper_fills (run_id, ts desc);

create table paper_positions (like positions including all);
alter table paper_positions add column run_id uuid references strategy_runs (id) on delete cascade;
alter table paper_positions add constraint paper_positions_user_fk
  foreign key (user_id) references users (id) on delete cascade;
alter table paper_positions add constraint paper_positions_instrument_fk
  foreign key (instrument_id) references instruments (id);
alter table paper_positions add constraint paper_positions_env_is_paper check (env = 'paper');
create index paper_positions_run_idx on paper_positions (run_id);

comment on table paper_orders is
  'R14. Paper runs never touch the live tables and the signer never reads '
  'these. Shape copied from `orders` with LIKE, so the two cannot drift.';
