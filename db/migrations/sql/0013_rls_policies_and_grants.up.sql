-- R7: row-level security on every table, forced, with a policy; and the grants
-- from handover 5.1. This is the revision the whole trust model rests on.
--
-- **Why loops and not 600 statements.** Fifty-four tables times four policies
-- is a file no reviewer reads to the end, and the one table someone forgets is
-- the one that leaks. Here the *lists* are the policy: a table is in
-- `scoped_tables` or it is not, and a reviewer checks membership instead of
-- grepping for a missing ALTER. db/tests/test_rls.py then asserts from the
-- catalogue that nothing was left out, so a table added in F13 and forgotten
-- here fails the suite rather than shipping unprotected.
--
-- **The pattern** is 5.3's, unchanged. One owner policy naming the three
-- user-scoped roles, one cross-user policy for fortitude_system, and grants
-- that decide which of those roles can actually do what. Policies say *which
-- rows*; grants say *which verbs*. Both are needed: a policy with no grant
-- reads nothing, and a grant with no policy reads nothing either.

do $$
declare
  -- Ordinary user tables: scoped by user_id, read and written by their owner.
  scoped_tables text[] := array[
    -- access
    'access_requests', 'invites', 'sign_in_codes', 'sessions', 'consents',
    'user_preferences',
    -- venue
    'venue_connections', 'signer_ledger',
    -- strategies and the lab
    'strategies', 'strategy_versions', 'backtests', 'backtest_trades',
    -- runs, agents and paper
    'strategy_runs', 'agents', 'mandates', 'agent_runs', 'agent_actions',
    'paper_orders', 'paper_fills', 'paper_positions',
    -- cards, orders and positions
    'trade_cards', 'intent_receipts', 'orders', 'brackets',
    'order_transitions', 'fills', 'positions', 'instrument_owners',
    -- risk
    'risk_limits', 'risk_checks', 'guard_state',
    -- alerts and AI
    'alerts', 'push_subscriptions', 'whatsapp_links', 'feedback',
    'ai_calls', 'ai_costs'
  ];

  -- Reference and market data: the same for everyone, written only by the
  -- engine and the worker.
  reference_tables text[] := array[
    'instruments', 'series', 'candles', 'funding_rates', 'prices_latest',
    'market_holidays', 'calendar_events', 'news_items', 'strategy_catalogue',
    'eval_cases', 'eval_runs', 'eval_suites'
  ];

  t text;
begin
  foreach t in array scoped_tables loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);

    execute format(
      $p$create policy %I on %I for all
           to fortitude_app, fortitude_agent, fortitude_signer
           using (user_id = app.current_user_id())
           with check (user_id = app.current_user_id())$p$,
      t || '_owner', t);

    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$,
      t || '_system', t);

    -- 5.1. No DELETE to anyone, anywhere: nothing in this schema is deleted,
    -- it is closed, revoked, cancelled or superseded.
    execute format('grant select, insert, update on %I to fortitude_app', t);
    execute format('grant select, insert, update on %I to fortitude_system', t);
  end loop;

  foreach t in array reference_tables loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);

    execute format(
      $p$create policy %I on %I for select
           to fortitude_app, fortitude_agent, fortitude_signer, fortitude_admin
           using (true)$p$,
      t || '_read', t);

    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$,
      t || '_system', t);

    execute format('grant select on %I to fortitude_app, fortitude_admin', t);
    -- DELETE here and nowhere else. Reference data gets corrected: a holiday
    -- published wrong, a candle reprocessed, an instrument delisted. User data,
    -- orders and the audit tables are never deleted — they are closed,
    -- cancelled, revoked or superseded, which is why those loops stop at
    -- UPDATE.
    execute format('grant select, insert, update, delete on %I to fortitude_system', t);
  end loop;
end
$$;

-- ---------------------------------------------------------------------------
-- users — scoped on `id`, not `user_id`
-- ---------------------------------------------------------------------------

