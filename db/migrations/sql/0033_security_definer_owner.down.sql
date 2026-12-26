-- 0033 down: give the SECURITY DEFINER functions back to the migrator.
--
-- Taking ownership back needs the migrator to hold fortitude_definer's
-- privileges. Locally and in CI it does (db/init/00_roles.sql). In production it
-- holds SET only, so this fails with "must be owner"; there, an administrator runs
-- this file. Going down in production also brings the sign-in bug back.

do $$
declare
  f record;
begin
  for f in
    select p.oid::regprocedure as sig
      from pg_proc p
     where p.prosecdef and p.proowner = 'fortitude_definer'::regrole
     order by p.proname
  loop
    execute format('alter function %s owner to fortitude_migrator', f.sig);
  end loop;
end
$$;

revoke usage on schema app from fortitude_definer;
