-- Put key custody back exactly as 0007, 0012 and 0013 left it.
--
-- CI runs up, down, up, so this is not decoration: it has to restore the
-- columns, the trigger, the policies, the grants and the view, or the second
-- `up` fails on something that is already there or still missing.

drop view if exists admin_user_health;

-- ---------------------------------------------------------------------------
-- Back to public, under their original names
-- ---------------------------------------------------------------------------

-- Move first, rename second - the mirror of the up, and for the same reason:
-- renaming inside `archive` first would collide with the Kisa tables there.
-- Constraints and indexes get their names back too, or the second `up` would
-- try to rename `fortitude_venue_connections_pkey` to
-- `fortitude_fortitude_venue_connections_pkey`.

do $$
declare
  spec record;
  item record;
begin
  for spec in
    select * from (values ('venue_connections'), ('whatsapp_links')) as t(name)
  loop
    execute format('alter table archive.%I set schema public',
                   'fortitude_' || spec.name);
    execute format('alter table public.%I rename to %I',
                   'fortitude_' || spec.name, spec.name);

    for item in
      execute format(
        'select conname as n from pg_constraint where conrelid = %L::regclass',
        'public.' || spec.name)
    loop
      if item.n like 'fortitude\_%' then
        execute format('alter table public.%I rename constraint %I to %I',
                       spec.name, item.n, substr(item.n, length('fortitude_') + 1));
      end if;
    end loop;

    for item in
      execute format(
        'select indexname as n from pg_indexes
          where schemaname = ''public'' and tablename = %L', spec.name)
    loop
      if item.n like 'fortitude\_%' then
        execute format('alter index public.%I rename to %I',
                       item.n, substr(item.n, length('fortitude_') + 1));
      end if;
    end loop;
  end loop;
end
$$;

-- 0007's and 0012's own words back on them, so up/down/up leaves no trace.
comment on table venue_connections is
  'G9. A trade-only key on a Delta sub-account. Only services/signer may '
  'decrypt it (R2); the api sees status columns and key_hint.';

comment on table whatsapp_links is
  'G12, R15. WhatsApp carries alerts and the STOP word. An approval, a mandate '
  'change or a key never arrives this way and is refused if it does.';

-- ---------------------------------------------------------------------------
-- 0013's policies and grants
-- ---------------------------------------------------------------------------

create policy venue_connections_owner on venue_connections for all
  to fortitude_app, fortitude_agent, fortitude_signer
  using (user_id = app.current_user_id())
  with check (user_id = app.current_user_id());

create policy venue_connections_system on venue_connections for all
  to fortitude_system using (true) with check (true);

grant select, insert, update on venue_connections to fortitude_app;
grant select, insert, update on venue_connections to fortitude_system;

create policy whatsapp_links_owner on whatsapp_links for all
  to fortitude_app, fortitude_agent, fortitude_signer
  using (user_id = app.current_user_id())
  with check (user_id = app.current_user_id());

create policy whatsapp_links_system on whatsapp_links for all
  to fortitude_system using (true) with check (true);

grant select, insert, update on whatsapp_links to fortitude_app;
grant select, insert, update on whatsapp_links to fortitude_system;

-- The signer's narrow reach (0013, "The signer's grants").
grant select on venue_connections to fortitude_signer;
grant update (status, verified_at, last_check_at, rights_reported, ip_whitelist_ok)
  on venue_connections to fortitude_signer;

-- The admin's status-columns-only reach (0013, "The admin's grants").
create policy venue_connections_admin_read on venue_connections for select
  to fortitude_admin using (true);

grant select (
  id, user_id, venue, env, label, key_hint, status, sub_account_check,
  rights_reported, ip_whitelist_ok, verified_at, last_check_at, revoked_at,
  version, created_at
) on venue_connections to fortitude_admin;

-- ---------------------------------------------------------------------------
-- 0007's consent trigger (G4)
-- ---------------------------------------------------------------------------

create or replace function app.require_terms_consent() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if not exists (
    select 1 from public.consents
     where user_id = new.user_id and kind = 'terms'
  ) then
    raise exception 'G4: terms must be accepted before a venue key is stored'
      using errcode = 'restrict_violation';
  end if;
  return new;
end;
$$;

create trigger venue_connections_require_consent
  before insert on venue_connections
  for each row execute function app.require_terms_consent();

-- ---------------------------------------------------------------------------
-- 0009's foreign keys from the order path
-- ---------------------------------------------------------------------------

alter table orders
  add column venue_connection_id uuid references venue_connections (id);
alter table positions
  add column venue_connection_id uuid references venue_connections (id);

-- ---------------------------------------------------------------------------
-- 0013's view, with the key lifecycle back on it
-- ---------------------------------------------------------------------------

create view admin_user_health
  with (security_invoker = true)
as
select
  u.id              as user_id,
  u.email,
  u.display_name,
  u.status          as user_status,
  u.role            as user_role,
  u.created_at,
  vc.env,
  vc.status         as key_status,
  vc.sub_account_check,
  vc.ip_whitelist_ok,
  vc.verified_at,
  vc.last_check_at
from users u
left join venue_connections vc on vc.user_id = u.id;

comment on view admin_user_health is
  'G11/S31. What the admin screens show: who exists, whether their key '
  'verified, whether their IP is whitelisted. No ciphertext, because the '
  'column-level grant on venue_connections does not reach it.';

grant select on admin_user_health to fortitude_admin;
