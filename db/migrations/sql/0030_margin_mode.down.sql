-- Undo 0029. Dropping the columns discards which mode each trade used. That is
-- the honest outcome of a downgrade: the older schema has nowhere to keep it,
-- and it reads every position as isolated, which is how it always behaved.

alter table positions drop constraint if exists positions_margin_mode_valid;
alter table positions drop column if exists margin_mode;

alter table orders drop constraint if exists orders_margin_mode_valid;
alter table orders drop column if exists margin_mode;
