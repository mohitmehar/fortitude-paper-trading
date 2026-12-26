-- Back to `signer_ledger`, with 0007's column name and operation set.

alter table order_send_ledger drop constraint order_send_ledger_operation_known;

alter table order_send_ledger rename column operation to rpc;
alter table order_send_ledger rename to signer_ledger;

do $$
declare
  item record;
begin
  for item in
    select conname as n from pg_constraint
     where conrelid = 'public.signer_ledger'::regclass
       and conname like 'order\_send\_ledger\_%'
  loop
    execute format('alter table public.signer_ledger rename constraint %I to %I',
                   item.n, 'signer_ledger_' || substr(item.n, length('order_send_ledger_') + 1));
  end loop;

  for item in
    select indexname as n from pg_indexes
     where schemaname = 'public' and tablename = 'signer_ledger'
       and indexname like 'order\_send\_ledger\_%'
  loop
    execute format('alter index public.%I rename to %I',
                   item.n, 'signer_ledger_' || substr(item.n, length('order_send_ledger_') + 1));
  end loop;

  for item in
    select policyname as n from pg_policies
     where schemaname = 'public' and tablename = 'signer_ledger'
       and policyname like 'order\_send\_ledger\_%'
  loop
    execute format('alter policy %I on public.signer_ledger rename to %I',
                   item.n, 'signer_ledger_' || substr(item.n, length('order_send_ledger_') + 1));
  end loop;
end
$$;

alter table signer_ledger
  add constraint signer_ledger_rpc_check check (
    rpc in ('place_bracket', 'cancel_order', 'replace_stop',
            'close_position', 'read_positions', 'read_wallet',
            'read_fills', 'set_leverage', 'verify_key')
  );

comment on table signer_ledger is null;
comment on column signer_ledger.client_order_id is null;
