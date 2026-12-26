-- Access: G1, G2, G4, G5. Handover 5.2, "Access".
--
-- Five inherited tables are altered rather than recreated, because they are
-- the same thing under a different product: a user, an invite, a request to be
-- let in, a one-time code, a session. Two are new.
--
-- Enum types become `text` with a CHECK, per the convention in 5.2 — adding a
-- value to a CHECK is one ALTER, whereas an enum type cannot have a value
-- removed at all.

-- ---------------------------------------------------------------------------
-- users
-- ---------------------------------------------------------------------------

alter table users rename column phone to phone_e164;

comment on column users.phone_e164 is
  'E.164 with the country code, e.g. +919812345678. WhatsApp and the sign-in '
  'code both need the canonical form, so it is not stored as typed.';

-- 'pending' goes. In Fortitude a `users` row is created *by* an approval, so a
-- pending user is an `access_requests` row and not a user at all. An inherited
-- pending row becomes 'revoked': it cannot sign in, which is what pending
-- meant, and the admin can approve it again.
alter table users alter column status drop default;
alter table users alter column status type text using status::text;
update users set status = 'revoked' where status = 'pending';
alter table users alter column status set default 'active';
alter table users add constraint users_status_known check (status in ('active', 'revoked'));

alter table users add column role text not null default 'user';
alter table users add constraint users_role_known check (role in ('user', 'admin'));

comment on column users.role is
  'G11. `admin` reaches /v1/admin/* through the fortitude_admin database role; '
  'this column is what the api checks before it opens that connection.';

create index users_role_idx on users (role) where role = 'admin';

-- ---------------------------------------------------------------------------
-- access_requests
-- ---------------------------------------------------------------------------

alter table access_requests rename column phone to phone_e164;
alter table access_requests rename column requested_at to created_at;

-- This CHECK has to go first. Its expression was compiled against the enum
-- type, so `ALTER COLUMN … TYPE text` rebuilds it as `text = request_status`
-- and Postgres refuses: "operator does not exist". It comes back below,
-- unchanged in meaning, compiled against text.
alter table access_requests drop constraint decided_requests_have_a_timestamp;

alter table access_requests alter column status drop default;
alter table access_requests alter column status type text using status::text;
alter table access_requests alter column status set default 'pending';
alter table access_requests
  add constraint access_requests_status_known
  check (status in ('pending', 'approved', 'declined'));
alter table access_requests
  add constraint decided_requests_have_a_timestamp
  check ((status = 'pending') = (decided_at is null));

alter table access_requests add column note text;

comment on column access_requests.note is
  'What he typed when he asked to be let in. Free text, shown to the admin on '
  'S03 and never fed to a model.';

-- Both enum types are now unused.
drop type user_status;
drop type request_status;

-- ---------------------------------------------------------------------------
-- invites
-- ---------------------------------------------------------------------------

alter table invites rename column token_hash to code_hash;

comment on column invites.code_hash is
  'HMAC-SHA256 of the invite code under OTP_PEPPER. The code itself is in the '
  'link we send and is never stored (R9).';

alter table invites add column access_request_id uuid references access_requests (id);
alter table invites add column user_id uuid references users (id) on delete cascade;
alter table invites add column used_at timestamptz;

-- The inherited invite was a beta link several people could use. G1 is one
-- invite per approved request, so the counters go and single use is the shape
-- of the table rather than a rule written down somewhere.
alter table invites drop constraint invites_not_overused;
alter table invites drop column max_uses;
alter table invites drop column used_count;
alter table invites drop column label;

-- 72 hours (handover 5.2). An invite with no expiry is a permanent key.
update invites set expires_at = created_at + interval '72 hours' where expires_at is null;
alter table invites alter column expires_at set not null;
alter table invites alter column expires_at set default (now() + interval '72 hours');

create index invites_unused_idx on invites (expires_at) where used_at is null;

-- ---------------------------------------------------------------------------
-- sign_in_codes
-- ---------------------------------------------------------------------------

alter table sign_in_codes rename column attempt_count to attempts;

