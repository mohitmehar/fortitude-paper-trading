-- 0037 down: the 0006 request_access and the 0021 redeem_invite, as they were.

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

reset role;
revoke create on schema app from fortitude_definer;
