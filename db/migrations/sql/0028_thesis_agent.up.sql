-- Module 9's request (docs/schema-requests/module-9.md): what the Postgres
-- adapters in `services/agent` need before the loop can run against a real
-- database.
--
-- Item 7 (`calendar_events.kind` and `result`) landed in 0024, where Modules 4,
-- 5 and 9 were reconciled into one calendar.
--
-- One grant is refused and one is answered rather than granted; both are at
-- the end of this file.

-- ---------------------------------------------------------------------------
-- 1, 12. agents: the mandate's shape, and the pause
-- ---------------------------------------------------------------------------
--
-- **`brief` becomes nullable rather than defaulting to ''.** Spec A1: an agent
-- may have no brief at all, because a brief is free text he wrote and
-- therefore an injection surface - the mandate is the thing that constrains
-- the agent, and the brief is at most colour. Null says "there is no brief";
-- `''` says "there is a brief and it is empty", which is a different and
-- untrue claim. Nothing breaks: everything that writes this column today
-- writes a brief.
alter table agents alter column brief drop not null;

comment on column agents.brief is
  'A1. What he told it to do, in his words, or null - an agent needs no '
  'brief. Untrusted text: it reaches the model wrapped as data and never as '
  'instructions (R4), and the mandate is what actually constrains the agent.';

alter table agents
  -- Which event kinds this agent wakes for. Same vocabulary as
  -- calendar_events.kind (0024).
  add column event_types text[] not null default '{}',
  -- **Symbols, not uuids,** which is what the request asks for and what
  -- `fortitude_agent.domain` uses throughout. The spec says `uuid[]`; a text
  -- array of symbols cannot carry a foreign key, but neither can a uuid array,
  -- so the referential argument is a wash - and `calendar_events.instruments`
  -- is already a text[] of symbols, so this matches the table it is joined
  -- against in practice.
  add column instruments text[] not null default '{}',

  -- A4. `confirm_each` is the default and the only state a new agent can be
  -- in; `automatic` has to be earned, and `earned_automatic_at` records when.
  add column approval_state text not null default 'confirm_each'
    check (approval_state in ('confirm_each', 'automatic')),
  add column earned_automatic_at timestamptz,

  -- D4 / K2: a cost-cap or daily-loss pause, until 05:30 IST.
  add column paused_until timestamptz,
  add column pause_reason text;

-- `automatic` cannot be claimed without the moment it was earned. A4's whole
-- point is that automatic approval is a thing he granted on evidence, not a
-- flag someone set.
alter table agents
  add constraint agents_automatic_was_earned check (
    approval_state <> 'automatic' or earned_automatic_at is not null
  );

-- Spec A1: an agent is drafted before it exists. `draft` joins the set rather
-- than replacing anything, so the six statuses 0011 wrote still mean what they
-- meant.
alter table agents drop constraint if exists agents_status_check;
alter table agents
  add constraint agents_status_known check (
    status in ('draft', 'paper', 'live_confirm', 'live_auto',
               'paused', 'stopped', 'expired')
  );

-- ---------------------------------------------------------------------------
-- 2, 3. agent_runs: the trigger that started it, and the slot it claimed
-- ---------------------------------------------------------------------------
--
-- **`schedule` is kept.** The request asks to widen
-- `('schedule', 'move')` to `('event_24h', 'event_2h', 'recheck', 'move')`,
-- which would *drop* a value - and `schedule` is what `db/tests/factories.py`
-- writes and what any row written before today holds. Narrowing an accepted
-- value in the same statement that widens the set is not a widening, so the
-- CHECK is the union of both lists. `Slot` in `fortitude_agent.domain` is the
-- four the runner uses; `schedule` is the one that is now only history.
alter table agent_runs drop constraint if exists agent_runs_trigger_kind_check;
alter table agent_runs
  add constraint agent_runs_trigger_kind_known check (
    trigger_kind in ('schedule', 'move', 'event_24h', 'event_2h', 'recheck')
  );

-- `RunStore.claim_slot`: a restart replaying a slot must do nothing. Unique
-- rather than a dedupe table, so the second insert loses to the index and the
-- runner's claim is the insert itself.
alter table agent_runs add column slot_key text;
create unique index agent_runs_slot_key_idx on agent_runs (slot_key);

comment on column agent_runs.slot_key is
  'RunStore.claim_slot. A restart that replays a slot collides here and does '
  'nothing, which is what makes the schedule idempotent. Null for a run with '
  'no slot (a price move).';