alter table sign_in_codes add column channel text not null default 'email';
alter table sign_in_codes
  add constraint sign_in_codes_channel_known check (channel in ('email', 'phone'));

-- 5 attempts, 10-minute TTL (handover 5.2). The TTL is set by the writer; the
-- attempt ceiling is a constraint, because an off-by-one in the API would
-- otherwise turn a 6-digit code into something brute-forceable.
alter table sign_in_codes
  add constraint sign_in_codes_attempt_ceiling check (attempts <= 5);

-- ---------------------------------------------------------------------------
-- consents (G4)
-- ---------------------------------------------------------------------------

create table consents (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  kind        text not null check (kind in ('terms', 'agent_risk')),
  version     text not null,
  accepted_at timestamptz not null default now(),

  -- One acceptance per version. Re-accepting the same version is a no-op, and
  -- a new version is a new row, so the history of what he agreed to is intact.
  unique (user_id, kind, version)
);

comment on table consents is
  'G4. `terms` before the first venue connection, `agent_risk` before an '
  'agent may trade live. Enforced by a trigger on venue_connections (0007).';

create index consents_user_idx on consents (user_id, kind, accepted_at desc);

-- ---------------------------------------------------------------------------
-- user_preferences (G5)
-- ---------------------------------------------------------------------------

create table user_preferences (
  user_id      uuid primary key references users (id) on delete cascade,

  -- G5: which of the five ways in he said he wanted. Copied onto every
  -- `events` row as `stated_preference`, so the bake-off can compare what he
  -- said with what he did.
  decide_modes text[] not null default '{}',
  home_variant text not null default 'default',

  -- R11: stored as a local time of day, deliberately. Quiet hours are "do not
  -- wake me at 1am", which is a wall-clock idea; the notifier resolves it
  -- against display_tz at send time.
  quiet_start  time not null default '23:00',
  quiet_end    time not null default '07:00',
  display_tz   text not null default 'Asia/Kolkata',

  updated_at   timestamptz not null default now(),

  constraint user_preferences_modes_known check (
    decide_modes <@ array['news', 'research', 'charts', 'link', 'strategy']::text[]
  )
);

comment on column user_preferences.quiet_start is
  'Local time in display_tz, not UTC. A critical alert ignores it (N2).';

-- ---------------------------------------------------------------------------
-- app.request_access (G1)
-- ---------------------------------------------------------------------------

-- Asking to be let in happens with no session, so there is no user id to scope
-- RLS by and `fortitude_app` has no INSERT on access_requests. A SECURITY
-- DEFINER function is the narrow hole: one statement, fixed columns, no way to
-- read anything back.
create or replace function app.request_access(
  p_display_name text,
  p_email        citext default null,
  p_phone_e164   text default null,
  p_note         text default null
) returns uuid
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  new_id uuid;
begin
  if coalesce(btrim(p_display_name), '') = '' then
    raise exception 'a name is required' using errcode = 'check_violation';
  end if;
  if p_email is null and p_phone_e164 is null then
    raise exception 'an email or a phone number is required'
      using errcode = 'check_violation';
  end if;

  -- An existing pending request for the same contact is returned rather than
  -- duplicated, so a double tap on S02 does not give the admin two rows to
  -- decide between.
  select id into new_id
    from public.access_requests
   where status = 'pending'
     and ((p_email is not null and email = p_email)
       or (p_phone_e164 is not null and phone_e164 = p_phone_e164))
   limit 1;

  if new_id is not null then
    return new_id;
  end if;

  insert into public.access_requests (display_name, email, phone_e164, note)
  values (btrim(p_display_name), p_email, p_phone_e164, left(p_note, 2000))
  returning id into new_id;

  return new_id;
end;
$$;

comment on function app.request_access(text, citext, text, text) is
  'G1. The only way in without a session. SECURITY DEFINER so fortitude_app '
  'needs no INSERT on access_requests; inserts one row and returns its id, '
  'and cannot be used to read anything.';

revoke all on function app.request_access(text, citext, text, text) from public;
grant execute on function app.request_access(text, citext, text, text) to fortitude_app;
