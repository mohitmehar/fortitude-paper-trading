-- Module 4's request (docs/schema-requests/module-4.md): the five tables the
-- trading screens own, plus the `calendar_events` columns that Modules 4, 5
-- and 9 all asked for in different words.
--
-- **The calendar, reconciled.** Three request files want the same table
-- changed:
--
--   * Module 4 asked for `name`, `starts_at`, `importance`, `entered_at` and
--     kinds `(FOMC, CPI, jobs, EIA, OPEC, RBI, earnings)`;
--   * Module 5 asked for kinds `JOBS`, `OPEC`, `RBI` and `updated_at`
--     ("or reuse created_at");
--   * Module 9 asked for the same three kinds plus `result`.
--
-- What is built:
--
--   * **`ts` and `title` keep their names.** 0007 created them and the code
--     that reads this table is already written against them -
--     `fortitude_worker.research.ports.CalendarEvent` and
--     `fortitude_agent.domain.CalendarEvent` both have `ts` and `title`.
--     Renaming to `starts_at` / `name` would break two modules to satisfy a
--     third that has not wired itself up yet.
--   * **`updated_at`, not `entered_at`.** Module 5 reads
--     `CalendarEvent.updated_at` for every event stamp; Module 4 only needs
--     "Calendar last updated ..." and the newest `updated_at` answers it. One
--     column, and it is the one with a reader.
--   * **Uppercase `JOBS`, `OPEC`, `RBI`.** Two of the three requests spell them
--     that way, and the three kinds already in the CHECK are uppercase
--     acronyms. `earnings` stays lower case: it is a word, not an acronym, and
--     changing it would rewrite rows for no gain.

-- ---------------------------------------------------------------------------
-- calendar_events: the kinds, the importance, the stamp and the result
-- ---------------------------------------------------------------------------

alter table calendar_events drop constraint if exists calendar_events_kind_check;
alter table calendar_events
  add constraint calendar_events_kind_known check (
    kind in ('FOMC', 'CPI', 'JOBS', 'EIA', 'OPEC', 'RBI', 'earnings')
  );

alter table calendar_events
  -- Spec 04: the chart marks high-importance events and dims the rest.
  -- Defaulted rather than nullable, because an event of unknown importance is
  -- shown somewhere, and `medium` is the choice that neither shouts nor hides.
  add column importance text not null default 'medium'
    check (importance in ('high', 'medium', 'low')),
  -- Module 5's event stamp, and Module 4's "Calendar last updated ...". The
  -- weekly CSV import stamps it; the screen warns once the newest row is more
  -- than 8 days old.
  add column updated_at timestamptz not null default now(),
  -- Module 9: entered by hand after the event, and what drives an
  -- `event_result` invalidation on a card that was taken because of it.
  -- Untrusted free text in the sense that matters: it is shown, never obeyed.
  add column result text;

comment on column calendar_events.updated_at is
  'When this row was last written by the weekly import. S10 shows "Our '
  'calendar - updated <date>" from the newest value, and warns past 8 days '
  '(spec 04, Assumption).';

comment on column calendar_events.result is
  'What happened, entered by hand after the event. Module 9 watches it: a '
  'card taken on a thesis about this event is invalidated when the result '
  'contradicts it.';

-- ---------------------------------------------------------------------------
-- chart_drawings (T3)
-- ---------------------------------------------------------------------------
--
-- Spec 04's test 4 - "a drawing survives reload and shows only for its owner" -
-- cannot pass at all without this table: the chart keeps drawn lines in
-- component state today.

create table chart_drawings (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  instrument_id uuid not null references instruments (id) on delete cascade,

  kind          text not null check (kind in ('horizontal', 'trend', 'zone')),
  -- `[{"time": ..., "price": "118432.5"}, ...]`. Prices are strings because
  -- they are Decimal: a JSON number is a float, and a line he drew is a line a
  -- rule can be built on.
  points        jsonb not null,
  style         jsonb not null default '{}'::jsonb,

  -- A line he turned into a price alert. Null is the common case.
  alert_id      uuid references alerts (id) on delete set null,
  created_at    timestamptz not null default now(),

  constraint chart_drawings_points_is_an_array check (jsonb_typeof(points) = 'array')
);

create index chart_drawings_user_instrument_idx
  on chart_drawings (user_id, instrument_id);

comment on table chart_drawings is
  'T3. Lines, trend lines and zones he drew, per instrument. Points carry '
  'prices as strings (Decimal, not float) because a drawn line can become a '
  'rule''s level.';

-- ---------------------------------------------------------------------------
-- trade_pattern_tags (T12)
-- ---------------------------------------------------------------------------
--
-- The eight patterns are spec 04's own list, in the same order, and match
-- `NudgePattern` in `apps/web/lib/contracts.ts`.
--
-- **Never aggregated across users.** There is no policy here that reads
-- another trader's rows and no grant that would let one: the only cross-user
-- policy is `fortitude_system`'s, which is the engine writing the tag at entry.
--
-- **`cleared_at` instead of a DELETE grant.** Spec 04 says the habit profile
-- is "visible, resettable" and that a reset "clears the tags and counts, not
-- his fills". 0013's rule is that nothing in this schema is deleted - it is
-- closed, revoked, cancelled or superseded - so a reset stamps `cleared_at`
-- and the profile counts `where cleared_at is null`. He gets the same screen;
-- the row that explains a past nudge is still there to explain it.

