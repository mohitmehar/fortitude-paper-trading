drop table if exists jobs;
drop table if exists eval_runs;
drop table if exists eval_cases;
drop table if exists eval_suites;
drop table if exists ai_costs;

alter table agent_runs drop constraint if exists agent_runs_ai_call_fk;
drop table if exists ai_calls;

-- Put the inherited append-only triggers back, and the function they used.
drop trigger if exists access_log_no_truncate on access_log;
drop trigger if exists access_log_no_change on access_log;
drop trigger if exists audit_events_no_truncate on audit_events;
drop trigger if exists audit_events_no_change on audit_events;

create or replace function forbid_mutation() returns trigger
  language plpgsql
as $$
begin
  raise exception
    'Table % is append-only; % is not permitted', tg_table_name, tg_op
    using errcode = 'restrict_violation';
end;
$$;

create trigger audit_events_no_update
  before update on audit_events
  for each row execute function forbid_mutation();
create trigger audit_events_no_delete
  before delete on audit_events
  for each row execute function forbid_mutation();
create trigger access_log_no_update
  before update on access_log
  for each row execute function forbid_mutation();
create trigger access_log_no_delete
  before delete on access_log
  for each row execute function forbid_mutation();

-- access_log
drop index if exists access_log_user_visible_idx;
alter table access_log drop column if exists visible_to_user;
-- `resource_id` deliberately stays `text`.
--
-- Found when the api's `pg` suites stopped skipping (0021-0028 landed the
-- schema they were waiting for) and this downgrade failed with "invalid input
-- syntax for type uuid: fills".
--
-- 0012 widened this column from `uuid` to `text` because a Fortitude access-log
-- row does not always name one row: the trades export logs a read of a *kind*
-- of resource, `Resource("export", "fills")`. The inherited column is
-- `uuid NOT NULL`, so such a row cannot be represented there at all - it
-- cannot become null and it cannot become a uuid.
--
-- The three ways out, and why this is the one taken:
--
--   * **Fail.** Honest, and it makes `upgrade head -> downgrade base ->
--     upgrade head` - which CI runs and which this file exists to support -
--     impossible on any database the application has written to.
--   * **Archive the rows.** Rule 6's pattern (0015, 0016) and the first thing
--     tried, but every archived object in this schema is restored by its own
--     revision's downgrade, and 0004's `drop schema if exists archive` is what
--     holds that invariant. A table left behind by 0012 breaks a rollback five
--     revisions earlier.
--   * **Leave the column wider than it was.** Loses nothing: the inherited
--     code wrote uuids and a text column accepts every uuid it ever wrote.
--     Nothing in the pre-0012 schema indexes or references `resource_id`, so
--     the only thing given up is type fidelity on a rollback - and the rows
--     stay readable, which rule 6 requires and the other two options do not
--     both manage.
--
-- The two columns below *are* narrowed, because they are nullable there and
-- the inherited schema's own comment says null means an automated process.

alter table access_log drop constraint if exists access_log_accessor_kind_known;
alter table access_log drop column if exists accessor_kind;
-- A non-uuid accessor is an automated process, which the inherited schema
-- spells as null (see its own comment on `reader_id`).
alter table access_log alter column accessor_id type uuid
  using (case when accessor_id ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' then accessor_id::uuid end);
alter table access_log rename column accessor_id to reader_id;
alter table access_log
  add constraint access_log_reader_id_fkey foreign key (reader_id) references users (id);
alter table access_log rename column purpose to reason;
alter table access_log rename column resource_kind to resource_type;
alter table access_log rename column user_id to owner_id;
alter table access_log rename column ts to occurred_at;

-- audit_events
drop index if exists audit_events_subject_idx;
drop index if exists audit_events_user_idx;
alter table audit_events drop column if exists hash;
alter table audit_events drop column if exists prev_hash;
alter table audit_events drop column if exists payload_hash;
-- Same for the actor: `cli.create-admin` and `engine` are not people, and
-- the inherited column is a nullable foreign key to `users`.
alter table audit_events alter column actor_id type uuid
  using (case when actor_id ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' then actor_id::uuid end);
alter table audit_events
  add constraint audit_events_actor_id_fkey foreign key (actor_id) references users (id);
alter table audit_events drop constraint if exists audit_events_actor_kind_known;
alter table audit_events drop column if exists actor_kind;
alter table audit_events drop column if exists user_id;
alter table audit_events rename column inputs to detail;
alter table audit_events rename column subject_kind to subject_type;
alter table audit_events rename column action to event_type;
alter table audit_events rename column ts to occurred_at;

drop table if exists events;
drop table if exists feedback;
drop table if exists whatsapp_links;
drop table if exists push_subscriptions;
drop table if exists alerts;
