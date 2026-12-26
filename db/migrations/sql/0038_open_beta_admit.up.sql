-- 0038: app.admit_open_beta, the open beta's approval with no admin.
-- Why: see db/migrations/versions/0038_open_beta_admit.py.
--
-- SECURITY DEFINER, so it is created as fortitude_definer (0033); CREATE on the
-- schema is granted for the change and taken back after.
grant usage, create on schema app to fortitude_definer;
set local role fortitude_definer;

create or replace function app.admit_open_beta(p_request_id uuid, p_code_hash bytea)
  returns uuid
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  req public.access_requests%rowtype;
  new_invite uuid;
begin
  select * into req from public.access_requests r where r.id = p_request_id for update;
  if not found or req.status <> 'pending' or req.email is null then
    return null;
  end if;

  -- An account already has this email (a trader asking again, an admin, a
  -- revoked account, or a stranger typing someone else's address): admit
  -- nobody, so nothing is written into that account's trail. It waits for a
  -- person; a trader who already has an account simply signs in.
  if exists (select 1 from public.users u where u.email = req.email) then
    return null;
  elsif req.phone_e164 is not null
        and exists (select 1 from public.users u where u.phone_e164 = req.phone_e164) then
    -- His number is someone else's (0037): nobody is admitted.
    return null;
  end if;

  update public.access_requests
     set status = 'approved', decided_by = null, decided_at = now()
   where id = req.id;

  update public.invites set expires_at = now()
   where access_request_id = req.id and used_at is null and expires_at > now();

  insert into public.invites (code_hash, access_request_id, created_by)
  values (p_code_hash, req.id, null)
  returning id into new_invite;

  return new_invite;
end;
$$;

comment on function app.admit_open_beta(uuid, bytea) is
  'Open beta (BETA_AUTO_APPROVE). Approves one pending request with no admin '
  '(decided_by and created_by null) and inserts its invite, for the api to '
  'redeem in the same transaction. Null, and nothing changed, for a request '
  'that is not pending, has no email, has an email that already has an account, or '
  'carries someone else''s number.';

-- Granted as the owner: only the owner can take EXECUTE away from public.
revoke all on function app.admit_open_beta(uuid, bytea) from public;
grant execute on function app.admit_open_beta(uuid, bytea) to fortitude_app;

reset role;
revoke create on schema app from fortitude_definer;
