-- Undo 0021.
--
-- The two tables are dropped rather than archived, the way 0019 and 0020 drop
-- theirs: nothing has written to them on any database this revision can reach,
-- so there is no founder data to keep and archiving an empty table would be
-- ceremony. Dropping them takes their policies, triggers and grants with them,
-- which is what keeps 0018's "exactly 51 signer policies" assertion true when
-- the downgrade reaches it.

drop function if exists app.issue_invite(uuid, uuid, bytea);
drop function if exists app.find_sign_in_target(citext, text);
drop function if exists app.redeem_invite(uuid, bytea);
drop function if exists app.open_invite(uuid, bytea);

drop table if exists paper_account_resets;
drop table if exists paper_accounts;

alter table invites drop column if exists opened_at;
