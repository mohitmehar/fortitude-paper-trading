-- Undo 0001_kisa_baseline_a.sql, back to an empty public schema.

drop table if exists access_log cascade;
drop table if exists audit_events cascade;
drop table if exists sessions cascade;
drop table if exists sign_in_codes cascade;
drop table if exists access_requests cascade;
drop table if exists invites cascade;
drop table if exists users cascade;

drop function if exists forbid_mutation() cascade;

drop type if exists request_status;
drop type if exists user_status;

-- citext and pgcrypto are left installed. An extension can be used by objects
-- outside this schema that these migrations did not create, and `downgrade
-- base` on a shared database should not take a dependency away from something
-- it knows nothing about. Both are created with `if not exists`, so a later
-- `upgrade head` is unaffected.
