drop function if exists app.trading_day(timestamptz);
drop function if exists app.block_mutation();
drop function if exists app.current_user_id();
drop schema if exists app;

-- The public-schema grants are left as they are. db/init/00_roles.sql set them
-- for local and CI, and a downgrade that revoked them would leave a database
-- the roles cannot connect to usefully, which is a worse state than the one we
-- came from.
