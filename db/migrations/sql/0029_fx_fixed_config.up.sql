-- A third permitted provenance for the rupee rate: a constant set in config.
--
-- Why this exists. `fx_rates` allowed exactly two sources, `venue_public` and
-- `reference_daily`. Neither can write a row today: the venue lists no USD/INR
-- product at all (checked live on 12 Nov 2026 - zero INR-quoted products), and
-- `reference_daily` is a label with no fetcher behind it. So the table was
-- empty, and sizing blocked on the very first card rather than after a rate
-- went stale. Every rupee figure in the product is a dollar price times this
-- number, so an empty table is the whole product stopped.
--
-- The owner's decision of 13 Nov 2026 is to run the beta on a constant until a
-- real daily source is built. This records that honestly rather than dressing a
-- hand-set number as a rate somebody fetched. `source` is the audit trail of
-- where a figure came from; writing a constant as `reference_daily` would make
-- that column lie, and the column exists precisely so it cannot.
--
-- It is deliberately ugly to read in a query result. Anyone looking at
-- `fx_rates` should see at once that the rate was typed by a person.

alter table fx_rates drop constraint fx_rates_source_check;

alter table fx_rates
  add constraint fx_rates_source_check
  check (source in ('venue_public', 'reference_daily', 'fixed_config'));

comment on column fx_rates.source is
  'Where the rate came from. venue_public: read from the venue through the '
  'adapter. reference_daily: a daily reference rate (no fetcher exists yet). '
  'fixed_config: a constant from USD_INR_FIXED_RATE, set by hand because no '
  'source is wired. A fixed_config row is not a measurement and the beta runs '
  'on it knowingly; replace it with a real source before anyone outside the '
  'owner uses the product.';
