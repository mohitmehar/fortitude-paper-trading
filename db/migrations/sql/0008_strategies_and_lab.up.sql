-- Ready-made strategies, his own strategies, their versions, and backtests.
-- Handover 5.2, "Strategies, lab and paper" (M1–M3, P1–P3, L1–L4).
--
-- `strategy_runs` and the paper tables are not here: a run points at a
-- `risk_limits` row and the paper tables point at a run, so they come after
-- 0010. docs/adr/0004-kisa-schema-mapping.md explains the reordering — the
-- handover's revision list has the same forward references and this is the
-- order that makes every foreign key real on the day it is written.

-- ---------------------------------------------------------------------------
-- strategy_catalogue (M1) — reference
-- ---------------------------------------------------------------------------

create table strategy_catalogue (
  id               uuid primary key default gen_random_uuid(),
  slug             text not null,
  version          integer not null check (version >= 1),
  name             text not null,
  one_liner        text not null,

  -- `strategy_spec.v1` from packages/schemas, validated before insert.
  spec             jsonb not null,
  -- M1: what has to be true before this is even offered to him — budget,
  -- instruments, experience. The menu hides what he cannot use rather than
  -- letting him pick it and then refusing.
  menu_gate        jsonb not null default '{}'::jsonb,
  backtest_summary jsonb not null default '{}'::jsonb,
  published        boolean not null default false,

  created_at       timestamptz not null default now(),

  unique (slug, version)
);

create index strategy_catalogue_published_idx on strategy_catalogue (slug) where published;

-- ---------------------------------------------------------------------------
-- strategies — altered, not recreated
-- ---------------------------------------------------------------------------
--
-- The inherited table is the same thing: a named strategy belonging to a user.
-- What Fortitude adds is where it came from, because the bake-off in Z2 is
-- about exactly that.

alter table strategies add column origin text not null default 'catalogue';
alter table strategies
  add constraint strategies_origin_known
  check (origin in ('plain_words', 'chart_line', 'catalogue'));

alter table strategies add column catalogue_id uuid references strategy_catalogue (id);

alter table strategies
  add constraint strategies_catalogue_origin_has_an_id
  check ((origin = 'catalogue') = (catalogue_id is not null));

comment on column strategies.origin is
  'Z2. Which of the four ways in produced this. Copied onto events.mode, so '
  'the readout is one GROUP BY.';

-- ---------------------------------------------------------------------------
-- strategy_versions (P3)
-- ---------------------------------------------------------------------------
--
-- The inherited table of this name is in `archive`: it held an encrypted spec
-- and a trigger making it immutable. Fortitude stores the spec as jsonb
-- because the risk engine, the backtester and the readback all have to read
-- it, and keeps the immutability — every change is a new version.

create table strategy_versions (
  id                   uuid primary key default gen_random_uuid(),
  strategy_id          uuid not null references strategies (id) on delete cascade,
  -- Denormalised from strategies so RLS can scope this table on its own. Kept
  -- honest by a trigger below rather than by hoping the writer gets it right.
  user_id              uuid not null references users (id) on delete cascade,
  version              integer not null check (version >= 1),

  spec                 jsonb not null,
  -- sha256 of the canonical spec. A backtest and a run both record it, so a
  -- result can be tied to the exact rules that produced it.
  spec_hash            bytea not null,

  -- `rule_readback.v1`: the plain-words version of the spec that he confirmed.
  -- P2's whole point is that he agreed to words, not to JSON.
  readback             jsonb,
  diff                 jsonb,
  assumptions_confirmed boolean not null default false,

  created_by           text not null check (created_by in ('user', 'ai_readback')),
  created_at           timestamptz not null default now(),

  unique (strategy_id, version)
);

create index strategy_versions_latest_idx on strategy_versions (strategy_id, version desc);
create index strategy_versions_user_idx on strategy_versions (user_id);

-- P3: a version is immutable once written, except for confirming an
-- assumption. Editing a spec in place would silently change what a past
-- backtest claims to have run.
create or replace function app.strategy_version_is_immutable() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if new.spec is distinct from old.spec
     or new.spec_hash is distinct from old.spec_hash
     or new.version is distinct from old.version
     or new.strategy_id is distinct from old.strategy_id
     or new.user_id is distinct from old.user_id
     or new.created_at is distinct from old.created_at
  then
    raise exception 'a strategy version is immutable; create a new version instead'
      using errcode = 'restrict_violation';
  end if;
  return new;
end;
$$;

create trigger strategy_versions_immutable
  before update on strategy_versions
  for each row execute function app.strategy_version_is_immutable();

-- The owner of a version is the owner of its strategy. Two tables agreeing by
-- convention is how a cross-user leak gets in, so the database settles it.
create or replace function app.inherit_strategy_owner() returns trigger
  language plpgsql
  set search_path = ''
as $$
declare
  owner uuid;
begin
  select user_id into owner from public.strategies where id = new.strategy_id;
  if owner is null then
    raise exception 'strategy % does not exist', new.strategy_id
      using errcode = 'foreign_key_violation';
  end if;
  if new.user_id is distinct from owner then
    raise exception 'strategy_versions.user_id must match its strategy''s owner'
      using errcode = 'restrict_violation';
  end if;
  return new;
end;
$$;

create trigger strategy_versions_owner_matches
  before insert or update on strategy_versions
  for each row execute function app.inherit_strategy_owner();

-- ---------------------------------------------------------------------------
-- backtests (L2, L3)
-- ---------------------------------------------------------------------------

create table backtests (
  id                  uuid primary key default gen_random_uuid(),
  user_id             uuid not null references users (id) on delete cascade,
  strategy_version_id uuid not null references strategy_versions (id) on delete cascade,

  data_from           timestamptz not null,
  data_to             timestamptz not null,

  -- Reproducibility (L3): these three are what let a run be repeated to the
  -- same number. A result card without them is an anecdote.
  engine_version      text not null,
  cost_profile        jsonb not null default '{}'::jsonb,

  status              text not null default 'queued'
                        check (status in ('queued', 'running', 'done', 'failed', 'cancelled')),
  metrics             jsonb not null default '{}'::jsonb,
  -- L4: the same rules on nearby parameters and nearby windows. A strategy
  -- that only works on one setting is a fitted curve.
  robustness          jsonb not null default '{}'::jsonb,

  error               text,
  started_at          timestamptz,
  finished_at         timestamptz,
  created_at          timestamptz not null default now(),

  constraint backtests_period_is_ordered check (data_to >= data_from)
);

create index backtests_user_idx on backtests (user_id, created_at desc);

create table backtest_trades (
  id           uuid primary key default gen_random_uuid(),
  backtest_id  uuid not null references backtests (id) on delete cascade,
  user_id      uuid not null references users (id) on delete cascade,

  entry_ts     timestamptz not null,
  exit_ts      timestamptz,
  side         text not null check (side in ('long', 'short')),

  entry_px     numeric(38, 18) not null,
  exit_px      numeric(38, 18),
  size         numeric(38, 18) not null check (size > 0),

  fees_usd     numeric(38, 18) not null default 0,
  funding_usd  numeric(38, 18) not null default 0,
  pnl_usd      numeric(38, 18),
  -- R10: the rupee figure is integer paise, converted once at the rate the
  -- run recorded, so the number on the card and the number in the total are
  -- the same number.
  pnl_paise    bigint,

  constraint backtest_trades_exit_is_after_entry
    check (exit_ts is null or exit_ts >= entry_ts)
);

create index backtest_trades_run_idx on backtest_trades (backtest_id, entry_ts);
create index backtest_trades_user_idx on backtest_trades (user_id);
