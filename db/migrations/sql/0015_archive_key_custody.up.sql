-- Retire the two tables the paper-trading pivot makes meaningless:
-- `venue_connections` and `whatsapp_links`. ADR 0005 is the decision.
--
-- `venue_connections` held an envelope-encrypted venue trading key with the KMS
-- ARN that wrapped it and a verification lifecycle. There is no key: Fortitude
-- reads the venue's public endpoints and fills orders itself. Every column on
-- that table is about custody of something we do not have.
--
-- `whatsapp_links` held a phone number and the HMAC of a linking code. WhatsApp
-- is out of the beta.
--
-- **Archived, not dropped**, the same way 0004 retired the Kisa model: the
-- founder's own rows are in there, the brief says delete nothing, and a column
-- we turn out to need is a `select` away instead of a restore away.
--
-- **Why the names gain a prefix.** `archive.venue_connections` is already
-- taken - 0004 moved the *Kisa* table of that name there, which held one
-- read-only credential blob per venue. Two different models cannot share one
-- name in one schema, so everything this revision and the next retire goes in
-- as `fortitude_<name>`. That also leaves a reader able to tell the Kisa-era
-- archive from the pivot-era archive at a glance, which `archive.paper_fills`
-- (Kisa) sitting beside `archive.fortitude_paper_fills` (ours) is going to need.

-- ---------------------------------------------------------------------------
-- Things that point at venue_connections, innermost first
-- ---------------------------------------------------------------------------

-- The admin view joins it. Dropped and recreated below without the key columns:
-- "did their key verify" is not a question that exists any more.
drop view if exists admin_user_health;

-- G4 enforced "terms accepted before a key is stored" as a trigger, because the
-- order mattered legally and a missed branch in the API would be a silent
-- failure. With no key to store there is no insert to guard. The consent row
-- itself still matters and `consents` is untouched - what goes is the trigger
-- that fired on a table nothing writes any more.
drop trigger if exists venue_connections_require_consent on venue_connections;
drop function if exists app.require_terms_consent();

-- Two foreign keys from the order path. A paper order belongs to no venue
-- connection, so the column is not merely unused - a non-null value in it would
-- be a lie about where the order went.
alter table orders drop column if exists venue_connection_id;
alter table positions drop column if exists venue_connection_id;

-- ---------------------------------------------------------------------------
-- Shut off access before the move
-- ---------------------------------------------------------------------------
--
-- Policies and grants follow a table through SET SCHEMA, and the archive schema
-- is meant to be unreachable by every runtime role (0004: "no Fortitude code
-- understands these tables, so reading one is a bug rather than a judgement
-- call"). Dropping them here rather than relying on the schema-level revoke
-- means the privilege is gone at the table too, which is what
-- db/tests/test_migrations.py asserts about the archive schema.

drop policy if exists venue_connections_owner on venue_connections;
drop policy if exists venue_connections_system on venue_connections;
drop policy if exists venue_connections_admin_read on venue_connections;

revoke all on venue_connections from
  fortitude_app, fortitude_admin, fortitude_system, fortitude_agent, fortitude_signer;

drop policy if exists whatsapp_links_owner on whatsapp_links;
drop policy if exists whatsapp_links_system on whatsapp_links;

revoke all on whatsapp_links from
  fortitude_app, fortitude_admin, fortitude_system, fortitude_agent, fortitude_signer;

-- ---------------------------------------------------------------------------
-- Move them
-- ---------------------------------------------------------------------------

-- **Rename the table AND everything hanging off it, then move.** Three things
-- about this that each cost a failed migration to learn:
--
--   1. `SET SCHEMA` before the rename collides with the Kisa
--      `archive.venue_connections` that 0004 put there.
--   2. `ALTER TABLE ... RENAME TO` does not rename the table's constraints or
--      indexes, and `venue_connections_pkey` and `venue_connections_user_id_fkey`
--      are *also* already taken in `archive` by the Kisa table.
--   3. Renaming a primary-key or unique constraint renames its backing index
--      with it, so constraints go first and only the leftover indexes need a
--      second pass.
--
-- Done as a loop over the catalogue rather than a list of names, because a list
-- is the thing that goes stale: this renames whatever is actually attached,
-- which is also what makes the down migration's mirror image reliable.

do $$
declare
  spec record;
  item record;
begin
  for spec in
    select * from (values ('venue_connections'), ('whatsapp_links')) as t(name)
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
      -- Already carried along by its constraint, if it had one.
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

comment on table archive.fortitude_venue_connections is
  'Retired by the paper-trading pivot (ADR 0005). Held an envelope-encrypted '
  'venue trading key; there is no key any more. Read-only, no runtime grant.';

comment on table archive.fortitude_whatsapp_links is
  'Retired by the paper-trading pivot (ADR 0005). WhatsApp is out of the beta.';

-- Belt and braces, as in 0004: the schema-level revoke does not reach a table
-- that arrived after it ran.
revoke all on archive.fortitude_venue_connections from public;
revoke all on archive.fortitude_whatsapp_links from public;

-- ---------------------------------------------------------------------------
-- admin_user_health, without the key lifecycle
-- ---------------------------------------------------------------------------
--
-- security_invoker as before: the view runs with the privileges and the
-- policies of whoever selects from it, not of the migrator that owns it.
-- Without it a view is a way around RLS, which is the opposite of what this one
-- is for.

create view admin_user_health
  with (security_invoker = true)
as
select
  u.id          as user_id,
  u.email,
  u.display_name,
  u.status      as user_status,
  u.role        as user_role,
  u.created_at
from users u;

comment on view admin_user_health is
  'G11/S31. What the admin screens show. The key columns went with '
  'venue_connections in the pivot: there is no key to verify, no sub-account '
  'to check and no IP to whitelist, because nothing signs a venue request.';

grant select on admin_user_health to fortitude_admin;
