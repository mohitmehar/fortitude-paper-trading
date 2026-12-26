-- Undo 0022.
--
-- The two widened CHECKs are put back under their original auto-generated
-- names (`fills_liquidity_check`, `orders_order_type_check`), not under the
-- names this revision gave them, so a downgrade leaves the catalogue as 0009
-- and 0016 left it rather than as something that merely behaves the same.
--
-- Narrowing a CHECK can fail on a populated database - a `forced` fill or a
-- `stop_limit` order written while this revision was applied has nowhere to go.
-- That is the honest outcome: the alternative is deleting his rows to make a
-- rollback tidy.

drop table if exists missed_cards;
drop table if exists recon_runs;
drop table if exists funding_charges;
drop table if exists paper_ledger;

alter table orders drop constraint if exists orders_stop_leg_is_never_stop_limit;
alter table orders drop constraint if exists orders_order_type_known;
-- NOT VALID on purpose. A downgrade restores the old *rules* without
-- falsifying the old *data*: code from before this revision can no longer
-- write the widened values, while rows that already carry them stay as they
-- are and stay true. Narrowing without this fails outright the moment the
-- table holds one such row, which is exactly when a downgrade is most needed.
-- The same mistake in 0012 is what broke test_up_down_up once the api started
-- committing non-uuid actor ids.
alter table orders
  add constraint orders_order_type_check
  check (order_type in ('limit', 'stop_market', 'market')) not valid;

alter table fills drop constraint if exists fills_liquidity_known;
alter table fills
  add constraint fills_liquidity_check
  check (liquidity in ('maker', 'taker')) not valid;

alter table fills drop column if exists gst_paise;
alter table fills drop column if exists fx_rate;
