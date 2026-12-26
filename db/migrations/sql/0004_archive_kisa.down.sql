-- Put the inherited model back in public, exactly where the baselines left it.
--
-- The later revisions create Fortitude tables under some of these names, so a
-- downgrade only reaches here once those revisions have already dropped
-- theirs. Alembic's one-revision-at-a-time order guarantees that.

alter function archive.strategy_version_spec_is_immutable() set schema public;

alter type archive.paper_status        set schema public;
alter type archive.exit_reason         set schema public;
alter type archive.trade_side          set schema public;
alter type archive.funding_treatment   set schema public;
alter type archive.run_status          set schema public;
alter type archive.settlement_style    set schema public;
alter type archive.underlying_class    set schema public;
alter type archive.venue               set schema public;

alter table archive.pinned_widgets         set schema public;
alter table archive.saved_views            set schema public;
alter table archive.chat_messages          set schema public;
alter table archive.signals                set schema public;
alter table archive.paper_funding_payments set schema public;
alter table archive.paper_runs             set schema public;
alter table archive.watchlist_items        set schema public;
alter table archive.watchlists             set schema public;
alter table archive.contracts              set schema public;
alter table archive.candle_load_state      set schema public;
alter table archive.candles_1d             set schema public;

alter table archive.candles_1m_2026_12 set schema public;
alter table archive.candles_1m_2026_11 set schema public;
alter table archive.candles_1m_2026_10 set schema public;
alter table archive.candles_1m         set schema public;

alter table archive.funding_rates     set schema public;
alter table archive.paper_fills       set schema public;
alter table archive.paper_positions   set schema public;
alter table archive.backtest_trades   set schema public;
alter table archive.backtests         set schema public;
alter table archive.alerts            set schema public;
alter table archive.strategy_versions set schema public;
alter table archive.venue_connections set schema public;

drop schema if exists archive;
