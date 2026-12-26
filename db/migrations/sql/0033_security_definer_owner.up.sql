-- 0033: SECURITY DEFINER functions are owned by fortitude_definer, not the migrator.
-- Why: see db/migrations/versions/0033_security_definer_owner.py.

-- 1. The role must already exist, in the right shape. The migrator cannot create
--    roles; db/init/00_roles.sql or infra/db/production-roles.sql makes it.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'fortitude_definer') then
    raise exception 'role fortitude_definer does not exist. Locally: make db-reset (db/init/00_roles.sql). Production: run infra/db/production-roles.sql again as the administrator (safe to repeat)';
  end if;
  if exists (select 1 from pg_roles where rolname = 'fortitude_definer'
              and (rolcanlogin or rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication)) then
    raise exception 'fortitude_definer must be NOLOGIN with no superuser, bypassrls, createrole, createdb or replication';
  end if;
  if not pg_has_role('fortitude_definer', 'fortitude_system', 'USAGE') then
    raise exception 'fortitude_definer must inherit fortitude_system (grant fortitude_system to fortitude_definer with inherit true)';
  end if;
  if not pg_has_role(current_user, 'fortitude_definer', case when current_setting('server_version_num')::int >= 160000 then 'SET' else 'MEMBER' end) then
    raise exception '% cannot set role fortitude_definer, so it cannot hand it the functions (grant fortitude_definer to fortitude_migrator with inherit false, set true)', current_user;
  end if;
end
$$;

-- 2. ALTER ... OWNER needs the new owner to hold CREATE on the function's schema.
--    Granted for the move and taken back after: the definer creates nothing.
grant usage, create on schema app to fortitude_definer;

do $$
declare
  f record;
  moved int := 0;
begin
  for f in
    select p.oid::regprocedure as sig
      from pg_proc p
      join pg_namespace n on n.oid = p.pronamespace
     where p.prosecdef
       and p.proowner = current_user::regrole
       and n.nspname not in ('pg_catalog', 'information_schema')
     order by p.proname
  loop
    execute format('alter function %s owner to fortitude_definer', f.sig);
    moved := moved + 1;
  end loop;
  raise notice '0033: % SECURITY DEFINER function(s) now owned by fortitude_definer', moved;

  if exists (select 1 from pg_proc p join pg_namespace n on n.oid = p.pronamespace
              where p.prosecdef and p.proowner <> 'fortitude_definer'::regrole
                and n.nspname not in ('pg_catalog', 'information_schema')) then
    raise exception '0033: a SECURITY DEFINER function is still owned by someone other than fortitude_definer';
  end if;
end
$$;

revoke create on schema app from fortitude_definer;
