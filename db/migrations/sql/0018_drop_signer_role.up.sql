-- Take `fortitude_signer` out of every policy and revoke every privilege it
-- holds. Spec 01 asks for five roles and lists them: migrator, app, agent,
-- system, admin.
--
-- The role was a trust boundary (handover 5.1, TB3): the signer read the
-- intent's user from the intent itself, so a forged intent found no rows, and
-- its grants were short on purpose. With the process deleted in this module and
-- `venue_connections` archived in 0015, the role is a login that nothing uses
-- and that still appears in 51 row-level-security policies. A role named in a
-- policy is not inert - it is a standing answer to "who may read this", kept
-- alive for a process that no longer exists.
--
-- **This revision does not run `DROP ROLE`, and cannot.** `fortitude_migrator`
-- is created `nocreaterole` (db/init/00_roles.sql, deliberately: "belt and
-- braces"), and Postgres only lets a role with CREATEROLE and ADMIN on the
-- target drop it. Giving Alembic CREATEROLE to tidy up a dead role would widen
-- the migrator's powers permanently to save an operator one command, so the
-- split is:
--
--   * this revision removes everything the role can reach, which is the part
--     that matters and the part the migrator is entitled to do;
--   * the `DROP ROLE` itself is one superuser command, in
--     `scripts/drop_signer_role.sql`, and `db/init/00_roles.sql` no longer
--     creates the role on a database that does not already have it.
--
-- Note that 0013 *names* the role, so a fresh database still has to have it
-- when that revision runs - which is why 00_roles.sql creates it when the
-- revisions that need it have not yet been applied, and why this one cannot
-- simply be folded backwards into 0013.
--
-- **Postgres will not let a policy lose its last role,** and would not let the
-- role be dropped while a policy names it either. So the 51 policies are
-- rebuilt without it. They are rebuilt *from the catalogue* rather than from a
-- list copied out of 0013: the point is to subtract one role and change nothing
-- else, and re-deriving each policy's own `USING` and `WITH CHECK` from
-- `pg_policies` is the only way to be sure of that. A transcription of 35
-- predicates would be 35 chances to quietly widen one.

do $$
declare
  p record;
  remaining text;
  touched integer := 0;
begin
  for p in
    select tablename, policyname, permissive, cmd, qual, with_check, roles
      from pg_policies
     where schemaname = 'public'
       and 'fortitude_signer' = any(roles)
     order by tablename, policyname
  loop
    select string_agg(quote_ident(r), ', ' order by r)
      into remaining
      from unnest(p.roles) as r
     where r <> 'fortitude_signer';

    execute format('drop policy %I on public.%I', p.policyname, p.tablename);

    -- A policy the signer was the *only* role for would have no one left to
    -- apply to, and `create policy ... to` needs at least one role. There are
    -- none today; dropping it is the right answer if there ever is.
    if remaining is not null then
      execute format(
        'create policy %I on public.%I as %s for %s to %s %s %s',
        p.policyname,
        p.tablename,
        case when p.permissive = 'RESTRICTIVE' then 'restrictive' else 'permissive' end,
        p.cmd,
        remaining,
        case when p.qual is null then '' else 'using (' || p.qual || ')' end,
        case when p.with_check is null then '' else 'with check (' || p.with_check || ')' end
      );
    end if;

    touched := touched + 1;
  end loop;

  -- 0013 created these; if the number has moved, something changed the policy
  -- set between then and now and this revision should be read again rather
  -- than trusted.
  if touched <> 51 then
    raise exception
      'expected 51 policies naming fortitude_signer, rebuilt %. Read 0018 again.',
      touched;
  end if;
end
$$;

-- ---------------------------------------------------------------------------
-- Privileges
-- ---------------------------------------------------------------------------
--
-- `DROP OWNED BY` is the documented way round: it removes every privilege
-- granted to the role and every object it owns. It owns nothing - no runtime
-- role owns a table, which is rule 7 and is asserted by db/tests/test_rls.py -
-- so in practice this is the grants, including the column-level ones 0013 gave
-- it on venue_connections before 0015 archived that table.
--
-- The role's CONNECT on the database stays: that is granted in
-- db/init/00_roles.sql, which the migrator did not write and does not own.
-- After this revision the role can still open a connection and sees nothing at
-- all through it, which is the same position every role is in before 0013
-- runs.

revoke all on all tables in schema public from fortitude_signer;
revoke all on all sequences in schema public from fortitude_signer;
revoke all on schema public from fortitude_signer;
revoke all on schema app from fortitude_signer;

drop owned by fortitude_signer;

-- ---------------------------------------------------------------------------
-- What deliberately does NOT change
-- ---------------------------------------------------------------------------
--
-- `audit_events.actor_kind` and `access_log.accessor_kind` still allow
-- 'signer'. That is not an oversight.
--
-- Those two tables are append-only by trigger, for every role including the
-- owner (rule 6, and db/tests/test_append_only.py). No row in them can ever be
-- updated, so a row written by the signer before the pivot keeps
-- actor_kind = 'signer' for as long as the table exists. A CHECK constraint
-- that excluded the value would be a constraint the table's own history
-- violates - it would pass on an empty database and fail on the founder's.
--
-- An append-only log's enum has to stay a superset of what was ever written.
-- Nothing can write 'signer' now because nothing runs as the signer, which is
-- the part that actually matters.

comment on column audit_events.actor_kind is
  'Includes ''signer'' for rows written before the paper-trading pivot. This '
  'table is append-only, so history cannot be rewritten and the enum stays a '
  'superset of it. Nothing writes ''signer'' now: the role is gone (0018).';

comment on column access_log.accessor_kind is
  'Includes ''signer'' for rows written before the paper-trading pivot. See '
  'audit_events.actor_kind.';
