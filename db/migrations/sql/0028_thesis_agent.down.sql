-- Undo 0028.
--
-- `agents`, `agent_runs` and `trade_cards` survive, so their columns and
-- CHECKs are put back by hand, under the original auto-generated names.
-- Narrowing either CHECK fails on a database holding a `draft` agent or an
-- `event_24h` run, which is the honest outcome: the alternative is deleting
-- his rows to make a rollback tidy.
--
-- `brief` goes back to NOT NULL. That fails if any row has a null brief, for
-- the same reason.

set local role fortitude_system;
delete from eval_suites where suite = 'event_card_wording';
update eval_suites set active = false
 where suite in ('mandate_violation', 'injection', 'tip_request', 'blind_historical');
reset role;

revoke select on ai_costs from fortitude_agent;
revoke select on fills from fortitude_agent;

drop table if exists wallet_signals;
drop table if exists event_cards;

drop function if exists app.pause_agent(uuid, timestamptz, text);

alter table trade_cards drop column if exists invalidation;

drop index if exists agent_runs_slot_key_idx;
alter table agent_runs drop column if exists slot_key;
alter table agent_runs drop constraint if exists agent_runs_trigger_kind_known;
-- NOT VALID on purpose. A downgrade restores the old *rules* without
-- falsifying the old *data*: code from before this revision can no longer
-- write the widened values, while rows that already carry them stay as they
-- are and stay true. Narrowing without this fails outright the moment the
-- table holds one such row, which is exactly when a downgrade is most needed.
-- The same mistake in 0012 is what broke test_up_down_up once the api started
-- committing non-uuid actor ids.
alter table agent_runs
  add constraint agent_runs_trigger_kind_check
  check (trigger_kind in ('schedule', 'move')) not valid;

-- Every change to the DATA comes before every change to the CONSTRAINTS, and
-- the order is not cosmetic. NOT VALID exempts rows that are already there; it
-- does not exempt a row this migration then touches. Filling in a null brief
-- after narrowing the status check re-validates that row and fails on an agent
-- whose status the old vocabulary has no word for.
--
-- 0028 made brief nullable because a free-text brief is an injection surface,
-- so by now some agents have none. The empty brief is the faithful answer: it
-- is what the old schema would have held for an agent given none.
update agents set brief = '' where brief is null;

alter table agents drop constraint if exists agents_status_known;
alter table agents
  add constraint agents_status_check
  check (status in ('paper', 'live_confirm', 'live_auto', 'paused', 'stopped', 'expired')) not valid;

alter table agents drop constraint if exists agents_automatic_was_earned;
alter table agents
  drop column if exists pause_reason,
  drop column if exists paused_until,
  drop column if exists earned_automatic_at,
  drop column if exists approval_state,
  drop column if exists instruments,
  drop column if exists event_types;

comment on column agents.brief is null;
-- The null briefs were filled in above, before any constraint moved.
alter table agents alter column brief set not null;
