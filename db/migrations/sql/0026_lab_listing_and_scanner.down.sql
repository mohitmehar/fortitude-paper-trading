-- Undo 0026.
--
-- `strategy_catalogue`, `backtests` and `backtest_trades` survive, so their
-- columns, constraints and the restrictive policy are undone by hand. The
-- permissive `strategy_catalogue_read` from 0013 was never touched, which is
-- what keeps 0018's policy count right when the downgrade reaches it.

drop table if exists strategy_ideas;
drop table if exists market_observations;
drop table if exists strategy_listing_events;
drop table if exists strategy_run_updates;

alter table backtest_trades
  drop column if exists funding_estimated,
  drop column if exists exit_reason,
  drop column if exists worst_paise,
  drop column if exists slippage_paise,
  drop column if exists funding_paise,
  drop column if exists gst_paise,
  drop column if exists fees_paise,
  drop column if exists slippage_usd,
  drop column if exists gst_usd,
  drop column if exists leverage,
  drop column if exists contracts,
  drop column if exists case_id;

alter table backtests
  drop column if exists seed,
  drop column if exists spec_hash,
  drop column if exists skipped_signals,
  drop column if exists indicator_version,
  drop column if exists data_hash;

drop policy if exists strategy_catalogue_visible_only on strategy_catalogue;

alter table strategy_catalogue
  drop constraint if exists strategy_catalogue_published_is_listed,
  drop constraint if exists strategy_catalogue_gate_verdict_has_a_time,
  drop constraint if exists strategy_catalogue_listed_needs_a_passed_gate;

alter table strategy_catalogue
  drop column if exists source_idea,
  drop column if exists source_url,
  drop column if exists listed_at,
  drop column if exists paper_started_at,
  drop column if exists gate_result,
  drop column if exists gate_checked_at,
  drop column if exists gate_status,
  drop column if exists status;
