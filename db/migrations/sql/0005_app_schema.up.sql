-- The `app` schema: the helpers every policy and trigger below is built on.
--
-- Handover 5.3. Three functions and nothing else, because anything else in
-- here would be reachable by every role that can run a policy.

create schema if not exists app;

comment on schema app is
  'RLS helpers and trigger functions. Executable by the runtime roles, '
  'writable only by fortitude_migrator.';

-- R7, repeated from db/init/00_roles.sql so a production database that never
-- ran that file still gets it.
revoke all on schema public from public;

grant usage on schema public, app to
  fortitude_app, fortitude_admin, fortitude_system, fortitude_agent, fortitude_signer;
grant all on schema public, app to fortitude_migrator;

-- ---------------------------------------------------------------------------
-- Who am I
-- ---------------------------------------------------------------------------

-- The whole of RLS rests on this one function, so it is worth being exact
-- about what it does:
--
--   * `current_setting(…, true)` returns NULL rather than raising when nothing
--     has been set, so an unscoped connection gets NULL, not an error.
--   * `nullif(…, '')` turns the empty string into NULL too, which is what
--     `as_role` leaves behind when it clears the scope.
--   * NULL then makes `user_id = app.current_user_id()` NULL, which is not
--     true, so an unscoped connection sees nothing. Fail closed.
--   * STABLE, not IMMUTABLE: the value changes within a session. Marking it
--     IMMUTABLE would let the planner cache it across a `set_config`, which is
--     the kind of bug that shows up as one user seeing another's rows.
create or replace function app.current_user_id() returns uuid
  language sql
  stable
  -- Empty search_path: a SECURITY INVOKER function is still worth pinning, so
  -- a role cannot shadow `nullif` with its own and change what a policy means.
  set search_path = ''
as $$ select nullif(current_setting('app.user_id', true), '')::uuid $$;

comment on function app.current_user_id() is
  'The user this transaction is acting for, or NULL. Every user-table policy '
  'compares user_id against it, so NULL sees nothing.';

-- ---------------------------------------------------------------------------
-- Append-only
-- ---------------------------------------------------------------------------

create or replace function app.block_mutation() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  raise exception 'append-only table %: % is not permitted', tg_table_name, tg_op
    using errcode = 'restrict_violation';
end;
$$;

comment on function app.block_mutation() is
  'R8. Blocks UPDATE, DELETE and TRUNCATE. A trigger rather than a revoke '
  'alone, because a revoke cannot be applied to the table owner and an audit '
  'log the operator can rewrite is not evidence.';

-- ---------------------------------------------------------------------------
-- Trading day
-- ---------------------------------------------------------------------------

-- R11: the trading day starts 00:00 UTC, which is 05:30 IST. The Python side
-- has `fortitude_core.timeutil.trading_day`; this is the same rule in SQL, for
-- the places where a date has to be computed in a CHECK, an index or an upsert
-- key (`ai_costs`, `guard_state`).
create or replace function app.trading_day(moment timestamptz) returns date
  language sql
  immutable
  set search_path = ''
as $$ select (moment at time zone 'UTC')::date $$;

comment on function app.trading_day(timestamptz) is
  'R11. The UTC date, which is the trading day. 05:30 IST is the reset, so a '
  'loss at 05:00 IST belongs to the previous day.';

-- The helpers are callable by the roles that run policies and triggers; only
-- the migrator may replace them.
revoke all on function app.current_user_id() from public;
revoke all on function app.block_mutation() from public;
revoke all on function app.trading_day(timestamptz) from public;

grant execute on function app.current_user_id() to
  fortitude_app, fortitude_admin, fortitude_system, fortitude_agent, fortitude_signer;
grant execute on function app.trading_day(timestamptz) to
  fortitude_app, fortitude_admin, fortitude_system, fortitude_agent, fortitude_signer;
