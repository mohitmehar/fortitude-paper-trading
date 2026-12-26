-- Undo 0003_kisa_baseline_c.sql. Reverse order, and `cascade` because the
-- inherited model is a web of `on delete cascade` foreign keys and a
-- downgrade is not the place to rediscover the order by trial and error.

drop table if exists pinned_widgets cascade;
drop table if exists saved_views cascade;
drop table if exists chat_messages cascade;
drop table if exists alerts cascade;
drop table if exists signals cascade;
drop table if exists paper_funding_payments cascade;
drop table if exists paper_fills cascade;
drop table if exists paper_positions cascade;
drop table if exists paper_runs cascade;
drop table if exists backtest_trades cascade;
drop table if exists backtests cascade;
drop table if exists strategy_versions cascade;
drop table if exists strategies cascade;

drop function if exists strategy_version_spec_is_immutable() cascade;

drop type if exists paper_status;
drop type if exists exit_reason;
drop type if exists trade_side;
drop type if exists funding_treatment;
drop type if exists run_status;
