-- Venue connections, the signer's ledger, and the reference and market data.
-- Handover 5.2, "Venue" and "Reference and market data".
--
-- Two conventions that this file is where they first bite:
--
--   R10. USD prices and contract maths are numeric(38, 18) — exact decimal,
--   never float, and wide enough that a notional in a thin instrument does not
--   lose the tick. Rupees are integer paise and appear in later revisions.
--
--   R11. Everything is timestamptz, which Postgres stores as UTC. The only
--   local-time column in the whole schema is `market_holidays.close_time_local`
--   and `user_preferences.quiet_*`, both of which are wall-clock ideas.

-- ---------------------------------------------------------------------------
-- venue_connections (G9)
-- ---------------------------------------------------------------------------

-- The inherited table of this name is in `archive`: it held one read-only
-- credential blob. This one holds an envelope-encrypted trading key with the
-- KMS ARN that wrapped it and a verification lifecycle, because R2 says the
-- signer is the only thing that can decrypt it and R3 says we check what the
-- key is allowed to do before we trust it.
create table venue_connections (
  id                 uuid primary key default gen_random_uuid(),
  user_id            uuid not null references users (id) on delete cascade,

  venue              text not null default 'delta_india'
                       check (venue in ('delta_india')),
  env                text not null check (env in ('testnet', 'live')),
  label              text not null default '',

  -- The last four characters of the api key, so a screen can say which key
  -- this is without holding the key. Four characters of a long random string
  -- identifies nothing on its own (R9).
  key_hint           text not null check (length(key_hint) <= 4),

  -- Envelope encryption: the key pair is sealed under a data key, and the data
  -- key is sealed under KMS. Plaintext never reaches Postgres, and the
  -- ciphertext holds {"api_key": …, "api_secret": …} as JSON.
  secret_ciphertext  bytea not null,
  dek_ciphertext     bytea not null,
  kms_key_arn        text not null,
  -- AWS KMS encryption context, which is authenticated additional data: a
  -- ciphertext stolen from this row cannot be decrypted under a different
  -- user_id even by something holding the KMS grant.
  enc_context        jsonb not null default '{}'::jsonb,

  status             text not null default 'pending'
                       check (status in ('pending', 'verified', 'invalid', 'revoked')),
  -- R3: we need to know this is a sub-account, not the main one. `profile`
  -- means Delta's own endpoint told us; `attested` means he told us and we
  -- have it in writing; `failed` means we could not establish it.
  sub_account_check  text not null default 'failed'
                       check (sub_account_check in ('profile', 'attested', 'failed')),
  rights_reported    jsonb,
  ip_whitelist_ok    boolean not null default false,

  verified_at        timestamptz,
  last_check_at      timestamptz,
  revoked_at         timestamptz,
  -- Bumped on every rotation, so a signer holding a stale DEK can tell.
  version            integer not null default 1 check (version >= 1),
  created_at         timestamptz not null default now(),

  constraint venue_connections_verified_has_a_time
    check ((status = 'verified') = (verified_at is not null)),
  constraint venue_connections_revoked_has_a_time
    check ((status = 'revoked') = (revoked_at is not null))
);

-- One usable connection per venue per environment. Partial, so a revoked or
-- invalid key stays on the row for the audit trail without blocking a new one.
create unique index venue_connections_one_live_per_env
  on venue_connections (user_id, venue, env)
  where status in ('pending', 'verified');

create index venue_connections_user_idx on venue_connections (user_id, env);

comment on table venue_connections is
  'G9. A trade-only key on a Delta sub-account. Only services/signer may '
  'decrypt it (R2); the api sees status columns and key_hint.';

-- G4: terms accepted before a key is accepted. A trigger rather than an
-- application check, because the order matters legally and a missed branch in
-- the API would be a silent failure.
create or replace function app.require_terms_consent() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if not exists (
    select 1 from public.consents
     where user_id = new.user_id and kind = 'terms'
  ) then
    raise exception 'G4: terms must be accepted before a venue key is stored'
      using errcode = 'restrict_violation';
  end if;
  return new;
end;
$$;

create trigger venue_connections_require_consent
  before insert on venue_connections
  for each row execute function app.require_terms_consent();

-- ---------------------------------------------------------------------------
-- signer_ledger (R12)
-- ---------------------------------------------------------------------------

-- Written by the signer before it sends and updated after. A restart in the
-- middle of a send finds the row here, so the same intent is never sent twice
-- (handover 6.2, must-pass test 6).
create table signer_ledger (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null references users (id) on delete cascade,

  -- Our own order id, created before the request goes out. Unique across the
  -- table, not per user: it is what dedupe keys on, and a collision between
  -- two users would be a bug worth failing on.
  client_order_id text not null unique,
  intent_digest   bytea not null,

  rpc             text not null check (
                    rpc in ('place_bracket', 'cancel_order', 'replace_stop',
                            'close_position', 'read_positions', 'read_wallet',
                            'read_fills', 'set_leverage', 'verify_key')
                  ),
  status          text not null default 'accepted'
                    check (status in ('accepted', 'sent', 'acked', 'failed')),
  -- Redacted before it is written (R9): no signatures, no api keys.
  venue_response  jsonb,

  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create index signer_ledger_user_idx on signer_ledger (user_id, created_at desc);
create index signer_ledger_digest_idx on signer_ledger (intent_digest);

-- ---------------------------------------------------------------------------
-- instruments (O1)
-- ---------------------------------------------------------------------------

create table instruments (
  id                   uuid primary key default gen_random_uuid(),
  venue                text not null default 'delta_india'
                         check (venue in ('delta_india')),
  env                  text not null check (env in ('testnet', 'live')),
  symbol               text not null,
  product_id           integer not null,

  -- What a person is shown. The PRD's example is "Silver (tracks the SLV
  -- fund)": the point is that nobody has to know what a perp is.
  display_name         text not null,
  underlying_symbol    text,

  contract_value       numeric(38, 18) not null check (contract_value > 0),
  contract_unit        text not null default '',
  quoting_asset        text not null,
  settling_asset       text not null,

  tick_size            numeric(38, 18) not null check (tick_size > 0),
  min_size_contracts   integer not null default 1 check (min_size_contracts >= 1),
  maker_fee_rate       numeric(38, 18) not null default 0,
  taker_fee_rate       numeric(38, 18) not null default 0,
  max_leverage_venue   numeric(38, 18) not null check (max_leverage_venue >= 1),

  funding_interval_hours integer not null default 8
                         check (funding_interval_hours > 0),
  market_hours_profile text not null
                         check (market_hours_profile in ('us_equity', 'gold_24x5', 'always')),

  -- Not tradeable until the spread check has passed. Default false, so a
  -- freshly synced product cannot be traded by accident.
  listed               boolean not null default false,
  spread_bps_last      numeric(38, 18),
  spread_checked_at    timestamptz,

  raw                  jsonb not null default '{}'::jsonb,
  updated_at           timestamptz not null default now(),

  unique (venue, env, symbol),
  unique (venue, env, product_id)
);

