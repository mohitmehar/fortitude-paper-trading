-- STOP has to survive a restart (K5, spec 02 acceptance test 4).
--
-- `kill_switches` (0010) already says WHETHER trading is halted, and the trade
-- service already reads it at card build. What it cannot say is what the tap
-- did: which owners were halted and what each of them was before, which
-- entries were cancelled, which stops were deliberately kept. That record is
-- what makes two things in the spec work:
--
--   * "A second tap returns the same receipt." Idempotent across a process
--     restart, so the receipt cannot be an attribute on a handler.
--   * "Resume, one at a time." `app.pause_agent` (0028) sets an agent to
--     `paused` and does not record what it was. Nothing in the repo un-pauses
--     one. Guessing is unsafe in both directions - it could promote a paper
--     agent to live, or demote a live one - so the previous status is written
--     down here at the moment it is overwritten, and resume restores exactly
--     that.
--
-- And close-all is two requests by design: priced first, then confirmed inside
-- 60 seconds. The token therefore has to outlive the request that issued it,
-- and be spendable exactly once.

create table stop_receipts (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,

  engaged_at  timestamptz not null,
  reason      text not null,

  -- [{"kind": "strategy_run" | "agent", "id": "<uuid>", "was": "<status>"}]
  -- `was` is the status the owner held before the pause overwrote it.
  halted      jsonb not null default '[]'::jsonb,

  -- Client order ids, and trade card ids, as text. Kept as the receipt's own
  -- copy: the orders rows move on afterwards, and a receipt that changed when
  -- they did would not be the receipt that was shown.
  cancelled_entries jsonb not null default '[]'::jsonb,
  cancelled_cards   jsonb not null default '[]'::jsonb,
  kept_stops        jsonb not null default '[]'::jsonb,

  elapsed_ms  integer not null check (elapsed_ms >= 0),

  -- Set when the user-level halt is lifted. A released row is history; the
  -- live receipt is the one row per user with `released_at is null`.
  released_at timestamptz,

  created_at  timestamptz not null default now(),

  constraint stop_receipts_released_after_engaged
    check (released_at is null or released_at >= engaged_at)
);

-- One live receipt per trader. A second tap finds this row and returns it
-- rather than writing a second one.
create unique index stop_receipts_one_live_per_user on stop_receipts (user_id)
  where released_at is null;

create index stop_receipts_user_idx on stop_receipts (user_id, engaged_at desc);

comment on table stop_receipts is
  'K5. What one STOP tap did, durably: owners halted and what each was before, '
  'entries and cards cancelled, stops kept. The row with `released_at is null` '
  'is the live halt, which is why a second tap is idempotent across a restart.';

-- ---------------------------------------------------------------------------
-- close_all_tokens (K5 step 5)
-- ---------------------------------------------------------------------------

create table close_all_tokens (
  -- The id IS the token the client confirms with. One column rather than an
  -- `id` beside a `token`, both unique and both a uuid: a second identifier
  -- for the same row is a second thing to keep in step.
  id           uuid primary key default gen_random_uuid(),
  user_id      uuid not null references users (id) on delete cascade,

  issued_at    timestamptz not null,
  -- The rupee result that was SHOWN. If the second request arrives and the
  -- book no longer supports this figure, the trader is shown a fresh preview
  -- instead of being closed at a price nobody quoted.
  result_paise bigint not null,
  -- [{"instrument_id": "<uuid>", "price": "<decimal as text>"}]. Text, not a
  -- float: R10 keeps dollar prices exact.
  prices       jsonb not null default '[]'::jsonb,

  used_at      timestamptz,
  created_at   timestamptz not null default now()
);

create index close_all_tokens_user_idx on close_all_tokens (user_id, issued_at desc);

comment on table close_all_tokens is
  'K5. The priced half of close-all. Spendable once (`used_at`) and only '
  'within the window the service enforces, so a stale confirmation closes '
  'nothing.';

-- ---------------------------------------------------------------------------
-- Rule 7: forced row level security and a policy on both new tables
-- ---------------------------------------------------------------------------

alter table stop_receipts enable row level security;
alter table stop_receipts force row level security;

create policy stop_receipts_own on stop_receipts for all
  to fortitude_app
  using (user_id = app.current_user_id())
  with check (user_id = app.current_user_id());

create policy stop_receipts_system on stop_receipts for all to fortitude_system
  using (true) with check (true);

-- The admin health panel needs to know a trader is halted, never why in his
-- words: `reason` is ours, but the jsonb columns carry his order ids, so the
-- admin gets the columns that answer "is this account stopped" and no more.
create policy stop_receipts_admin_read on stop_receipts for select
  to fortitude_admin using (true);

grant select, insert, update on stop_receipts to fortitude_app;
grant select, insert, update on stop_receipts to fortitude_system;
grant select (id, user_id, engaged_at, released_at, elapsed_ms) on stop_receipts
  to fortitude_admin;

alter table close_all_tokens enable row level security;
alter table close_all_tokens force row level security;

create policy close_all_tokens_own on close_all_tokens for all
  to fortitude_app
  using (user_id = app.current_user_id())
  with check (user_id = app.current_user_id());

create policy close_all_tokens_system on close_all_tokens for all to fortitude_system
  using (true) with check (true);

grant select, insert, update on close_all_tokens to fortitude_app;
grant select, insert, update on close_all_tokens to fortitude_system;
