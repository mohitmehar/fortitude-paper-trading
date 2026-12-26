drop table if exists instrument_owners;
drop table if exists positions;
drop table if exists fills;
drop table if exists order_transitions;

-- The circular reference between orders and brackets, undone in the order it
-- was made.
alter table orders drop constraint if exists orders_bracket_fk;
drop table if exists brackets;
drop table if exists orders;

drop table if exists intent_receipts;
drop table if exists trade_cards;
