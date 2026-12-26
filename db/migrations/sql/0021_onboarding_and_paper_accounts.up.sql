-- Module 3's request (docs/schema-requests/module-3.md): the invite stopwatch,
-- the paper account he chose, and the four narrow functions the api needs
-- before a session exists.
--
-- Lifted from that file's SQL block, which `services/api` is written against
-- and `services/api/tests/pg/` skips without. Three deliberate differences,
-- all of them tightenings, each marked below:
--
--   * `paper_account_resets` gets no UPDATE grant to anyone (the request's own
--     grant list already stopped at INSERT; the triggers make that structural);
--   * the `*_resets` policies are named `_owner` / `_system` to match 0013's
--     pattern exactly, because 0018's downgrade derives its policy set from
--     those suffixes;
--   * `fortitude_signer` appears nowhere. 0018 took it out of all 51 policies
--     and the process is gone.
--
-- **Why SECURITY DEFINER works under forced RLS.** The functions are owned by
-- `fortitude_migrator`, which no policy names - but a Postgres policy applies
-- to every role that is a *member* of the role it names, and
-- `db/init/00_roles.sql` grants `fortitude_system` to the migrator. So the
-- `*_system` policies cover these function bodies, exactly as they cover
-- `app.request_access` from 0006. Production must run that one grant; the
-- roles file says so twice.

-- ---------------------------------------------------------------------------
-- 1. invites.opened_at (spec 03)
-- ---------------------------------------------------------------------------
--
-- The 5-minute goal is measured from the moment the invite page is first
-- opened, not from when the link was sent. Nullable: an invite that was never
-- opened has no time, which is a different fact from "opened at creation".

alter table invites add column if not exists opened_at timestamptz;

comment on column invites.opened_at is
  'G1/spec 03. When the invite page was first opened; stamped once by '
  'app.open_invite and never moved. The 5-minute onboarding goal is measured '
  'from here.';

-- ---------------------------------------------------------------------------
-- 2. paper_accounts and paper_account_resets (G6)
-- ---------------------------------------------------------------------------
--
-- The wallet *balance* is Module 2's (`paper_ledger`, 0022). These two record
-- the amount he chose to start with and every time he started again, which is
-- a different question and the one the settings screen and the daily summary
-- ask.

create table paper_accounts (
  user_id        uuid primary key references users (id) on delete cascade,
  -- R10, rule 1: integer paise. `> 0` because an account with nothing in it
  -- cannot be sized from.
  starting_paise bigint not null check (starting_paise > 0),
  created_at     timestamptz not null default now(),
  last_reset_at  timestamptz,
  reset_count    integer not null default 0 check (reset_count >= 0)
);

comment on table paper_accounts is
  'G6. The virtual rupees he chose to practise with, one row per trader. The '
  'running balance is the sum of paper_ledger (0022); this is the starting '
  'point that balance is measured against.';

-- Append-only: what he reset from, to, and how many open positions it closed.
-- A reset that could be edited afterwards would make the summary's "you
-- started again on the 4th" unfalsifiable.
create table paper_account_resets (
  id               bigint generated always as identity primary key,
  user_id          uuid not null references users (id) on delete cascade,
  at               timestamptz not null default now(),
  old_paise        bigint not null,
  new_paise        bigint not null,
  positions_closed integer not null default 0 check (positions_closed >= 0)
);

create index paper_account_resets_user_idx on paper_account_resets (user_id, at desc);

comment on table paper_account_resets is
  'G6. One row per reset, append-only (app.block_mutation, the shape 0012 uses '
  'for audit_events). Reporting reads it to say when a losing run was wiped, '
  'so it cannot be a row that gets tidied.';

create trigger paper_account_resets_no_change
  before update or delete on paper_account_resets
  for each row execute function app.block_mutation();
create trigger paper_account_resets_no_truncate
  before truncate on paper_account_resets
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- 3. The four SECURITY DEFINER functions (spec 03)
-- ---------------------------------------------------------------------------
--
-- Before a user has a session, `fortitude_app` has no identity, so forced RLS
-- shows it nothing. Four things have to happen in that state, and each is one
-- narrow function - the same shape as `app.request_access` in 0006: fixed
-- columns, no way to read anything the caller was not already entitled to.

create or replace function app.open_invite(p_invite_id uuid, p_code_hash bytea)
  returns table (state text, email text, phone_e164 text, opened_at timestamptz)
  language plpgsql
  security definer
  set search_path = ''
as $$
#variable_conflict use_column
declare
  inv public.invites%rowtype;
  req public.access_requests%rowtype;
  stamped timestamptz;
begin
  select * into inv from public.invites i
   where i.id = p_invite_id and i.code_hash = p_code_hash;
  if not found then
    return query select 'unknown'::text, null::text, null::text, null::timestamptz;
    return;
  end if;
  if inv.used_at is not null then
    return query select 'used'::text, null::text, null::text, null::timestamptz;
    return;
  end if;
  if inv.expires_at <= now() then
    return query select 'expired'::text, null::text, null::text, null::timestamptz;
    return;
  end if;

  select * into req from public.access_requests r where r.id = inv.access_request_id;
  update public.invites i set opened_at = coalesce(i.opened_at, now())
   where i.id = inv.id
  returning i.opened_at into stamped;

  return query select 'ok'::text, req.email::text, req.phone_e164, stamped;
end;
$$;

comment on function app.open_invite(uuid, bytea) is
  'G1. Checks an invite link with no session in hand, stamps opened_at the '
  'first time, and returns the contact the api masks for display. An unknown, '
  'used or expired link returns a state and no contact, so the function cannot '
  'be used to enumerate invites.';

