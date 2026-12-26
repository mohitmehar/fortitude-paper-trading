revoke select on feedback from fortitude_admin;
drop policy if exists feedback_admin_read on feedback;

comment on table feedback is null;

alter table feedback
  drop constraint if exists feedback_path_shape,
  drop constraint if exists feedback_screen_length,
  drop constraint if exists feedback_text_length;

alter table feedback
  drop column if exists contact_ok,
  drop column if exists path;

-- A note sent without a screen gets an empty one, so the old NOT NULL holds.
update feedback set screen_id = '' where screen_id is null;
alter table feedback alter column screen_id set not null;
