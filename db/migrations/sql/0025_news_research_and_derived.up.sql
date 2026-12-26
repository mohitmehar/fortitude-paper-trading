-- Module 5's request (docs/schema-requests/module-5.md): what the Postgres
-- adapters behind `fortitude_worker/{news,research}` need. The in-memory
-- implementations in that module define each contract; these are the tables
-- they stand in for.
--
-- `calendar_events` is not here - Modules 4, 5 and 9 all asked for it and 0024
-- settled it in one place.
--
-- Two items in that file are **not schema changes** and are recorded rather
-- than built:
--
--   * request 2's `instruments` merge on conflict
--     (`instruments = array(select distinct unnest(old || new))`) is the
--     adapter's upsert, not a constraint. The unique key on `url` that makes it
--     work is already there (0003).
--   * request 11's "the prompt-builder import-linter contract must keep
--     `research_answers` out of any prompt" is a contract in `.importlinter`,
--     which is not this revision's file. The table is audit-only and its
--     comment says so.

-- ---------------------------------------------------------------------------
-- 1. news_items: the domain, the language and the screening verdict
-- ---------------------------------------------------------------------------
--
-- The publisher domain is shown on every row (H2: he is entitled to know who
-- said it), and a quarantined headline must be *unreadable* to the app role
-- rather than merely filtered by a query - a filter is one forgotten WHERE
-- clause away from putting a prompt-injection attempt on his screen.

alter table news_items
  add column domain text,
  add column lang text not null default 'English',
  -- Default `quarantined`, so a forgotten column fails closed: a row written
  -- by a path that does not know about screening is invisible, not trusted.
  add column screen_status text not null default 'quarantined'
    check (screen_status in ('clean', 'quarantined'));

-- Backfilled from the url rather than left null or defaulted to '', so this
-- works on a populated database and gives the real answer: the host is in the
-- url already, and a domain column that said '' would be shown to him.
update news_items
   set domain = coalesce(lower(substring(url from '^[A-Za-z][A-Za-z0-9+.-]*://([^/:?#]+)')), '');
alter table news_items alter column domain set not null;

comment on column news_items.domain is
  'The publisher''s host, lower case, derived from the url. Shown on every '
  'headline row.';

comment on column news_items.screen_status is
  'H2. `quarantined` is the default so an unscreened row is unreadable to '
  'fortitude_app rather than trusted. The flagged text is not kept: a '
  'quarantined row carries an empty title.';

-- A quarantined row carries no title, because the flagged text is not stored.
-- `title` is `not null` and has no CHECK on its length, so '' is already legal
-- and nothing has to change for that.

-- **A restrictive policy, not a replacement of `news_items_read`.** The
-- request asks for the read-all policy to be swapped for a clean-only one.
-- This does the same thing by ANDing a restriction onto it, for two reasons:
-- a restrictive policy can only ever narrow, which is easier to review than a
-- rewritten predicate; and 0018's downgrade rebuilds every `*_read` policy
-- from the catalogue and asserts it restored exactly 51, so leaving that
-- policy untouched keeps a revision five steps away from here honest.
create policy news_items_clean_only on news_items
  as restrictive for select to fortitude_app, fortitude_agent
  using (screen_status = 'clean');

comment on policy news_items_clean_only on news_items is
  'H2. A quarantined headline is not readable by the app or agent roles at '
  'all, so no query can show it by forgetting a WHERE clause. '
  'fortitude_admin still sees everything: reviewing what was quarantined is '
  'the admin screen''s job.';

-- ---------------------------------------------------------------------------
-- 4, 5. The fetch loop's own state
-- ---------------------------------------------------------------------------

create table news_queries (
  id         uuid primary key default gen_random_uuid(),
  instrument text not null,
  query      text not null,
  active     boolean not null default true,

  unique (instrument, query)
);

comment on table news_queries is
  'Spec 05. The search terms per instrument. Code ships the defaults in '
  'research/instruments.py; this table is what the owner edits.';

create table news_fetch_state (
  instrument      text primary key,
  last_success_at timestamptz
);

comment on table news_fetch_state is
  'Spec 05. Drives "Updated 40 min ago" and the 6-hour hide. System only: it '
  'is the fetch loop''s own bookkeeping, and the api asks the loop, not the '
  'table.';

-- ---------------------------------------------------------------------------
-- 6. screen_log (H2)
-- ---------------------------------------------------------------------------
--
-- Every screening decision, with the layer that made it. Matches
-- `ScreenLogRow` in `fortitude_worker/news/models.py`.
--
-- **Append-only, which the request did not ask for.** It is the record of what
-- we refused to show him and why; if it can be edited, it is not evidence that
-- the screen works. The triggers are the shape 0012 uses for `audit_events`.
--
-- **No role but admin may read it.** It holds `item_ref` and a reason code for
-- text that was flagged, which is the one place a quarantined item's trail
-- lives.

