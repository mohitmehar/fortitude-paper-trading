-- Drop every policy this revision created and turn RLS back off, so that
-- 0012's down and everything below it can touch the tables again.
--
-- The loop reads the catalogue rather than a list: a policy added by hand
-- during an incident should also come off, and `pg_policy` knows about it
-- while a hard-coded list would not.

drop view if exists admin_user_health;

do $$
declare
  rec record;
begin
  for rec in
    select n.nspname as schema_name, c.relname as table_name, p.polname as policy_name
      from pg_policy p
      join pg_class c on c.oid = p.polrelid
      join pg_namespace n on n.oid = c.relnamespace
     where n.nspname = 'public'
  loop
    execute format('drop policy %I on %I.%I',
                   rec.policy_name, rec.schema_name, rec.table_name);
  end loop;

  for rec in
    select c.relname as table_name
      from pg_class c
      join pg_namespace n on n.oid = c.relnamespace
     where n.nspname = 'public'
       and c.relkind in ('r', 'p')
       and c.relrowsecurity
  loop
    execute format('alter table %I no force row level security', rec.table_name);
    execute format('alter table %I disable row level security', rec.table_name);
  end loop;

  -- Privileges go with them. A table with RLS off and a SELECT grant still
  -- standing is readable by every role, which is the one state a downgrade
  -- must not leave behind.
  for rec in
    select c.relname as table_name
      from pg_class c
      join pg_namespace n on n.oid = c.relnamespace
     where n.nspname = 'public'
       and c.relkind in ('r', 'p')
  loop
    execute format(
      'revoke all on %I from fortitude_app, fortitude_admin, fortitude_system, '
      'fortitude_agent, fortitude_signer',
      rec.table_name);
  end loop;
end
$$;
