-- T12: "Fewer tips like this", one row per trader per pattern.
--
-- The nudges themselves need no new table: what he was shown and what he chose
-- is `nudge_events` (0024, append-only), the trades a habit was seen on are
-- `trade_pattern_tags` (0024, soft-cleared by the habit-profile reset), and the
-- "Wait 30 minutes" hold is the `wait_30` row in `nudge_events` - the order
-- route refuses that card while the row is younger than the hold. This table
-- is the one thing that is a setting rather than a record: he asked for fewer
-- of one kind of nudge.
--
-- **What "fewer" means** is code's business (`fortitude_api.nudges`): a
-- pattern he turned down shows only when his own trades give it a cost line.
-- The row only says he asked.
--
-- **Keyed on (user_id, pattern)** so the write is an upsert, which is why
-- UPDATE is granted. No DELETE: turning it back on sets `fewer = false`, so
-- the row still says when he last changed his mind.

create table nudge_preferences (
  user_id     uuid not null references users (id) on delete cascade,
  pattern     text not null check (
                pattern in ('revenge_trade', 'sizing_up_after_a_loss',
                            'widening_the_stop', 'averaging_down', 'overtrading',
                            'chasing_a_move', 'trading_into_an_event', 'late_night')
              ),
  fewer       boolean not null default true,
  updated_at  timestamptz not null default now(),

  primary key (user_id, pattern)
);

comment on table nudge_preferences is
  'T12. "Fewer tips like this", per pattern. His alone: every read is scoped '
  'to one user_id and no policy here can see another''s rows.';

-- Rule 7: forced RLS and a policy, 0024's user-scoped pattern.
alter table nudge_preferences enable row level security;
alter table nudge_preferences force row level security;

create policy nudge_preferences_owner on nudge_preferences for all
  to fortitude_app
  using (user_id = app.current_user_id())
  with check (user_id = app.current_user_id());

create policy nudge_preferences_system on nudge_preferences for all
  to fortitude_system
  using (true) with check (true);

grant select, insert, update on nudge_preferences to fortitude_app;
grant select, insert, update on nudge_preferences to fortitude_system;

-- The hold lookup: "is there a wait_30 for this card in the last half hour".
-- 0024's index is (user_id, created_at), which answers it by scanning his
-- whole history; this one answers it by the card.
create index nudge_events_card_hold_idx
  on nudge_events (card_id, created_at desc) where action = 'wait_30';
