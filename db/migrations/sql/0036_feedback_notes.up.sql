-- Z4: the in-app feedback form. `feedback` already has ENABLE + FORCE row-level
-- security and the owner and system policies (0013); this keeps both, states
-- them again so the table's protection is visible here, and adds the admin read.

alter table feedback alter column screen_id drop not null;

alter table feedback
  add column path       text,
  add column contact_ok boolean not null default false;

alter table feedback
  add constraint feedback_text_length check (char_length("text") between 1 and 2000),
  add constraint feedback_screen_length check (screen_id is null or char_length(screen_id) <= 40),
  add constraint feedback_path_shape check (
    path is null or (char_length(path) <= 200 and path like '/%')
  );

alter table feedback enable row level security;
alter table feedback force row level security;

-- The team reads notes; it never edits or removes one.
create policy feedback_admin_read on feedback for select to fortitude_admin using (true);
grant select on feedback to fortitude_admin;

comment on table feedback is
  'Z4. A trader''s note from the app. Stored and read by the team on the admin '
  'screen; never emailed or sent to a third party. Only the sender, the system '
  'and (read-only) the admin role can see a row.';
