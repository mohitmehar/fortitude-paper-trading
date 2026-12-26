-- The login roles. LOCAL AND CI ONLY.
--
-- In production these are created once by hand with real passwords from SSM;
-- this file exists so `make dev` and CI get the same role set without anyone
-- remembering the CREATE ROLE statements. docker-compose mounts db/init/ into
-- the postgres image's entrypoint; scripts/dev.mjs runs it against the local
-- service.
--
-- The roles are a trust boundary, not an organisational nicety (handover 5.1,
-- TB2). Each service connects as exactly one of them and RLS does the rest:
--
--   fortitude_migrator  Alembic only. Owns every object, so it bypasses RLS as
--                       the owner - which is why it is never used at runtime.
--   fortitude_app       the api, user-scoped by app.current_user_id()
--   fortitude_admin     the api's /v1/admin routes, read-mostly across users
--   fortitude_system    engine, worker, notifier: deterministic services with
--                       no free-text user input, so cross-user USING (true)
--   fortitude_agent     the agent, user-scoped, and may only insert a card
--                       with status 'proposed'
--
-- That is the five spec 01 asks for. **fortitude_signer is a sixth, and it is
-- retired.** It is still created below, and has to be: revision 0013 names it
-- in 51 policies, so a fresh database cannot get as far as 0018 - the revision
-- that takes it back out of all of them - without it existing first. After
-- `make migrate` the role holds no privilege and appears in no policy, and
-- `scripts/drop_signer_role.sql` removes it altogether. Nothing connects as it:
-- the signer process was deleted with the paper-trading pivot (ADR 0005).
--
-- NO runtime role gets BYPASSRLS or owns a table. That is asserted by
-- db/tests/test_rls.py, not just intended here. Passwords are the dev ones from
-- .env.example and reach nothing but a localhost instance.

\set ON_ERROR_STOP on

do $$
declare
  spec record;
begin
  for spec in
    select * from (values
      ('fortitude_migrator', 'dev_migrator_pw'),
      ('fortitude_app',      'dev_app_pw'),
      ('fortitude_admin',    'dev_admin_pw'),
      ('fortitude_system',   'dev_system_pw'),
      ('fortitude_agent',    'dev_agent_pw'),
      ('fortitude_signer',   'dev_signer_pw')
    ) as t(role_name, password)
  loop
    if not exists (select 1 from pg_roles where rolname = spec.role_name) then
      execute format('create role %I login password %L', spec.role_name, spec.password);
      raise notice 'created role %', spec.role_name;
    else
      -- Idempotent: re-running must not drift the password away from .env.
      execute format('alter role %I login password %L', spec.role_name, spec.password);
    end if;

    -- Belt and braces. A role created by hand with BYPASSRLS would make every
    -- RLS policy decorative, and the mistake would not show up in a test that
    -- only checks policies exist.
    execute format(
      'alter role %I nobypassrls nosuperuser nocreatedb nocreaterole noreplication',
      spec.role_name
    );
  end loop;
end
$$;

-- The migrator owns the schema; everyone else is granted what they need by the
-- migrations themselves (0009_rls_policies_and_grants). Until F3 runs, these
-- roles can connect and see nothing, which is the correct starting point.
do $$
begin
  if exists (select 1 from pg_database where datname = current_database()) then
    execute format('grant connect on database %I to %s', current_database(),
                   'fortitude_migrator, fortitude_app, fortitude_admin, '
                   'fortitude_system, fortitude_agent, fortitude_signer');
    -- CREATE on the database, not just on the schema: the first migration
    -- installs citext (case-insensitive email) and pgcrypto. Both are trusted
    -- extensions in Postgres 13+, so a non-superuser with database CREATE can
    -- install them. In production a DBA installs them once and the migration's
    -- `if not exists` makes it a no-op.
    execute format('grant create on database %I to fortitude_migrator',
                   current_database());
  end if;
end
$$;

-- The migrator may BECOME fortitude_system, and that is the only way it can
-- touch data at all.
--
-- FORCE ROW LEVEL SECURITY applies to the table owner too, and no policy names
-- fortitude_migrator, so the owner can create a table and cannot read or write
-- one. That is the intended shape — it is what db/tests/test_rls.py asserts —
-- but a seed revision or a backfill does have to write rows. Membership here
-- means such a migration says `set local role fortitude_system` in plain sight
-- and resets afterwards (see 0014_seed_reference.up.sql), instead of the
-- alternative, which is turning FORCE off for a moment and hoping every path
-- turns it back on.
--
-- It grants no new power: anything holding the migrator's password already
-- owns the tables and could ALTER the policies outright.
--
-- PRODUCTION: this file does not run there. The DBA who creates the six roles
-- by hand must also run this one grant, or `make migrate` will fail on the
-- first revision that writes a row.
grant fortitude_system to fortitude_migrator;

-- The other four memberships are FOR LOCAL AND CI ONLY. Do not grant these in
-- production.
--
-- db/tests/test_rls.py and test_append_only.py have to act as each runtime
-- role in turn, inside one transaction that is rolled back at the end. The
-- alternative is a connection per role, which means committing the fixtures so
-- the other connection can see them — and a test suite that commits leaves
-- rows behind and cannot run twice.
--
-- In production the migrator must NOT be able to become fortitude_signer:
-- "the migrator password can read every user's key ciphertext" is a worse
-- position than "the migrator password can alter the schema", even though the
-- second could lead to the first. Here the database holds nothing but test
-- data.
grant fortitude_app, fortitude_admin, fortitude_agent, fortitude_signer
  to fortitude_migrator;

-- fortitude_definer: the owner of the SECURITY DEFINER functions (migration
-- 0033). NOLOGIN - nothing connects as it - and no BYPASSRLS; it reaches rows
-- only by inheriting fortitude_system's policies, which is what those function
-- bodies need. Production creates it the same way in infra/db/production-roles.sql,
-- where the migrator's membership is SET-only (inherit false); here it inherits,
-- like the other local memberships above, so `alembic downgrade` can hand the
-- functions back.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'fortitude_definer') then
    create role fortitude_definer nologin;
    raise notice 'created role fortitude_definer';
  end if;
  alter role fortitude_definer nologin nobypassrls nosuperuser nocreatedb nocreaterole noreplication;
end
$$;
grant fortitude_system to fortitude_definer;
grant fortitude_definer to fortitude_migrator;

-- R7, step one: nothing is readable by default. The first migration repeats
-- this so a fresh production database gets it too.
revoke all on schema public from public;
grant usage on schema public to fortitude_app, fortitude_admin, fortitude_system,
  fortitude_agent, fortitude_signer;
grant all on schema public to fortitude_migrator;
