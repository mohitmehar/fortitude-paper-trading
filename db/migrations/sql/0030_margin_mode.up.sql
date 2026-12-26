-- Margin mode (isolated or cross), chosen per trade.
--
-- Until now every position was isolated by assumption: `liquidation_price`
-- computed the forced close from the position's own margin and nothing in the
-- schema could say otherwise. The mode is now a column on the order and on the
-- position, so what stood behind a trade is a fact on the row and not an
-- assumption in a function.
--
-- It is NOT NULL DEFAULT 'isolated', so every existing row is read as exactly
-- what it always was, and a writer that does not know about margin modes
-- (the reconciler, a replay) still inserts a valid, isolated row.
--
-- Both tables already have ROW LEVEL SECURITY enabled and forced and a policy
-- (0013); adding a column does not touch either, and no new table is created
-- here. No grant changes: the runtime roles hold table-level privileges that
-- cover a new column, and the admin role's column-level grants on `orders`
-- deliberately do not, so the admin still cannot read it.

alter table orders
  add column margin_mode text not null default 'isolated'
    constraint orders_margin_mode_valid check (margin_mode in ('isolated', 'cross'));

alter table positions
  add column margin_mode text not null default 'isolated'
    constraint positions_margin_mode_valid check (margin_mode in ('isolated', 'cross'));

comment on column orders.margin_mode is
  'isolated: only the margin allocated to the position backs it. cross: the '
  'account''s free balance backs it, less a reserve walled off from the forced '
  'close. The stop and the rupees at risk are identical in both; only the '
  'forced close differs.';

comment on column positions.margin_mode is
  'Copied from the entry order that opened the position. See orders.margin_mode.';