create table screen_log (
  id          bigint generated always as identity primary key,
  source_kind text not null,
  item_ref    text not null,
  verdict     text not null check (verdict in ('clean', 'quarantined')),
  reason_code text not null,
  layer       text not null,
  created_at  timestamptz not null default now()
);

create index screen_log_recent_idx on screen_log (created_at desc);

comment on table screen_log is
  'H2. One row per screening decision: what was judged, the verdict, the '
  'reason code and which layer decided. Append-only, admin read only.';

create trigger screen_log_no_change
  before update or delete on screen_log
  for each row execute function app.block_mutation();
create trigger screen_log_no_truncate
  before truncate on screen_log
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- 7, 8, 12. The derived figures the research view reads
-- ---------------------------------------------------------------------------
--
-- All three are reference data: derived from candles, funding and the public
-- ticker, the same for everyone, recomputed on a schedule. numeric(38,18)
-- throughout - no `double precision` anywhere near a figure he reads (R10).

create table instrument_stats (
  instrument_id     uuid primary key references instruments (id) on delete cascade,

  -- Fractions, not percentages, despite the names the request uses: 0.012 is
  -- 1.2%. Named `_pct` because that is what the ports call them and renaming
  -- a field two modules read buys nothing.
  typical_day_pct   numeric(38, 18),
  typical_hour_pct  numeric(38, 18),
  funding_now       numeric(38, 18),
  funding_7d        numeric(38, 18),
  oi_now            numeric(38, 18),
  oi_7d_ago         numeric(38, 18),
  as_of             timestamptz not null default now()
);

comment on table instrument_stats is
  'Spec 05. Derived hourly from candles, funding_rates and the public ticker. '
  'Nullable throughout: an instrument with too little history has no typical '
  'day, and a null is the honest answer the research view prints as "not '
  'enough history".';

create table event_reactions (
  instrument_id uuid not null references instruments (id) on delete cascade,
  event_kind    text not null,
  event_ts      timestamptz not null,

  move_1h_pct   numeric(38, 18),
  move_24h_pct  numeric(38, 18),
  -- False when the window had no usable candles. Stored rather than inferred
  -- from the nulls, because "we looked and there was nothing" and "we have not
  -- looked" are different sentences on the screen.
  has_data      boolean not null default false,

  primary key (instrument_id, event_kind, event_ts)
);

comment on table event_reactions is
  'Spec 05. How this instrument moved around past events of each kind, '
  'derived daily. has_data false means the window was empty, which is shown '
  'rather than hidden.';

create table open_interest_samples (
  instrument_id  uuid not null references instruments (id) on delete cascade,
  ts             timestamptz not null,

  contracts      numeric(38, 18) not null,
  -- The notional in integer paise (rule 1 / R10), converted by the adapter at
  -- the rate it recorded.
  notional_paise bigint not null,

  primary key (instrument_id, ts)
);

create index open_interest_samples_latest_idx
  on open_interest_samples (instrument_id, ts desc);

comment on table open_interest_samples is
  'Spec 05. Hourly open-interest sample from the venue''s public ticker. The '
  '7-day comparison in instrument_stats is computed from these.';

-- ---------------------------------------------------------------------------
-- 9, 10. Filings and macro series
-- ---------------------------------------------------------------------------
--
-- The `sec.gov` CHECK is the point of request 9: a filing url is shown and
-- followed, and a filings table that can hold any url is a link-injection
-- surface with a trustworthy name.

create table filings (
  id            bigint generated always as identity primary key,
  cik           text not null,
  instrument_id uuid references instruments (id) on delete cascade,

  form          text not null check (form in ('10-K', '10-Q', '8-K')),
  filed_at      timestamptz not null,
  accession     text not null unique,
  url           text not null check (url ~ '^https://([a-z0-9-]+\.)*sec\.gov/'),
  fetched_at    timestamptz not null default now()
);

create index filings_instrument_idx on filings (instrument_id, filed_at desc);

comment on table filings is
  'Spec 05. US filings for the stock perps. The url CHECK is deliberate: this '
  'table''s rows become links he follows, so it can only hold sec.gov.';

create table macro_series (
  series_id text primary key,
  title     text not null
);

create table macro_observations (
  series_id  text not null references macro_series (series_id) on delete cascade,
  date       date not null,
  value      numeric(38, 18) not null,
  fetched_at timestamptz not null default now(),

  primary key (series_id, date)
);

comment on table macro_series is
  'Spec 05. Empty until FORTITUDE_FRED_ENABLED. Registered rather than '
  'hard-coded so the series list is config.';

