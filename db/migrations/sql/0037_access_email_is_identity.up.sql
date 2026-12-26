-- 0037: the email is the identity; a mobile number that is someone else's is refused.
-- Why: see db/migrations/versions/0037_access_email_is_identity.py.
--
-- Both functions are SECURITY DEFINER and owned by fortitude_definer (0033), so
-- they are replaced as that role. Signatures, search_path and grants unchanged.

-- Replacing a function needs CREATE on its schema; granted for the change and
-- taken back after, as 0033 does: the definer creates nothing.
grant usage, create on schema app to fortitude_definer;
set local role fortitude_definer;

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

  -- users.phone_e164 is unique, so a number that already belongs to another
  -- account (or to another person's pending request) can never become this
  -- person's. Refused here, in one fixed sentence that names nobody, rather
  -- than accepted and later attached to the other account at approval.
  if p_phone_e164 is not null and p_email is not null and (
       exists (select 1 from public.users u
                where u.phone_e164 = p_phone_e164
                  and u.email is distinct from p_email)
    or exists (select 1 from public.access_requests r
                where r.status = 'pending'
                  and r.phone_e164 = p_phone_e164
                  and r.email is distinct from p_email)
  ) then
    raise exception 'contact_in_use' using errcode = 'unique_violation';
  end if;

  -- A repeat request from the same person is returned rather than duplicated,
  -- so a double tap does not give the admin two rows. The same person is the
  -- same email; a phone match alone is not.
  select id into new_id
    from public.access_requests
   where status = 'pending'
     and ((p_email is not null and email = p_email)
       or (p_email is null and p_phone_e164 is not null and phone_e164 = p_phone_e164))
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

  -- The email is who he is. An existing account is his only if it has his
  -- email; one that merely shares the mobile number belongs to somebody else
  -- and is never handed to him (it used to be: `email = ... or phone = ...`).
  if req.email is not null then
    select * into existing from public.users u where u.email = req.email limit 1;
  else
    select * into existing from public.users u where u.phone_e164 = req.phone_e164 limit 1;
  end if;
  if found then
    -- A revoked trader is not let back in by an old invite.
    if existing.status <> 'active' then
      return null;
    end if;
    new_id := existing.id;
  else
    -- His number is someone else's: no account is made and none is attached.
    if req.phone_e164 is not null
       and exists (select 1 from public.users u where u.phone_e164 = req.phone_e164) then
      return null;
    end if;
    insert into public.users (display_name, email, phone_e164)
    values (req.display_name, req.email, req.phone_e164)
    returning id into new_id;
  end if;

  update public.invites set user_id = new_id where id = inv.id;
  update public.access_requests set user_id = new_id where id = req.id;
  return new_id;
end;
$$;

reset role;
revoke create on schema app from fortitude_definer;
