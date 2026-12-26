-- Retire the inherited Kisa model into schema `archive`. Nothing is dropped.
--
-- Handover 5.4, Path A: "ALTER TABLE … SET SCHEMA archive for Indian-equity-only
-- tables; no drops", then alter the tables whose names overlap rather than
-- recreating them. Reading the three baselines showed the overlap is not the
-- one the handover expected, and docs/adr/0004-kisa-schema-mapping.md records
-- the evidence. The short version:
--
--   Genuinely the same thing, so they are altered in later revisions:
--     users, invites, access_requests, sign_in_codes, sessions,
--     audit_events, access_log, strategies
--
--   The same NAME, a different model, so they are archived and recreated:
--     venue_connections   held one read-only credential blob per venue;
--                         Fortitude holds an envelope-encrypted trading key
--                         with a KMS ARN and a verification lifecycle
--     strategy_versions   held an encrypted spec; Fortitude holds a plain
--                         jsonb spec, a readback and a hash
--     alerts              hung off a `signals` row; Fortitude's hang off
--                         nothing and carry severity and quiet-hours
--     backtests,
--     backtest_trades     priced crypto perps on `contracts`; Fortitude's
--                         price Delta India instruments and report in paise
--     paper_positions,
--     paper_fills         belonged to a `paper_runs` row; Fortitude's mirror
--                         `orders`/`fills`/`positions` and belong to a
--                         `strategy_runs` row
--     funding_rates       keyed on `contracts`; Fortitude keys on `instruments`
--
--   Kisa-only, so they are simply archived:
--     contracts, candles_1d, candles_1m (+ partitions), candle_load_state,
--     watchlists, watchlist_items, paper_runs, paper_funding_payments,
--     signals, chat_messages, saved_views, pinned_widgets
--
-- Why archive rather than drop: this is the founder's own data from the equity
-- and crypto work, the brief says not to delete anything, and a column we turn
-- out to need is a `select` away instead of a restore away.

create schema if not exists archive;

comment on schema archive is
  'The retired Kisa schema, kept read-only. No runtime role has any privilege '
  'here; see docs/adr/0004-kisa-schema-mapping.md.';

-- ---------------------------------------------------------------------------
-- Tables whose name Fortitude reuses for a different model
-- ---------------------------------------------------------------------------

alter table venue_connections set schema archive;
alter table strategy_versions set schema archive;
alter table alerts            set schema archive;
alter table backtests         set schema archive;
alter table backtest_trades   set schema archive;
alter table paper_positions   set schema archive;
alter table paper_fills       set schema archive;
alter table funding_rates     set schema archive;

-- ---------------------------------------------------------------------------
-- Kisa-only tables
-- ---------------------------------------------------------------------------

-- Partitions do not follow their parent, so each one moves on its own. The
-- parent moves first; a partition may live in another schema, so the order is
-- only a matter of taste.
alter table candles_1m         set schema archive;
alter table candles_1m_2026_10 set schema archive;
alter table candles_1m_2026_11 set schema archive;
alter table candles_1m_2026_12 set schema archive;

alter table candles_1d             set schema archive;
alter table candle_load_state      set schema archive;
alter table contracts              set schema archive;
alter table watchlists             set schema archive;
alter table watchlist_items        set schema archive;
alter table paper_runs             set schema archive;
alter table paper_funding_payments set schema archive;
alter table signals                set schema archive;
alter table chat_messages          set schema archive;
alter table saved_views            set schema archive;
alter table pinned_widgets         set schema archive;

-- ---------------------------------------------------------------------------
-- Types and functions that belong to the archived tables
-- ---------------------------------------------------------------------------
--
-- Handover 5.2: "enums as Postgres text with CHECK (… IN (…)), easier to
-- migrate than enum types". The inherited model used real enum types, so they
-- go with it. `user_status` and `request_status` stay in public for now and are
-- dropped in 0006, where the two columns that use them become text + CHECK.

alter type venue             set schema archive;
alter type underlying_class  set schema archive;
alter type settlement_style  set schema archive;
alter type run_status        set schema archive;
alter type funding_treatment set schema archive;
alter type trade_side        set schema archive;
alter type exit_reason       set schema archive;
alter type paper_status      set schema archive;

alter function strategy_version_spec_is_immutable() set schema archive;

-- ---------------------------------------------------------------------------
-- Shut the door
-- ---------------------------------------------------------------------------
--
-- No Fortitude code understands these tables, so reading one is a bug rather
-- than a judgement call. Removing the privilege is what makes that true;
-- db/tests/test_migrations.py asserts no grant comes back.

revoke all on all tables in schema archive from public;
revoke all on all sequences in schema archive from public;
revoke all on schema archive from public;

grant usage, create on schema archive to fortitude_migrator;