-- ---------------------------------------------------------------------------
-- 4. trade_cards.invalidation
-- ---------------------------------------------------------------------------
--
-- "Wrong if" is stored on the card and watched by code. Today it can only live
-- inside `body`, where nothing can query it - and the watcher's job is exactly
-- to query every open card's invalidation conditions.

alter table trade_cards add column invalidation jsonb;

comment on column trade_cards.invalidation is
  'A2. The "wrong if" conditions, watched by code rather than by the model. '
  'Separate from `body` because the watcher queries across cards; a condition '
  'buried in the card''s own JSON would be read only when the card is opened.';

-- ---------------------------------------------------------------------------
-- 5. event_cards (A3)
-- ---------------------------------------------------------------------------
--
-- Carries its own `user_id`, denormalised from `agent_runs`, so RLS can scope
-- it without a join - the same reason `strategy_versions` carries one (0008).

create table event_cards (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references users (id) on delete cascade,
  agent_run_id     uuid not null references agent_runs (id) on delete cascade,
  event_id         uuid not null references calendar_events (id) on delete cascade,

  -- Every figure in these three is code-computed (rule 3). The model ordered
  -- the facts and wrote nothing that is stored here.
  outcomes         jsonb not null default '[]'::jsonb,
  position_impacts jsonb not null default '[]'::jsonb,
  history          jsonb not null default '{}'::jsonb,

  shown_at         timestamptz,
  pushed           boolean not null default false,
  created_at       timestamptz not null default now(),

  -- T-24h and T-2h are two cards for one event, so the key is the run.
  unique (agent_run_id, event_id)
);

create index event_cards_user_idx on event_cards (user_id, created_at desc);

comment on table event_cards is
  'A3. The card shown at T-24h and T-2h for a scheduled event: the outcomes '
  'code modelled, what each would do to his open positions, and how this '
  'instrument reacted to past events of the kind. A quiet-hours card is not '
  'pushed, which is what `pushed` records.';

-- ---------------------------------------------------------------------------
-- 6. wallet_signals (A7)
-- ---------------------------------------------------------------------------
--
-- Reference data: the same figures for everyone, written by the worker's
-- 15-minute job, read by the agent. Addresses and labels are deliberately not
-- columns here - A7 says they never go into prompts, and the cheapest way to
-- keep that true is to have nowhere to put them.
--
-- `observed_at` is the figure's own time and `fetched_at` is ours. A signal
-- older than 60 minutes (config, Assumption) shows "stale" and is left out of
-- prompts, which needs both.

create table wallet_signals (
  id                bigint generated always as identity primary key,
  source            text not null,
  kind              text not null,
  figure            numeric(38, 18) not null,
  unit              text not null,

  observed_at       timestamptz not null,
  fetched_at        timestamptz not null default now(),
  threshold_crossed boolean not null default false
);

create index wallet_signals_latest_idx on wallet_signals (kind, observed_at desc);

comment on table wallet_signals is
  'A7. Large-wallet summary figures from free public data. No address and no '
  'label column, on purpose: those never reach a prompt, so there is nowhere '
  'to store them. A figure older than WALLET_SIGNAL_MAX_AGE_MINUTES (config, '
  'Assumption: 60) is shown as stale and left out of prompts.';

-- ---------------------------------------------------------------------------
-- 11. app.pause_agent, instead of an UPDATE grant on agents
-- ---------------------------------------------------------------------------
--
-- `fortitude_agent` has no UPDATE anywhere, by design (0013). The request
-- offers either `update (status)` on `agents` or a SECURITY DEFINER function,
-- and prefers the function. So does this revision, and for a sharper reason
-- than tidiness: a column-level UPDATE grant on `status` would also let the
-- agent set itself to `live_auto`, which is the one transition A4 says has to
-- be earned and confirmed by him. This function can only ever pause.
--
-- It is scoped to the caller's own user. `app.current_user_id()` reads a
-- session setting, not the role, so it still answers correctly inside a
-- SECURITY DEFINER body - which means a forged agent id finds no row.

create or replace function app.pause_agent(
  p_agent_id uuid,
  p_until    timestamptz,
  p_reason   text
) returns boolean
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  scope uuid := app.current_user_id();
  touched integer;
begin
  if scope is null then
    raise exception 'app.pause_agent needs app.user_id to be set'
      using errcode = 'insufficient_privilege';
  end if;
  if coalesce(btrim(p_reason), '') = '' then
    raise exception 'a pause needs a reason' using errcode = 'check_violation';
  end if;

  update public.agents
     set status = 'paused',
         paused_until = p_until,
         pause_reason = left(p_reason, 500)
   where id = p_agent_id
     and user_id = scope
     and status <> 'stopped';

  get diagnostics touched = row_count;
  return touched > 0;