alter table users enable row level security;
alter table users force row level security;

create policy users_self on users for all
  to fortitude_app, fortitude_agent, fortitude_signer
  using (id = app.current_user_id())
  with check (id = app.current_user_id());

create policy users_system on users for all to fortitude_system
  using (true) with check (true);

-- G11. The admin screens list users and approve or revoke them. Read-only
-- across users, plus UPDATE on one column.
create policy users_admin_read on users for select to fortitude_admin using (true);
create policy users_admin_update on users for update to fortitude_admin
  using (true) with check (true);

grant select, update on users to fortitude_app;
grant select on users to fortitude_agent, fortitude_signer;
grant select, insert, update on users to fortitude_system;
grant select on users to fortitude_admin;
-- Column-level, so an admin can revoke someone but cannot change their email
-- or quietly make them an admin.
grant update (status) on users to fortitude_admin;

-- ---------------------------------------------------------------------------
-- kill_switches — the global row belongs to nobody and is read by everybody
-- ---------------------------------------------------------------------------

alter table kill_switches enable row level security;
alter table kill_switches force row level security;

-- K5. Every signer call reads the global row and the row for the user. The
-- global row has user_id null, so the owner comparison alone would hide it,
-- and a kill switch nobody can see is not a kill switch.
create policy kill_switches_visible on kill_switches for select
  to fortitude_app, fortitude_agent, fortitude_signer
  using (scope = 'global' or user_id = app.current_user_id());

create policy kill_switches_own on kill_switches for all
  to fortitude_app
  using (user_id = app.current_user_id())
  with check (user_id = app.current_user_id());

create policy kill_switches_system on kill_switches for all to fortitude_system
  using (true) with check (true);

create policy kill_switches_admin on kill_switches for all to fortitude_admin
  using (true) with check (true);

grant select, insert, update on kill_switches to fortitude_app;
grant select on kill_switches to fortitude_agent, fortitude_signer;
grant select, insert, update on kill_switches to fortitude_system;
grant select, insert, update on kill_switches to fortitude_admin;

-- ---------------------------------------------------------------------------
-- audit_events and access_log — append-only, insert from everywhere
-- ---------------------------------------------------------------------------
--
-- 0012 put the triggers on. Here the privileges match: INSERT, never UPDATE,
-- DELETE or TRUNCATE, for any role. db/tests/test_append_only.py checks both
-- halves, and checks that the owner is stopped by the trigger rather than by a
-- privilege it cannot have taken away from it.

alter table audit_events enable row level security;
alter table audit_events force row level security;

create policy audit_events_write_own on audit_events for insert
  to fortitude_app, fortitude_agent, fortitude_signer
  with check (user_id is null or user_id = app.current_user_id());

create policy audit_events_system on audit_events for all to fortitude_system
  using (true) with check (true);

-- An admin action is itself audited, and an admin acts on other people's
-- rows, so this one writes across users.
create policy audit_events_admin on audit_events for insert to fortitude_admin
  with check (true);
create policy audit_events_admin_read on audit_events for select to fortitude_admin
  using (true);

-- His own audit rows, which S28 needs: "walk any order back to its cause"
-- (6.6) reads this table, and it is his history. Still no UPDATE or DELETE
-- for anyone — append-only is about changing rows, not about reading them.
--
-- SELECT also makes `RETURNING id` work, which handover 6.6 requires:
-- write_audit, log_access and emit_event all return the row's id, and
-- RETURNING reads the row back. Handover 5.1 says fortitude_system gets
-- "INSERT only on audit tables"; it gets SELECT here too, for that reason and
-- because Y2's hash chain has to read the previous row's hash to compute the
-- next one.
create policy audit_events_read_own on audit_events for select
  to fortitude_app, fortitude_agent, fortitude_signer
  using (user_id = app.current_user_id());

grant insert on audit_events to
  fortitude_app, fortitude_agent, fortitude_signer, fortitude_admin;
