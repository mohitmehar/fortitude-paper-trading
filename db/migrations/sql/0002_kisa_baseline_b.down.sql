-- Undo 0002_kisa_baseline_b.sql.
--
-- The candles_1m partitions go before their parent: dropping the parent would
-- take them anyway, but naming them means a partition someone added by hand
-- outside the migration shows up as an error instead of disappearing.

drop table if exists candles_1m_2026_12;
drop table if exists candles_1m_2026_11;
drop table if exists candles_1m_2026_10;
drop table if exists candles_1m cascade;

drop table if exists watchlist_items cascade;
drop table if exists watchlists cascade;
drop table if exists candle_load_state cascade;
drop table if exists candles_1d cascade;
drop table if exists funding_rates cascade;
drop table if exists contracts cascade;
drop table if exists venue_connections cascade;

drop type if exists settlement_style;
drop type if exists underlying_class;
drop type if exists venue;