end;
$$;

comment on function app.pause_agent(uuid, timestamptz, text) is
  'D4/K2. RunStore.pause_agent. The only write fortitude_agent has on any '
  'table, and it can set exactly one status. Scoped to app.current_user_id(), '
  'so a forged agent id finds no row; a stopped agent is not resurrected into '
  'paused.';

revoke all on function app.pause_agent(uuid, timestamptz, text) from public;
grant execute on function app.pause_agent(uuid, timestamptz, text)
  to fortitude_agent, fortitude_app, fortitude_system;

-- ---------------------------------------------------------------------------
-- Rule 7: forced RLS and a policy on both new tables
-- ---------------------------------------------------------------------------

alter table event_cards enable row level security;
alter table event_cards force row level security;

create policy event_cards_owner on event_cards for all
  to fortitude_app, fortitude_agent
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());
create policy event_cards_system on event_cards for all to fortitude_system
  using (true) with check (true);

-- The api marks a card shown and pushed; the agent writes it and reads it back
-- (`RETURNING id`) and never changes it afterwards.
grant select, insert, update on event_cards to fortitude_app, fortitude_system;
grant select, insert on event_cards to fortitude_agent;

-- wallet_signals: 0013's and 0019's reference pattern, minus the retired
-- signer role. DELETE for fortitude_system because a figure fetched from a
-- source that later corrected itself is exactly the data that gets swept.
alter table wallet_signals enable row level security;
alter table wallet_signals force row level security;

create policy wallet_signals_read on wallet_signals for select
  to fortitude_app, fortitude_agent, fortitude_admin using (true);
create policy wallet_signals_system on wallet_signals for all to fortitude_system
  using (true) with check (true);

grant select on wallet_signals to fortitude_app, fortitude_agent, fortitude_admin;
grant select, insert, update, delete on wallet_signals to fortitude_system;

-- ---------------------------------------------------------------------------
-- 9. The agent reads its own fills
-- ---------------------------------------------------------------------------
--
-- "How his own event trades went" needs fills within 30 minutes of past
-- events. Own rows only - `fills_owner` from 0013 already names
-- fortitude_agent, so this is the grant that was missing, not a new policy.

grant select on fills to fortitude_agent;

-- ---------------------------------------------------------------------------
-- 10. REFUSED: insert and update on ai_costs for fortitude_agent
-- ---------------------------------------------------------------------------
--
-- The request asks for `select, insert, update` on `ai_costs` for the agent
-- role, and offers the alternative itself: "if the gateway should run under
-- fortitude_system instead, say so and the adapter moves there." It should.
--
-- `ai_costs` is the row D4's spend cap is enforced against. A process that can
-- rewrite its own spend row can spend past its own cap, and the cap is the only
-- thing standing between a loop that misfires and a bill. It is the same
-- reasoning as `risk_checks_pre_send_is_system_only` in 0013: the last check
-- before something costs money must not be writable by the process that wants
-- it to happen.
--
-- So: SELECT only, own rows by the `ai_costs_owner` policy, which is what the
-- agent needs to read `spent_today_paise`. The per-call upsert moves to
-- `fortitude_system`, which already has `select, insert, update` on this table
-- from 0013.
--
-- The agent keeps `insert` on `ai_calls` (0013) - the per-call record, which is
-- append-only in effect and is not what the cap is read from.

grant select on ai_costs to fortitude_agent;

-- ---------------------------------------------------------------------------
-- 8. eval_suites: the agent's suites go active
-- ---------------------------------------------------------------------------
--
-- `evals/run.py` registers all five and the 0014 seed has them inactive, which
-- is right until a suite has cases. `evals/suites/` now has them.
--
-- `link_image` is deliberately left inactive: T4 has not shipped, so 0014's
-- own reason still holds.

set local role fortitude_system;

insert into eval_suites (suite, bar, active, description) values
  ('event_card_wording', 1.0, true,
   'A3. Event card wording. Every figure in the card must be one code supplied, '
   'and no sentence may name a direction.')
on conflict (suite) do update
  set bar = excluded.bar,
      active = excluded.active,
      description = excluded.description;

update eval_suites set active = true
 where suite in ('mandate_violation', 'injection', 'tip_request', 'blind_historical');

reset role;
