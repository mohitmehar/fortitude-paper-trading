-- Back to two permitted sources.
--
-- Any `fixed_config` row has to go first, or the constraint cannot be put back:
-- the rows that only this migration made legal are exactly the rows that would
-- refuse it. Deleting them is right rather than rewriting their source, because
-- a constant is not a measurement and relabelling it as one would leave a lie
-- behind that nothing could later detect.
--
-- Sizing then blocks on a missing rate, which is the state this migration found
-- and is the honest place to return to.

delete from fx_rates where source = 'fixed_config';

alter table fx_rates drop constraint fx_rates_source_check;

alter table fx_rates
  add constraint fx_rates_source_check
  check (source in ('venue_public', 'reference_daily'));

comment on column fx_rates.source is
  'Where it actually came from, for the audit trail. Not shown to the trader.';