create table trade_pattern_tags (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  position_id uuid not null references positions (id) on delete cascade,

  pattern     text not null check (
                pattern in ('revenge_trade', 'sizing_up_after_a_loss',
                            'widening_the_stop', 'averaging_down', 'overtrading',
                            'chasing_a_move', 'trading_into_an_event', 'late_night')
              ),
  tagged_at   timestamptz not null default now(),
  -- Set by a habit-profile reset (S32). Nothing is deleted.
  cleared_at  timestamptz,

  -- One tag of a kind per trade. A position that is both a revenge trade and
  -- late at night carries two rows, which is the honest answer.
  unique (position_id, pattern)
);

create index trade_pattern_tags_profile_idx
  on trade_pattern_tags (user_id, pattern) where cleared_at is null;

comment on table trade_pattern_tags is
  'T12. Which costly habit a trade matched, tagged at entry from his own '
  'fills. Never pooled: every read is scoped to one user_id, and no policy '
  'here can see another''s rows.';

-- ---------------------------------------------------------------------------
-- nudge_events (T12)
-- ---------------------------------------------------------------------------
--
-- What he was shown and what he did about it. Append-only: the bake-off and
-- the habit profile both read it, and "did the nudge work" is not a question
-- you can answer from a table that can be edited afterwards.
--
-- `wording_source` is the honest half of rule 3: the AI only words the
-- sentence, from numbers code supplied, and `fixed` is what is shown when it
-- fails, is too slow or fails validation. Storing which one he actually saw is
-- how the eval set is graded against reality.

create table nudge_events (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references users (id) on delete cascade,
  card_id        uuid not null references trade_cards (id) on delete cascade,

  pattern        text not null check (
                   pattern in ('revenge_trade', 'sizing_up_after_a_loss',
                               'widening_the_stop', 'averaging_down', 'overtrading',
                               'chasing_a_move', 'trading_into_an_event', 'late_night')
                 ),
  wording_source text not null check (wording_source in ('ai', 'fixed')),
  action         text not null check (action in ('go_ahead', 'wait_30', 'cancel')),

  -- The cost line as it was shown: `[{"text": ...}, {"paise": 600000}, ...]`.
  -- Parts, not a sentence, so a rupee figure inside it is still integer paise.
  cost_json      jsonb not null default '[]'::jsonb,
  created_at     timestamptz not null default now(),

  constraint nudge_events_cost_is_an_array check (jsonb_typeof(cost_json) = 'array')
);

create index nudge_events_user_idx on nudge_events (user_id, created_at desc);

comment on table nudge_events is
  'T12. One row per nudge shown, with whose wording it was and what he chose. '
  'Append-only.';

create trigger nudge_events_no_change
  before update or delete on nudge_events
  for each row execute function app.block_mutation();
create trigger nudge_events_no_truncate
  before truncate on nudge_events
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- explainer_seen (T13)
-- ---------------------------------------------------------------------------
--
-- Which plain-words explanations he has already read, so the same term does
-- not interrupt him twice. Keyed on the pair, so an upsert is the natural
-- write.

create table explainer_seen (
  user_id  uuid not null references users (id) on delete cascade,
  term     text not null,
  seen_at  timestamptz not null default now(),

  primary key (user_id, term)
);

comment on table explainer_seen is
  'T13. A term whose explainer he has read. Keyed on (user_id, term): an '
  'upsert bumps seen_at, so UPDATE is granted here and nowhere else in this '
  'revision.';

-- ---------------------------------------------------------------------------
-- Rule 7: forced RLS and a policy on all four new tables
-- ---------------------------------------------------------------------------
--
-- 0013's user-scoped pattern, minus the retired signer role. `calendar_events`
-- already has its reference-data pair from 0013 and keeps it.

do $$
declare
  t text;
begin
  foreach t in array array[
    'chart_drawings', 'trade_pattern_tags', 'nudge_events', 'explainer_seen'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);

    execute format(
      $p$create policy %I on %I for all
           to fortitude_app
           using (user_id = app.current_user_id())
           with check (user_id = app.current_user_id())$p$,
      t || '_owner', t);

    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$,
      t || '_system', t);

    execute format('grant select, insert on %I to fortitude_app', t);
    execute format('grant select, insert on %I to fortitude_system', t);
  end loop;
end
$$;

-- UPDATE where there is a reason for one, and nowhere else.
--   chart_drawings     he moves a line he drew, and attaches an alert to it
--   trade_pattern_tags the habit-profile reset stamps cleared_at
--   explainer_seen     the upsert bumps seen_at
-- `nudge_events` gets none: it is append-only by trigger above.
grant update on chart_drawings to fortitude_app, fortitude_system;
grant update (cleared_at) on trade_pattern_tags to fortitude_app;
grant update on trade_pattern_tags to fortitude_system;
grant update on explainer_seen to fortitude_app, fortitude_system;

-- `fortitude_agent` is given nothing here, deliberately. Module 4's request
-- section 6 says "no cross-user anything" and asks for no agent read; four
-- tables of habit data are exactly the sort of thing a role should not reach
-- because it might one day be useful.