grant select, insert on audit_events to fortitude_system;
grant select on audit_events to
  fortitude_app, fortitude_agent, fortitude_signer, fortitude_admin;

alter table access_log enable row level security;
alter table access_log force row level security;

create policy access_log_write_own on access_log for insert
  to fortitude_app, fortitude_agent, fortitude_signer
  with check (user_id = app.current_user_id());

-- S32: "you can see every access". The promise is only kept if he can read
-- his own rows, so this is the one audit table with a SELECT for the user.
create policy access_log_read_own on access_log for select to fortitude_app
  using (user_id = app.current_user_id() and visible_to_user);

create policy access_log_system on access_log for all to fortitude_system
  using (true) with check (true);

-- Handover 5.1: "every admin request writes access_log". Across users, because
-- that is the whole point of the row.
create policy access_log_admin on access_log for insert to fortitude_admin
  with check (true);
create policy access_log_admin_read on access_log for select to fortitude_admin
  using (true);

grant insert on access_log to
  fortitude_app, fortitude_agent, fortitude_signer, fortitude_admin;
grant select, insert on access_log to fortitude_system;
grant select on access_log to fortitude_app, fortitude_agent, fortitude_signer, fortitude_admin;

-- The agent and the signer write access_log rows and need `RETURNING id`
-- (6.6), so they can read back the row they just wrote and nothing else.
create policy access_log_read_own_agent on access_log for select
  to fortitude_agent, fortitude_signer
  using (user_id = app.current_user_id());

-- ---------------------------------------------------------------------------
-- events — insert-only analytics
-- ---------------------------------------------------------------------------

alter table events enable row level security;
alter table events force row level security;

create policy events_write_own on events for insert
  to fortitude_app, fortitude_agent
  with check (user_id = app.current_user_id());

create policy events_system on events for all to fortitude_system
  using (true) with check (true);

-- Z2's readout is one GROUP BY over every user's events, which is an admin
-- query.
create policy events_admin_read on events for select to fortitude_admin using (true);

-- `RETURNING id` again (6.6). His own rows only, which is also the honest
-- answer to "what has this app recorded about me".
create policy events_read_own on events for select
  to fortitude_app, fortitude_agent
  using (user_id = app.current_user_id());

grant select, insert on events to fortitude_app, fortitude_agent;
grant select, insert on events to fortitude_system;
grant select on events to fortitude_admin;

-- emit_event copies stated_preference from user_preferences, so the roles
-- that emit events have to be able to read it. The owner policy already
-- scopes that to their own row.
grant select on user_preferences to fortitude_agent;

-- ---------------------------------------------------------------------------
-- jobs — the queue
-- ---------------------------------------------------------------------------

alter table jobs enable row level security;
alter table jobs force row level security;

-- 5.2: "fortitude_system all; fortitude_app INSERT only". The api asks for
-- work to be done; the worker is the only thing that claims and completes it.
create policy jobs_enqueue on jobs for insert to fortitude_app
  with check (user_id = app.current_user_id());

create policy jobs_system on jobs for all to fortitude_system
  using (true) with check (true);

grant insert on jobs to fortitude_app;
grant select, insert, update on jobs to fortitude_system;

-- ---------------------------------------------------------------------------
-- The restrictive policies: the two rules a permissive policy cannot express
-- ---------------------------------------------------------------------------
--
-- A restrictive policy is ANDed with the permissive ones rather than ORed, so
-- it can only ever narrow. These two are the reason that matters.

-- The agent proposes; it never approves and never sends. Without this it could
-- insert a card already marked `approved` and the order manager would act on
-- it (R3, and must-pass test 8).
create policy trade_cards_agent_proposes_only on trade_cards
  as restrictive for insert to fortitude_agent
  with check (status = 'proposed');