create index instruments_listed_idx on instruments (venue, env) where listed;

comment on column instruments.listed is
  'O1. Set only after the spread check. The risk engine refuses an entry on an '
  'unlisted instrument, which is also how a venue we do not understand yet '
  'fails closed.';

-- ---------------------------------------------------------------------------
-- series and candles (T5, L1)
-- ---------------------------------------------------------------------------

create table series (
  id            uuid primary key default gen_random_uuid(),
  source        text not null check (source in ('delta', 'underlying', 'derived')),
  symbol        text not null,
  instrument_id uuid references instruments (id) on delete cascade,
  -- R16. An `internal` series may be used for a calculation and may never
  -- reach a screen, because the data licence does not allow redistribution.
  licence_tag   text not null check (licence_tag in ('displayable', 'internal')),
  created_at    timestamptz not null default now(),

  unique (source, symbol)
);

comment on column series.licence_tag is
  'R16. `internal` never reaches a screen. The web API filters on this column, '
  'and a chart endpoint that forgets to is a licence breach, not a bug.';

create table candles (
  series_id  uuid not null references series (id) on delete cascade,
  resolution text not null check (resolution in ('1m', '15m', '1h', '1d')),
  ts         timestamptz not null,

  open       numeric(38, 18) not null,
  high       numeric(38, 18) not null,
  low        numeric(38, 18) not null,
  close      numeric(38, 18) not null,
  volume     numeric(38, 18) not null default 0,

  primary key (series_id, resolution, ts),
  constraint candles_high_is_highest check (high >= low)
);

create table funding_rates (
  instrument_id  uuid not null references instruments (id) on delete cascade,
  ts             timestamptz not null,
  -- A decimal fraction of notional. Positive means longs paid shorts.
  rate           numeric(38, 18) not null,
  interval_hours integer not null default 8 check (interval_hours > 0),
  -- Delta publishes a predicted rate before it settles. Both are kept, because
  -- "what will this cost me to hold" uses the prediction and "what did it
  -- cost" uses the settled one.
  predicted      boolean not null default false,

  primary key (instrument_id, ts)
);

create index funding_rates_recent_idx on funding_rates (instrument_id, ts desc);

-- UNLOGGED on purpose: this is the latest tick, rebuilt from the venue in
-- seconds. Not writing WAL for it is the difference between a price table that
-- keeps up and one that is the slowest thing in the loop. It does not survive
-- a crash, and the reconciler reloads it on start (F14).
create unlogged table prices_latest (
  instrument_id uuid primary key references instruments (id) on delete cascade,
  mark          numeric(38, 18),
  index_price   numeric(38, 18),
  best_bid      numeric(38, 18),
  best_ask      numeric(38, 18),
  last          numeric(38, 18),
  ts            timestamptz not null default now()
);

comment on table prices_latest is
  'Drives the staleness checks: marked stale at 10 s, blocks an entry at 30 s '
  '(R6). UNLOGGED because it is a cache of the venue, not a record.';

-- ---------------------------------------------------------------------------
-- Calendars and news (T5, T6)
-- ---------------------------------------------------------------------------

create table market_holidays (
  market           text not null check (market in ('NYSE')),
  date             date not null,
  kind             text not null check (kind in ('closed', 'early_close')),
  -- Local to the market, which is the only way an early close is stated.
  close_time_local time,

  primary key (market, date),
  constraint market_holidays_early_close_has_a_time
    check ((kind = 'early_close') = (close_time_local is not null))
);

create table calendar_events (
  id          uuid primary key default gen_random_uuid(),
  ts          timestamptz not null,
  kind        text not null check (kind in ('FOMC', 'CPI', 'EIA', 'earnings')),
  instruments text[] not null default '{}',
  title       text not null,
  source_url  text,
  created_at  timestamptz not null default now()
);

create index calendar_events_ts_idx on calendar_events (ts);

create table news_items (
  id          uuid primary key default gen_random_uuid(),
  ts          timestamptz not null,
  source      text not null,
  url         text not null,
  title       text not null,
  instruments text[] not null default '{}',
  fetched_at  timestamptz not null default now(),

  unique (url)
);

create index news_items_ts_idx on news_items (ts desc);

comment on table news_items is
  'T5. Headlines and links only. The body is never stored and never fetched '
  'except through fortitude_core.net.safe_fetch (R5).';
