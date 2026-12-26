-- Back to three permitted series sources, and the map without a host.
--
-- The `binance` rows have to go first, or the constraint cannot be put back:
-- the rows this migration made legal are exactly the rows that would refuse
-- it. Deleting them is right rather than relabelling them `underlying` or
-- `derived` - a stand-in series is neither of those, and a relabelled row
-- would be a lie nothing could later detect. `candles` goes with them by the
-- `on delete cascade` that `candles.series_id` already carries.
--
-- Oil then has 44 daily bars and answers "not enough history" for a 90-day
-- question, which is the state this migration found and the honest place to
-- return to.

delete from series where source = 'binance';

drop index if exists series_one_backup_per_instrument;

alter table series drop constraint series_source_check;

alter table series
  add constraint series_source_check
  check (source in ('delta', 'underlying', 'derived'));

comment on column series.source is
  'R16. Where these bars came from. delta is the venue''s own feed.';

alter table binance_symbol_map
  drop constraint binance_symbol_map_untracked_levels_are_internal;
alter table binance_symbol_map drop column levels_track;

alter table binance_symbol_map
  drop constraint binance_symbol_map_futures_needs_a_symbol;
alter table binance_symbol_map drop column market;