-- The signer trusts a `pre_send` risk check. If the api or the agent could
-- write one, the last check before money moves would be forgeable by the
-- process that wants the trade to happen.
create policy risk_checks_pre_send_is_system_only on risk_checks
  as restrictive for insert to fortitude_app, fortitude_agent, fortitude_signer
  with check (phase <> 'pre_send');

-- ---------------------------------------------------------------------------
-- The agent's grants (5.1)
-- ---------------------------------------------------------------------------
--
-- Read what it needs to reason, insert what it is allowed to say. No UPDATE
-- anywhere: an agent run is written once, when it is finished.

grant select on
  instruments, series, candles, funding_rates, prices_latest, market_holidays,
  calendar_events, news_items, strategy_catalogue
  to fortitude_agent;

grant select on positions, orders, mandates, agents, risk_limits, guard_state
  to fortitude_agent;

grant select, insert on agent_runs, agent_actions, trade_cards, ai_calls
  to fortitude_agent;

-- ---------------------------------------------------------------------------
-- The signer's grants (5.1)
-- ---------------------------------------------------------------------------
--
-- TB3. The signer reads the intent's user from the intent itself, so a forged
-- intent finds no rows. Everything it can reach is on this list, and the list
-- is short on purpose: no candles, no strategies, no agent tables, no reading
-- of anyone's orders but through its own user scope.

grant select on venue_connections, risk_checks, trade_cards, orders,
  kill_switches, instruments
  to fortitude_signer;

grant select, insert, update on signer_ledger to fortitude_signer;

-- The verification lifecycle is the signer's to write, because it is the only
-- thing that can call Delta's private endpoints and find out. Column-level, so
-- it cannot rewrite the ciphertext, the KMS ARN or whose key this is.
grant update (status, verified_at, last_check_at, rights_reported, ip_whitelist_ok)
  on venue_connections to fortitude_signer;

-- ---------------------------------------------------------------------------
-- The admin's grants (5.1)
-- ---------------------------------------------------------------------------

grant select on access_requests, invites, positions, ai_costs to fortitude_admin;
grant update (status, decided_by, decided_at) on access_requests to fortitude_admin;

create policy access_requests_admin on access_requests for all to fortitude_admin
  using (true) with check (true);
create policy invites_admin_read on invites for select to fortitude_admin using (true);
create policy positions_admin_read on positions for select to fortitude_admin using (true);
create policy ai_costs_admin_read on ai_costs for select to fortitude_admin using (true);

-- Status columns only. The handover routes this through a view; a column-level
-- grant is the same restriction enforced by the database rather than by the
-- shape of a query, and it means an admin who opens a psql prompt is held to
-- it too. The view below is then just a convenient name.
create policy venue_connections_admin_read on venue_connections for select
  to fortitude_admin using (true);

grant select (
  id, user_id, venue, env, label, key_hint, status, sub_account_check,
  rights_reported, ip_whitelist_ok, verified_at, last_check_at, revoked_at,
  version, created_at
) on venue_connections to fortitude_admin;

-- ---------------------------------------------------------------------------
-- admin_user_health
-- ---------------------------------------------------------------------------

-- security_invoker: the view runs with the privileges and the policies of
-- whoever selects from it, not of the migrator that owns it. Without it a view
-- is a way around RLS, which is the opposite of what this one is for.
create view admin_user_health
  with (security_invoker = true)
as
select
  u.id              as user_id,
  u.email,
  u.display_name,
  u.status          as user_status,
  u.role            as user_role,
  u.created_at,
  vc.env,
  vc.status         as key_status,
  vc.sub_account_check,
  vc.ip_whitelist_ok,
  vc.verified_at,
  vc.last_check_at
from users u
left join venue_connections vc on vc.user_id = u.id;

comment on view admin_user_health is
  'G11/S31. What the admin screens show: who exists, whether their key '
  'verified, whether their IP is whitelisted. No ciphertext, because the '
  'column-level grant on venue_connections does not reach it.';

grant select on admin_user_health to fortitude_admin;
