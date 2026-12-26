-- Switched-on strategies and rules trade on paper (ADR 0015, D14).
--
-- Two tables and one function. The worker decides at a candle's close, with the
-- backtest's own logic, and writes a `strategy_signals` row. The engine turns
-- the row into a card through the one order path. Nothing here is an order.
--
-- **Once only.** The unique key is (run, case, kind, candle), so a repeated job,
-- a restart or two workers at once produce one signal, and the engine acts on a
-- signal under a row lock, once, by moving it off `pending`.

create table strategy_run_state (
  run_id        uuid primary key references strategy_runs (id) on delete cascade,
  user_id       uuid not null references users (id) on delete cascade,
  -- Start of the last closed candle judged. Null until the first pass, which
  -- only sets the latch: a condition already true at switch-on is not a signal.
  last_bar_ts   timestamptz,
  -- The re-entry latch per case id: {"trend": true}. True means the next time
  -- the entry condition is met it fires.
  armed         jsonb not null default '{}'::jsonb,
  checked_at    timestamptz,
  -- Why the last pass could not judge, in plain words; null when it could.
  problem       text
);

comment on table strategy_run_state is
  'ADR 0015. Where a switched-on run has got to: the last closed candle it '
  'judged and the re-entry latch the backtest keeps in memory.';

create table strategy_signals (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  run_id        uuid not null references strategy_runs (id) on delete cascade,
  instrument_id uuid not null references instruments (id),

  case_id       text not null,
  case_label    text not null,
  kind          text not null check (kind in ('entry', 'exit')),
  side          text not null check (side in ('long', 'short')),
  -- Entries: how far the stop and the target sit from the fill, in percent.
  -- A strategy with no target says so with a null; none is invented for it.
  stop_pct      numeric(38, 18),
  target_pct    numeric(38, 18),
  -- A rule may risk less on one case than the run allows. Null: the run's limit.
  risk_paise    bigint check (risk_paise is null or risk_paise > 0),
  exit_reason   text check (exit_reason in ('signal', 'time')),

  -- Start of the candle whose close decided this, and when that close was.
  bar_ts        timestamptz not null,
  decided_at    timestamptz not null,

  -- pending   : written by the worker, not yet looked at by the engine
  -- waiting   : an entry waiting for the trader until `wait_until`
  -- placed    : the entry was placed          closed : the exit closed the trade
  -- skipped   : not acted on, with the reason withdrawn : the reason to enter went
  -- expired   : nobody approved it in time
  status        text not null default 'pending' check (
                  status in ('pending', 'waiting', 'placed', 'closed', 'skipped',
                             'withdrawn', 'expired')
                ),
  reason_code   text,
  -- One plain sentence for the Automate screen.
  note          text,
  wait_until    timestamptz,
  trade_card_id uuid references trade_cards (id),
  created_at    timestamptz not null default now(),
  settled_at    timestamptz,

  constraint strategy_signals_once unique (run_id, case_id, kind, bar_ts),
  -- Rule 2: an entry cannot be written without its stop.
  constraint strategy_signals_entry_has_a_stop
    check (kind <> 'entry' or (stop_pct is not null and stop_pct > 0)),
  constraint strategy_signals_target_is_positive
    check (target_pct is null or target_pct > 0),
  constraint strategy_signals_waiting_has_an_end
    check (status <> 'waiting' or wait_until is not null)
);

create index strategy_signals_open_idx on strategy_signals (status, created_at)
  where status in ('pending', 'waiting');
create index strategy_signals_run_idx on strategy_signals (run_id, bar_ts desc);
create index strategy_signals_card_idx on strategy_signals (trade_card_id)
  where trade_card_id is not null;

comment on table strategy_signals is
  'ADR 0015. What a switched-on run decided at a candle''s close and what came '
  'of it. The worker writes it, the engine settles it. Never an order.';

-- Rule 7: forced RLS and policies. The trader reads his own and writes nothing:
-- a signal he could insert would be a trade no strategy decided.
do $$
declare
  t text;
begin
  foreach t in array array['strategy_run_state', 'strategy_signals'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format(
      $p$create policy %I on %I for all to fortitude_app
           using (user_id = app.current_user_id())
           with check (user_id = app.current_user_id())$p$, t || '_owner', t);
    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$, t || '_system', t);
    execute format('grant select on %I to fortitude_app', t);
    execute format('grant select, insert, update on %I to fortitude_system', t);
  end loop;
end
$$;

-- ---------------------------------------------------------------------------
-- A market goes back once nothing is open on it
-- ---------------------------------------------------------------------------
--
-- `instrument_owners` was claimed and never given back (docs/schema-requests/
-- module-2.md), so one manual gold trade kept every strategy off gold for good.
-- No role gets DELETE on the table: this function is the only way to release,
-- it takes no owner or market to argue about, and it can remove only a claim
-- with no open position and no live entry behind it.
grant select, delete on instrument_owners to fortitude_definer;
grant usage, create on schema app to fortitude_definer;
set local role fortitude_definer;

create function app.release_idle_instruments(p_user_id uuid, p_env text)
  returns integer
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  released integer;
begin
  delete from public.instrument_owners o
   where o.user_id = p_user_id
     and o.env = p_env
     and not exists (
       select 1 from public.positions p
        where p.user_id = o.user_id and p.env = o.env
          and p.instrument_id = o.instrument_id
          and p.closed_at is null and p.size_contracts <> 0)
     and not exists (
       select 1 from public.orders r
        where r.user_id = o.user_id and r.env = o.env
          and r.instrument_id = o.instrument_id
          and r.role = 'entry' and r.state in ('approved', 'sent', 'partly_filled'));
  get diagnostics released = row_count;
  return released;
end;
$$;

comment on function app.release_idle_instruments(uuid, text) is
  'ADR 0015. Gives back every market this trader has nothing open on. The only '
  'way a row leaves instrument_owners.';

revoke all on function app.release_idle_instruments(uuid, text) from public;
grant execute on function app.release_idle_instruments(uuid, text) to fortitude_system;

-- Claims left behind by trades that closed long ago.
select app.release_idle_instruments(o.user_id, o.env)
  from (select distinct user_id, env from public.instrument_owners) o;

reset role;
revoke create on schema app from fortitude_definer;

-- A strategy's own exit rule closed the trade: not the trader, and not a stop.
alter table positions drop constraint positions_exit_reason_check;
alter table positions add constraint positions_exit_reason_check
  check (exit_reason in ('stop', 'target', 'manual', 'stop_button', 'forced', 'reset', 'strategy'));