create or replace function app.redeem_invite(p_invite_id uuid, p_code_hash bytea)
  returns uuid
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  inv public.invites%rowtype;
  req public.access_requests%rowtype;
  existing public.users%rowtype;
  new_id uuid;
begin
  select * into inv from public.invites i
   where i.id = p_invite_id and i.code_hash = p_code_hash
     and i.used_at is null and i.expires_at > now()
   for update;
  if not found then
    return null;
  end if;
  if inv.user_id is not null then
    return inv.user_id;
  end if;

  select * into req from public.access_requests r where r.id = inv.access_request_id;

  select * into existing from public.users u
   where (req.email is not null and u.email = req.email)
      or (req.phone_e164 is not null and u.phone_e164 = req.phone_e164)
   limit 1;
  if found then
    -- A revoked trader is not let back in by an old invite.
    if existing.status <> 'active' then
      return null;
    end if;
    new_id := existing.id;
  else
    insert into public.users (display_name, email, phone_e164)
    values (req.display_name, req.email, req.phone_e164)
    returning id into new_id;
  end if;

  update public.invites set user_id = new_id where id = inv.id;
  update public.access_requests set user_id = new_id where id = req.id;
  return new_id;
end;
$$;

comment on function app.redeem_invite(uuid, bytea) is
  'G1. Creates his users row from the approved request, or finds it, and links '
  'the invite. sign_in_codes.user_id is NOT NULL, so the user has to exist '
  'before the first code can be stored.';

create or replace function app.find_sign_in_target(p_email citext, p_phone text)
  returns uuid
  language sql
  security definer
  stable
  set search_path = ''
as $$
  select u.id from public.users u
   where u.status = 'active'
     and ((p_email is not null and u.email = p_email)
       or (p_phone is not null and u.phone_e164 = p_phone))
   limit 1
$$;

comment on function app.find_sign_in_target(citext, text) is
  'G2. Email or phone to the id of an active user, else null. A revoked or '
  'unknown contact returns the same null, so the sign-in screen cannot be '
  'used to find out who has an account.';

create or replace function app.issue_invite(p_request_id uuid, p_admin_id uuid, p_code_hash bytea)
  returns table (invite_id uuid, display_name text, email text, phone_e164 text)
  language plpgsql
  security definer
  set search_path = ''
as $$
#variable_conflict use_column
declare
  req public.access_requests%rowtype;
  new_invite uuid;
begin
  if not exists (
    select 1 from public.users u
     where u.id = p_admin_id and u.role = 'admin' and u.status = 'active'
  ) then
    raise exception 'only an active admin can issue an invite'
      using errcode = 'insufficient_privilege';
  end if;

  select * into req from public.access_requests r where r.id = p_request_id for update;
  if not found or req.status = 'declined' then
    return;
  end if;

  if req.status = 'pending' then
    update public.access_requests
       set status = 'approved', decided_by = p_admin_id, decided_at = now()
     where id = req.id;
  end if;

  -- A re-issue replaces the old link rather than leaving two live ones.
  update public.invites set expires_at = now()
   where access_request_id = req.id and used_at is null and expires_at > now();

  insert into public.invites (code_hash, access_request_id, created_by)
  values (p_code_hash, req.id, p_admin_id)
  returning id into new_invite;

  return query select new_invite, req.display_name, req.email::text, req.phone_e164;
end;
$$;

comment on function app.issue_invite(uuid, uuid, bytea) is
  'G1/G11. Approves a request (or re-issues for an approved one), expires any '
  'older unused invite and inserts the new one. The admin check is inside the '
  'function because SECURITY DEFINER means the caller''s own privileges are '
  'not what stops it.';

revoke all on function app.open_invite(uuid, bytea) from public;
revoke all on function app.redeem_invite(uuid, bytea) from public;
revoke all on function app.find_sign_in_target(citext, text) from public;
revoke all on function app.issue_invite(uuid, uuid, bytea) from public;
grant execute on function app.open_invite(uuid, bytea) to fortitude_app;
grant execute on function app.redeem_invite(uuid, bytea) to fortitude_app;
grant execute on function app.find_sign_in_target(citext, text) to fortitude_app;
-- Only the admin role. `fortitude_app` must not be able to mint an invite.
grant execute on function app.issue_invite(uuid, uuid, bytea) to fortitude_admin;

-- ---------------------------------------------------------------------------
-- Rule 7: forced RLS and a policy on both new tables, in the same revision
-- ---------------------------------------------------------------------------
--
-- 0013's user-scoped pattern, minus the retired signer role.

alter table paper_accounts enable row level security;
alter table paper_accounts force row level security;

create policy paper_accounts_owner on paper_accounts for all
  to fortitude_app, fortitude_agent
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());
create policy paper_accounts_system on paper_accounts for all to fortitude_system
  using (true) with check (true);

grant select, insert, update on paper_accounts to fortitude_app, fortitude_system;
-- Read-only, own row only (the owner policy above). The agent sizes against
-- the wallet it is trading; it never changes it.
grant select on paper_accounts to fortitude_agent;

alter table paper_account_resets enable row level security;
alter table paper_account_resets force row level security;

create policy paper_account_resets_owner on paper_account_resets for all
  to fortitude_app, fortitude_agent
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());
create policy paper_account_resets_system on paper_account_resets for all to fortitude_system
  using (true) with check (true);

-- No UPDATE and no DELETE to anyone: the triggers above refuse both anyway,
-- and a grant that only a trigger stops invites the question of why it exists.
grant select, insert on paper_account_resets to fortitude_app, fortitude_system;
grant select on paper_account_resets to fortitude_agent;
