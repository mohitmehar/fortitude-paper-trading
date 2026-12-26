-- `signer_ledger` becomes `order_send_ledger`. The table stays; only the name
-- was ever about the signer.
--
-- **Why it survives the pivot at all.** The old handover's rule 12 said: a
-- Fortitude order ID is created before anything is sent, a retry reuses it, and
-- a restart in the middle of a send never duplicates the order. That is not a
-- fact about key custody - it is a fact about the gap between "we decided to
-- place this" and "we know it was placed", and the paper venue has that gap
-- too. It writes a row before it fills and updates it after; a process that
-- dies in between finds the row on the way back up instead of filling twice.
--
-- So the unique key is the whole point and is carried over untouched:
--
--     client_order_id text not null unique
--
-- Unique across the table rather than per user, as 0007 put it, because that is
-- what dedupe keys on and a collision between two users would be a bug worth
-- failing on.
--
-- **What does change.** `rpc` becomes `operation`, and its closed set loses the
-- two values that only meant something to a signer talking to a real venue:
-- `verify_key` (there is no key to verify) and `read_wallet` (a paper account
-- has a balance, not a venue wallet). The names that survive are the order-side
-- `Venue` protocol in CLAUDE.md: place, cancel, positions, fills, balance.

alter table signer_ledger rename to order_send_ledger;
alter table order_send_ledger rename column rpc to operation;

-- Rename everything attached, so no object in the schema still says "signer".
-- The loop is over the catalogue for the same reason as 0015's: a list of names
-- is the thing that goes stale.
do $$
declare
  item record;
begin
  for item in
    select conname as n from pg_constraint
     where conrelid = 'public.order_send_ledger'::regclass
       and conname like 'signer\_ledger\_%'
  loop
    execute format('alter table public.order_send_ledger rename constraint %I to %I',
                   item.n, 'order_send_ledger_' || substr(item.n, length('signer_ledger_') + 1));
  end loop;

  for item in
    select indexname as n from pg_indexes
     where schemaname = 'public' and tablename = 'order_send_ledger'
       and indexname like 'signer\_ledger\_%'
  loop
    execute format('alter index public.%I rename to %I',
                   item.n, 'order_send_ledger_' || substr(item.n, length('signer_ledger_') + 1));
  end loop;

  for item in
    select policyname as n from pg_policies
     where schemaname = 'public' and tablename = 'order_send_ledger'
       and policyname like 'signer\_ledger\_%'
  loop
    execute format('alter policy %I on public.order_send_ledger rename to %I',
                   item.n, 'order_send_ledger_' || substr(item.n, length('signer_ledger_') + 1));
  end loop;
end
$$;

-- The operation set, rewritten for a paper venue.
alter table order_send_ledger drop constraint order_send_ledger_rpc_check;
alter table order_send_ledger
  add constraint order_send_ledger_operation_known check (
    operation in ('place_bracket', 'cancel_order', 'replace_stop',
                  'close_position', 'read_positions', 'read_fills',
                  'read_balance', 'set_leverage')
  );

comment on table order_send_ledger is
  'The idempotency ledger for the one order path. A row is written with the '
  'Fortitude order ID before the venue adapter is called and updated after, so '
  'a retry reuses the ID and a restart mid-send never places twice. Was '
  'signer_ledger; the gap it guards outlived the signer.';

comment on column order_send_ledger.client_order_id is
  'Ours, created before the adapter is called. Unique across the table, not '
  'per user: it is what dedupe keys on.';

-- The engine owns the paper venue, so fortitude_system is what writes this now.
-- The 0013 loop already granted it select/insert/update as a scoped table; this
-- is here to say so out loud, and is a no-op if it was already true.
grant select, insert, update on order_send_ledger to fortitude_system;
