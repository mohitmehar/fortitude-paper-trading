-- A fourth permitted provenance for a candle series: a named backup source.
--
-- Why this exists. `series.source` allowed `delta`, `underlying` and `derived`.
-- None of the three can describe what oil now has. `delta` is a lie: these bars
-- are not the venue's. `underlying` means "the instrument's own underlying
-- daily series" from a source ADR 0006 never settled, and no loader writes it.
-- `derived` is for a series computed from our own rows (migration 0025), not
-- for one fetched from a third party.
--
-- So a backup series had nowhere truthful to live, and `BINANCE_SYMBOL_MAP`'s
-- `HistorySource.BINANCE` claimed to "match series.source" while being a value
-- this constraint would have rejected.
--
-- The precedent is migration 0029's `fixed_config`: the rupee rate's source
-- column exists so that a constant cannot pass as something fetched, and the
-- ugly value is the point. Same reasoning here. Anyone looking at `series`
-- should see at once which rows are the venue's and which are a stand-in.
--
-- WHAT THIS DOES NOT DO: it does not make a backup row showable. `licence_tag`
-- is a separate column and stays `internal` for every row written here, which
-- under R16 and rule 10 means it may feed a calculation and may never reach a
-- screen. Whether even a count derived from it may be shown is open
-- (OPEN-QUESTIONS Q27) and is gated in code by STOP_ODDS_ALLOW_BACKUP_SOURCE,
-- which ships false.

alter table series drop constraint series_source_check;

alter table series
  add constraint series_source_check
  check (source in ('delta', 'underlying', 'derived', 'binance'));

comment on column series.source is
  'Where these bars came from. delta: the venue''s own feed, the only source '
  'that may price a fill or draw the price chart. underlying: the instrument''s '
  'underlying daily series (no loader exists; ADR 0006). derived: computed from '
  'our own rows. binance: a backup series from a third party, fetched because '
  'the venue''s own history is too short to answer a question the product asks '
  '- read with licence_tag, which is internal for every one of them.';

-- A backup series is pinned to one instrument. Two of them for the same
-- instrument would make "oil's backup bars" ambiguous, and the reader picks
-- one with `limit 1`, so the wrong one is a silent wrong answer rather than an
-- error. `series` is already unique on (source, symbol); this closes the other
-- direction for the non-venue rows only, because `delta` rows are keyed by the
-- venue's own symbol and are already one per instrument by construction.
create unique index series_one_backup_per_instrument
  on series (instrument_id, source)
  where instrument_id is not null and source <> 'delta';

-- ---------------------------------------------------------------------------
-- binance_symbol_map: which host, and whether the levels mean anything
-- ---------------------------------------------------------------------------
--
-- `market` exists because its absence hid oil for a week. The map was checked
-- against Binance's SPOT catalogue, found no oil, and ADR 0006 recorded that
-- Binance does not list it. CLUSDT (WTI) and BZUSDT (Brent) are on the USD-M
-- FUTURES host, a different base URL and a different path. Naming the market
-- per row makes the host a property of the data instead of an assumption in
-- whichever loader runs next.

alter table binance_symbol_map
  add column market text not null default 'spot'
    check (market in ('spot', 'futures'));

comment on column binance_symbol_map.market is
  'Which Binance host serves binance_symbol: spot (api) or futures (fapi). '
  'Oil is only on futures, which is why searching spot found nothing.';

alter table binance_symbol_map
  add constraint binance_symbol_map_futures_needs_a_symbol
  check (market = 'spot' or binance_symbol is not null);

-- `levels_track` is the one that stops a plausible mistake becoming a wrong
-- number on a screen.
--
-- Gold's XAUT/USDT and the venue's XAUTUSD are the same metal at roughly the
-- same price, so comparing or drawing levels is meaningful. Oil's is not: WTI
-- sits near 87.66 while the venue marks oil near 144.70, a gap of about 60%.
-- The relationship is in the RETURNS (daily correlation 0.980, measured over
-- the 44 days they overlap) and in the shape of each day's bar, both of which
-- are scale-free. Anything that compares levels - the agreement check's
-- median-gap bar, a backup chart, a mark price, a fill - is wrong by that 60%.
--
-- So: false means this series may feed a scale-free statistic and may never be
-- a price. The CHECK below refuses to let such a row be displayable at all,
-- because a chart is exactly the thing that would read the levels.

alter table binance_symbol_map
  add column levels_track boolean not null default true;

comment on column binance_symbol_map.levels_track is
  'Do the two series trade at comparable prices, or only comparable shapes? '
  'false (oil: WTI, about 60% below the venue''s oil) means the row may feed a '
  'scale-free statistic such as how often a day moved 1%, and may never be a '
  'chart, a mark or a fill.';

alter table binance_symbol_map
  add constraint binance_symbol_map_untracked_levels_are_internal
  check (levels_track or licence_tag = 'internal');
