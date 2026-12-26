drop table if exists news_items;
drop table if exists calendar_events;
drop table if exists market_holidays;
drop table if exists prices_latest;
drop table if exists funding_rates;
drop table if exists candles;
drop table if exists series;
drop table if exists instruments;
drop table if exists signer_ledger;

drop trigger if exists venue_connections_require_consent on venue_connections;
drop function if exists app.require_terms_consent();
drop table if exists venue_connections;
