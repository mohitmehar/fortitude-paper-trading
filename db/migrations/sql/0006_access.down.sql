drop function if exists app.request_access(text, citext, text, text);

drop table if exists user_preferences;
drop table if exists consents;

-- sign_in_codes
alter table sign_in_codes drop constraint if exists sign_in_codes_attempt_ceiling;
alter table sign_in_codes drop constraint if exists sign_in_codes_channel_known;
alter table sign_in_codes drop column if exists channel;
alter table sign_in_codes rename column attempts to attempt_count;

-- invites
drop index if exists invites_unused_idx;
alter table invites alter column expires_at drop default;
alter table invites alter column expires_at drop not null;
alter table invites add column label text;
alter table invites add column used_count integer not null default 0 check (used_count >= 0);
alter table invites add column max_uses integer not null default 1 check (max_uses > 0);
alter table invites add constraint invites_not_overused check (used_count <= max_uses);
alter table invites drop column if exists used_at;
alter table invites drop column if exists user_id;
alter table invites drop column if exists access_request_id;
alter table invites rename column code_hash to token_hash;

-- The enum types, recreated before the columns that need them.
create type user_status as enum ('pending', 'active', 'revoked');
create type request_status as enum ('pending', 'approved', 'declined');

-- access_requests
alter table access_requests drop column if exists note;
alter table access_requests drop constraint if exists access_requests_status_known;
alter table access_requests drop constraint if exists decided_requests_have_a_timestamp;
alter table access_requests alter column status drop default;
alter table access_requests alter column status type request_status using status::request_status;
alter table access_requests alter column status set default 'pending';
alter table access_requests
  add constraint decided_requests_have_a_timestamp
  check ((status = 'pending') = (decided_at is null));
alter table access_requests rename column created_at to requested_at;
alter table access_requests rename column phone_e164 to phone;

-- users
drop index if exists users_role_idx;
alter table users drop constraint if exists users_role_known;
alter table users drop column if exists role;
alter table users drop constraint if exists users_status_known;
alter table users alter column status drop default;
alter table users alter column status type user_status using status::user_status;
alter table users alter column status set default 'pending';
alter table users rename column phone_e164 to phone;
