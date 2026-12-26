-- Drop the three tables 0020 added.
--
-- Dropped rather than archived, like 0019's: nothing has written to them on
-- any database this revision can reach, so there is no founder data to keep
-- and archiving an empty table would be ceremony.

drop table if exists series_checks;
drop table if exists binance_symbol_map;
drop table if exists instrument_spec_log;
