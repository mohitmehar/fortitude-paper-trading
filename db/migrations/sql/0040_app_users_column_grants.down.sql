-- 0040 down: back to 0013's table-wide UPDATE on users for fortitude_app.

revoke update (display_name, language, updated_at) on users from fortitude_app;
grant update on users to fortitude_app;
