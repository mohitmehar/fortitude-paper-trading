-- 0040: the api's role may no longer change who a trader is or what he may do.
--
-- 0013 gave fortitude_app a table-wide UPDATE on users, scoped by RLS to his own
-- row. Inside that row it could still set `role = 'admin'`, `status`, `email`
-- or `phone_e164`: one SQL injection or one careless query away from a trader
-- making himself an admin (security review 26 Nov, R7). No api code updates
-- users as fortitude_app today; revoking users is an admin action, which 0013
-- already limits to `status`.
--
-- What stays writable is his own profile: his name and language, plus the
-- `updated_at` that goes with them. RLS and its policies are unchanged.

revoke update on users from fortitude_app;
grant update (display_name, language, updated_at) on users to fortitude_app;
