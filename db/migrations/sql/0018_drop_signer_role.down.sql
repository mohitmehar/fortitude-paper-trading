-- Put `fortitude_signer` back into the 51 policies 0013 named it in, and
-- restore its grants.
--
-- The role itself is not recreated here, because the up did not drop it: the
-- migrator is `nocreaterole` on purpose, so role lifecycle is an operator
-- concern (see the up, and scripts/drop_signer_role.sql). If an operator has
-- already dropped the role, this downgrade raises - which is the honest
-- outcome, since the state it is trying to restore no longer exists.
--
-- The policy set is reconstructed from 0013's own rule rather than a list of 51
-- names, which is how the up derived it too:
--
--   * every `<table>_owner` policy on a user-scoped table
--   * every `<table>_read` policy on a reference table, but NOT the
--     `<table>_admin_read` ones - those are the admin's and never named the
--     signer
--   * the seven it was named in individually

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'fortitude_signer') then
    raise exception
      'fortitude_signer has been dropped by an operator; 0018 cannot be undone. '
      'Recreate the role as a superuser first (see db/init/00_roles.sql).';
  end if;
end
$$;

do $$
declare
  p record;
  restored integer := 0;
begin
  for p in
    select tablename, policyname, permissive, cmd, qual, with_check, roles
      from pg_policies
     where schemaname = 'public'
       and not ('fortitude_signer' = any(roles))
       and (
         policyname like '%\_owner'
         or (policyname like '%\_read' and policyname not like '%\_admin\_read')
         or policyname in (
           'access_log_read_own_agent',
           'access_log_write_own',
           'audit_events_read_own',
           'audit_events_write_own',
           'kill_switches_visible',
           'risk_checks_pre_send_is_system_only',
           'users_self'
         )
       )
     order by tablename, policyname
  loop
    execute format('drop policy %I on public.%I', p.policyname, p.tablename);

    execute format(
      'create policy %I on public.%I as %s for %s to %s, fortitude_signer %s %s',
      p.policyname,
      p.tablename,
      case when p.permissive = 'RESTRICTIVE' then 'restrictive' else 'permissive' end,
      p.cmd,
      (select string_agg(quote_ident(r), ', ' order by r) from unnest(p.roles) as r),
      case when p.qual is null then '' else 'using (' || p.qual || ')' end,
      case when p.with_check is null then '' else 'with check (' || p.with_check || ')' end
    );

    restored := restored + 1;
  end loop;

  if restored <> 51 then
    raise exception
      'expected to restore 51 policies for fortitude_signer, restored %.', restored;
  end if;
end
$$;

-- 0013's grants for it. venue_connections is not among them: 0015 archived it,
-- and this revision's downgrade runs before that one's.
grant usage on schema app to fortitude_signer;
grant select on risk_checks, trade_cards, orders, kill_switches, instruments
  to fortitude_signer;
grant select, insert, update on order_send_ledger to fortitude_signer;
grant insert, select on audit_events to fortitude_signer;
grant insert, select on access_log to fortitude_signer;
grant select on users to fortitude_signer;
grant select on user_preferences to fortitude_signer;

comment on column audit_events.actor_kind is null;
comment on column access_log.accessor_kind is null;
