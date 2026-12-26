-- Drop the two new reference tables and the five instruments columns.
--
-- The tables are dropped rather than archived, unlike 0015 and 0016: nothing
-- has ever written to them on any database this revision can reach, so there is
-- no founder data to keep. Archiving an empty table would be ceremony.

drop table if exists fx_rates;
drop table if exists orderbook_snapshots;

alter table instruments
  drop constraint if exists instruments_listed_needs_margin_fields;
alter table instruments
  drop constraint if exists instruments_maintenance_margin_below_initial;

alter table instruments
  drop column if exists impact_size_contracts,
  drop column if exists max_leverage_notional,
  drop column if exists liquidation_fee_rate,
  drop column if exists maintenance_margin_fraction,
  drop column if exists initial_margin_fraction;