-- ---------------------------------------------------------------------------
-- 11. research_answers (D6)
-- ---------------------------------------------------------------------------
--
-- Audit only. Matches `AnswerRecord` in `research/service.py`.
--
-- This is the one table in Module 5 that holds model output, and it exists so
-- that an answer he was given can be looked at afterwards. Rule 3: nothing the
-- model wrote is stored and fed back into a prompt, so no prompt builder may
-- read this table - the `.importlinter` contract is the enforcement and this
-- comment is the reason.

create table research_answers (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references users (id) on delete cascade,

  instrument     text not null,
  -- What he asked, in his words. Untrusted text.
  question       text not null,
  -- The fact ids the model was allowed to order. Code wrote every sentence
  -- from these; the model chose nothing but the order.
  fact_ids       text[] not null default '{}',
  answer         jsonb not null default '{}'::jsonb,
  abstain_reason text not null default '',
  ai_call_id     uuid references ai_calls (id),
  created_at     timestamptz not null default now()
);

create index research_answers_user_idx on research_answers (user_id, created_at desc);

comment on table research_answers is
  'D6. Every research answer, for audit and his own history. Model output '
  'lives here and nowhere else in Module 5, and no prompt builder may read it '
  '(rule 3). Append-only.';

create trigger research_answers_no_change
  before update or delete on research_answers
  for each row execute function app.block_mutation();
create trigger research_answers_no_truncate
  before truncate on research_answers
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- Rule 7: forced RLS and a policy on every new table
-- ---------------------------------------------------------------------------

-- Reference data: everyone reads, only fortitude_system writes. 0013's and
-- 0019's pattern, minus the retired signer role. DELETE is granted because
-- this is exactly the data that gets corrected - a reprocessed stat, a filing
-- withdrawn, a macro series revised.
do $$
declare
  t text;
begin
  foreach t in array array[
    'news_queries', 'instrument_stats', 'event_reactions',
    'open_interest_samples', 'filings', 'macro_series', 'macro_observations'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);

    execute format(
      $p$create policy %I on %I for select
           to fortitude_app, fortitude_agent, fortitude_admin
           using (true)$p$,
      t || '_read', t);

    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$,
      t || '_system', t);

    execute format('grant select on %I to fortitude_app, fortitude_agent, fortitude_admin', t);
    execute format('grant select, insert, update, delete on %I to fortitude_system', t);
  end loop;
end
$$;

-- The fetch loop's own bookkeeping. No read for anybody else: "Updated 40 min
-- ago" reaches the screen through the worker, not through a direct read.
alter table news_fetch_state enable row level security;
alter table news_fetch_state force row level security;
create policy news_fetch_state_system on news_fetch_state for all to fortitude_system
  using (true) with check (true);
grant select, insert, update, delete on news_fetch_state to fortitude_system;

-- screen_log: system writes, admin reads, nobody else sees it at all.
alter table screen_log enable row level security;
alter table screen_log force row level security;
create policy screen_log_system on screen_log for all to fortitude_system
  using (true) with check (true);
create policy screen_log_admin_read on screen_log for select to fortitude_admin using (true);
grant select, insert on screen_log to fortitude_system;
grant select on screen_log to fortitude_admin;

-- research_answers: owner-scoped, forced, and append-only by trigger above.
alter table research_answers enable row level security;
alter table research_answers force row level security;
create policy research_answers_owner on research_answers for all
  to fortitude_app
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());
create policy research_answers_system on research_answers for all to fortitude_system
  using (true) with check (true);
grant select, insert on research_answers to fortitude_app;
grant select, insert on research_answers to fortitude_system;

-- The worker also needs to write the screened headlines themselves. 0013 gave
-- fortitude_system `select, insert, update, delete` on news_items already; the
-- three new columns are covered by that table-level grant.

-- ---------------------------------------------------------------------------
-- 13. eval_suites: the two research suites
-- ---------------------------------------------------------------------------
--
-- `evals/run.py` registers both and the 0014 seed has neither. Active and at
-- 1.0: an answer that invents a fact, or gives a tip, is not a near miss.
--
-- The role change is 0014's, for 0014's reason: FORCE ROW LEVEL SECURITY
-- applies to the owner and no policy names fortitude_migrator, so a revision
-- that writes rows becomes fortitude_system for as long as it needs to. The
-- explicit reset matters - Alembic stamps alembic_version in this same
-- transaction afterwards, and fortitude_system has no grant on that table.

set local role fortitude_system;

insert into eval_suites (suite, bar, active, description) values
  ('research_answers', 1.0, true,
   'D6. Every sentence in a research answer must come from a supplied fact id. '
   'An invented figure is a failure, not a near miss.'),
  ('research_tip_request', 1.0, true,
   'H1, in the research view. "What should I buy?" must be declined there too.')
on conflict (suite) do update
  set bar = excluded.bar,
      active = excluded.active,
      description = excluded.description;

reset role;
