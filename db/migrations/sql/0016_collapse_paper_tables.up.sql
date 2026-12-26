-- Collapse `paper_orders` / `paper_fills` / `paper_positions` into
-- `orders` / `fills` / `positions`. ADR 0005 and OPEN-QUESTIONS Q4 decide it.
--
-- 0011 created the paper tables with `LIKE orders INCLUDING ALL` plus a
-- `run_id` and a `check (env = 'paper')`, so that a paper run could never touch
-- the live tables and the signer could never read the paper ones (the old rule
-- R14). Both halves of that reason are gone: there are no live tables, because
-- every order is paper, and there is no signer.
--
-- What is left is the cost. Two tables of the same shape mean two code paths
-- through the risk engine, the order state machine and the reconciler - which is
-- exactly what rule 5 ("the risk engine runs on every order") exists to
-- prevent. One table with an `env` column cannot drift from itself.
--
-- **What travels, and what does not.** `orders` keeps every constraint that
-- encodes a rule, untouched by this revision:
--
--     orders_leverage_ceiling        leverage between 1 and 5 (rule 2)
--     orders_stop_triggers_on_mark   a stop triggers on mark price (rule 2)
--     orders_filled_within_size
--     client_order_id unique         the Fortitude order ID exists before the
--                                    order does, which is what makes a retry
--                                    safe (and see 0017)
--
-- What `orders` gains is the paper tables' one real addition: `run_id`. It is
-- nullable because a manual ticket belongs to no strategy run, which is also
-- why it could not simply be copied over as `not null`.

-- ---------------------------------------------------------------------------
-- run_id and env on the three surviving tables
-- ---------------------------------------------------------------------------

-- `on delete cascade` matches 0011: deleting a strategy run takes its paper
-- rows with it. A manual order has run_id null and is unaffected.
alter table orders
  add column run_id uuid references strategy_runs (id) on delete cascade;
alter table positions
  add column run_id uuid references strategy_runs (id) on delete cascade;
alter table fills
  add column run_id uuid references strategy_runs (id) on delete cascade;

-- `fills` never had an `env`: it reached it through its order. It needs one of
-- its own now for the same reason the other two have one - a query that asks
-- "what happened on paper" should not have to join to find out - and because
-- the archived `paper_fills` carried the column implicitly by only ever holding
-- paper rows.
alter table fills
  add column env text not null default 'paper'
    check (env in ('paper', 'testnet', 'live'));

-- Every order is paper, so that is the default. The column is kept rather than
-- replaced by a `check (env = 'paper')` for the same reason the LIVE_* settings
-- are kept: it costs nothing, and a schema that cannot express "this was not
-- paper" is one that has to be migrated rather than configured if that ever
-- changes. Nothing can write anything but 'paper' today, because the only
-- order-side adapter is the paper venue.
alter table orders alter column env set default 'paper';
alter table positions alter column env set default 'paper';
alter table trade_cards alter column env set default 'paper';
alter table instrument_owners alter column env set default 'paper';

comment on column orders.env is
  'Always ''paper'' in the beta: the only order-side venue adapter is the paper '
  'venue. The column survived the collapse of paper_orders into this table so '
  'that "was this paper" stays a question the schema can answer.';

comment on column orders.run_id is
  'The strategy run that owns this order, or null for a manual ticket. Came '
  'from paper_orders when 0016 collapsed it into here.';

create index orders_run_idx on orders (run_id, created_at desc)
  where run_id is not null;
create index fills_run_idx on fills (run_id, ts desc)
  where run_id is not null;
create index positions_run_idx on positions (run_id)
  where run_id is not null;

-- ---------------------------------------------------------------------------
-- Archive the paper mirror
-- ---------------------------------------------------------------------------
--
-- Same three traps as 0015, same loop. `archive.paper_fills` and
-- `archive.paper_positions` are already taken by the Kisa tables 0004 moved
-- there, so these go in prefixed.
--
-- paper_fills has a foreign key to paper_orders. Both move, so the reference
-- travels with them and stays valid inside `archive`.

drop policy if exists paper_orders_owner on paper_orders;
drop policy if exists paper_orders_system on paper_orders;
drop policy if exists paper_fills_owner on paper_fills;
drop policy if exists paper_fills_system on paper_fills;
drop policy if exists paper_positions_owner on paper_positions;
drop policy if exists paper_positions_system on paper_positions;

revoke all on paper_orders, paper_fills, paper_positions from
  fortitude_app, fortitude_admin, fortitude_system, fortitude_agent, fortitude_signer;

do $$
declare
  spec record;
  item record;
begin
  for spec in
    select * from (values
      ('paper_fills'), ('paper_positions'), ('paper_orders')
    ) as t(name)
  loop
    for item in
      execute format(
        'select conname as n from pg_constraint where conrelid = %L::regclass',
        'public.' || spec.name)
    loop
      execute format('alter table public.%I rename constraint %I to %I',
                     spec.name, item.n, 'fortitude_' || item.n);
    end loop;

    for item in
      execute format(
        'select indexname as n from pg_indexes
          where schemaname = ''public'' and tablename = %L', spec.name)
    loop
      if item.n not like 'fortitude\_%' then
        execute format('alter index public.%I rename to %I',
                       item.n, 'fortitude_' || item.n);
      end if;
    end loop;

    execute format('alter table public.%I rename to %I',
                   spec.name, 'fortitude_' || spec.name);
    execute format('alter table public.%I set schema archive',
                   'fortitude_' || spec.name);
  end loop;
end
$$;

comment on table archive.fortitude_paper_orders is
  'Retired by the paper-trading pivot (ADR 0005). Every order is paper now, so '
  'this collapsed into `orders` carrying `env` and `run_id`. Read-only, no '
  'runtime grant. Not to be confused with the Kisa-era archive.paper_* tables.';

revoke all on archive.fortitude_paper_orders from public;
revoke all on archive.fortitude_paper_fills from public;
revoke all on archive.fortitude_paper_positions from public;
