drop table if exists backtest_trades;
drop table if exists backtests;

drop trigger if exists strategy_versions_owner_matches on strategy_versions;
drop trigger if exists strategy_versions_immutable on strategy_versions;
drop table if exists strategy_versions;
drop function if exists app.inherit_strategy_owner();
drop function if exists app.strategy_version_is_immutable();

alter table strategies drop constraint if exists strategies_catalogue_origin_has_an_id;
alter table strategies drop column if exists catalogue_id;
alter table strategies drop constraint if exists strategies_origin_known;
alter table strategies drop column if exists origin;

drop table if exists strategy_catalogue;
