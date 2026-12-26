-- Access and trust.
--
-- PRD principle 11: invite-only, no KYC. Access is an invite link plus a
-- sign-in code we approve. We store a name and a contact point, nothing more.
--
-- PRD principle 7: everything is traceable. The audit log is append-only and
-- enforced as such by triggers, so it holds even if a future migration or a
-- mistaken grant hands someone broader rights.

create extension if not exists pgcrypto;
-- Case-insensitive email, so Asha@example.com and asha@example.com cannot become two users.
create extension if not exists citext;

-- ---------------------------------------------------------------------------
-- Append-only enforcement
-- ---------------------------------------------------------------------------

create or replace function forbid_mutation() returns trigger
  language plpgsql
as $$
begin
  raise exception
    'Table % is append-only; % is not permitted', tg_table_name, tg_op
    using errcode = 'restrict_violation';
end;
$$;

comment on function forbid_mutation() is
  'Blocks UPDATE and DELETE on append-only tables. Belt and braces alongside '
  'REVOKE, because a trigger holds regardless of which role is connected.';

-- ---------------------------------------------------------------------------
-- Users and the approval gate
-- ---------------------------------------------------------------------------

create type user_status as enum ('pending', 'active', 'revoked');

create table users (
  id            uuid primary key default gen_random_uuid(),
  display_name  text not null check (length(trim(display_name)) > 0),
  email         citext unique,
  phone         text unique,
  status        user_status not null default 'pending',
  -- PRD stage 1: he picks a language before anything else. English for the
  -- beta; the column exists so the choice is recorded from day one.
  language      text not null default 'en',
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),

  -- No KYC is collected, but we must be able to reach him somehow.
  constraint users_need_a_contact check (email is not null or phone is not null)
);

comment on table users is
  'Beta users. Names and contact details only - no KYC, which stays with his broker.';

create index users_status_idx on users (status);

-- Invite links we hand out. One link may admit several people during the beta,
-- so uses are counted rather than assumed to be one.
create table invites (
  id           uuid primary key default gen_random_uuid(),
  token_hash   bytea not null unique,
  label        text,
  max_uses     integer not null default 1 check (max_uses > 0),
  used_count   integer not null default 0 check (used_count >= 0),
  expires_at   timestamptz,
  created_at   timestamptz not null default now(),
  created_by   uuid references users (id),

  constraint invites_not_overused check (used_count <= max_uses)
);

comment on column invites.token_hash is
  'SHA-256 of the invite token. The token itself is never stored, so a database '
  'leak does not hand out working invite links.';

-- Someone has followed an invite and asked for access. Nothing is issued until
-- an admin approves (PRD: "No code is issued without our approval").
create type request_status as enum ('pending', 'approved', 'declined');

create table access_requests (
  id            uuid primary key default gen_random_uuid(),
  invite_id     uuid references invites (id),
  display_name  text not null,
  email         citext,
  phone         text,
  status        request_status not null default 'pending',
  user_id       uuid references users (id),
  requested_at  timestamptz not null default now(),
  decided_at    timestamptz,
  decided_by    uuid references users (id),
  decline_reason text,

  constraint requests_need_a_contact check (email is not null or phone is not null),
  constraint decided_requests_have_a_timestamp
    check ((status = 'pending') = (decided_at is null))
);

create index access_requests_pending_idx on access_requests (status, requested_at);

-- ---------------------------------------------------------------------------
-- Sign-in codes
-- ---------------------------------------------------------------------------

-- PRD: codes are single-use and expire (assumption: 10 minutes), are rate
-- limited, and a code typed as a chat message is rejected and never stored.
create table sign_in_codes (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  code_hash     bytea not null,
  created_at    timestamptz not null default now(),
  expires_at    timestamptz not null,
  consumed_at   timestamptz,
  attempt_count integer not null default 0 check (attempt_count >= 0),
  -- Where it was sent, for the audit trail. Never the code itself.
  delivered_to  text not null,

  constraint codes_expire_after_they_are_made check (expires_at > created_at)
);

comment on column sign_in_codes.code_hash is
  'SHA-256 of the code. Storing the code in clear would let anyone with read '
  'access to this table sign in as any user.';

-- Only one live code per user at a time: issuing a new one must invalidate the
-- old, or an attacker gets several guesses.
create unique index sign_in_codes_one_live_per_user
  on sign_in_codes (user_id)
  where consumed_at is null;

create table sessions (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  token_hash    bytea not null unique,
  created_at    timestamptz not null default now(),
  expires_at    timestamptz not null,
  revoked_at    timestamptz,
  user_agent    text,
  ip            inet
);

create index sessions_user_idx on sessions (user_id) where revoked_at is null;

comment on table sessions is
  'Revoking a user must end their sessions at once (PRD stage 1 acceptance), '
  'which is a bulk update of revoked_at for that user.';

-- ---------------------------------------------------------------------------
-- Audit log (append-only)
-- ---------------------------------------------------------------------------

create table audit_events (
  id          bigint generated always as identity primary key,
  occurred_at timestamptz not null default now(),
  actor_id    uuid references users (id),
  -- Free-form but conventional: 'user.approved', 'strategy.decrypted',
  -- 'paper_run.stopped', 'session.revoked'.
  event_type  text not null check (length(trim(event_type)) > 0),
  subject_type text,
  subject_id  text,
  detail      jsonb not null default '{}'::jsonb,
  -- Which code produced this, so an old entry can be interpreted correctly.
  engine_version text
);

comment on table audit_events is
  'Append-only. PRD non-functional requirement: the app database role cannot '
  'update or delete it.';

create index audit_events_occurred_idx on audit_events (occurred_at desc);
create index audit_events_actor_idx on audit_events (actor_id, occurred_at desc);
create index audit_events_type_idx on audit_events (event_type, occurred_at desc);

create trigger audit_events_no_update
  before update on audit_events
  for each row execute function forbid_mutation();

create trigger audit_events_no_delete
  before delete on audit_events
  for each row execute function forbid_mutation();

-- ---------------------------------------------------------------------------
-- Access log (append-only)
-- ---------------------------------------------------------------------------

-- PRD principle 6: "no one at Kisa reads your strategies, and you can see every
-- access". That promise is only true if every decryption writes a row here, and
-- the trader can read it.
create table access_log (
  id           bigint generated always as identity primary key,
  occurred_at  timestamptz not null default now(),
  -- Whose data was read.
  owner_id     uuid not null references users (id),
  -- Who read it. Null means an automated process; `reason` then says which.
  reader_id    uuid references users (id),
  resource_type text not null,
  resource_id  uuid not null,
  -- 'backtest', 'paper_run', 'read_back_card', 'support_request'.
  reason       text not null,
  engine_version text
);

create index access_log_owner_idx on access_log (owner_id, occurred_at desc);

create trigger access_log_no_update
  before update on access_log
  for each row execute function forbid_mutation();

create trigger access_log_no_delete
  before delete on access_log
  for each row execute function forbid_mutation();
