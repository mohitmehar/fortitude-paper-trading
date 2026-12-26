-- Undo 0023.
--
-- The policies and column-level grants are dropped explicitly; dropping a table
-- takes its own with it. `alerts`, `ai_calls`, `orders`, `order_transitions`
-- and `push_subscriptions` survive the downgrade, so theirs have to be named -
-- and the `_admin_read` ones have to go, or 0018's downgrade would later find
-- policies it did not create on tables it rebuilds.

drop table if exists fidelity_alerts;
drop table if exists service_heartbeats;

revoke all (id, user_id, fail_count, last_ok_at) on push_subscriptions from fortitude_admin;
drop policy if exists push_subscriptions_admin_read on push_subscriptions;

revoke all (order_id, user_id, to_state, cause, at) on order_transitions from fortitude_admin;
drop policy if exists order_transitions_admin_read on order_transitions;

revoke all (id, user_id, client_order_id, role, state, trade_card_id, instrument_id,
            side, created_at) on orders from fortitude_admin;
drop policy if exists orders_admin_read on orders;

revoke insert on alerts from fortitude_admin;
revoke all (id, user_id, kind, severity, created_at, push_sent_at, read_at, held)
  on alerts from fortitude_admin;
drop policy if exists alerts_admin_read on alerts;
drop policy if exists alerts_admin_insert on alerts;
drop index if exists alerts_held_idx;
alter table alerts drop column if exists held;

revoke all (id, user_id, ts, task, model, tier, cost_paise, outcome)
  on ai_calls from fortitude_admin;
drop policy if exists ai_calls_admin_read on ai_calls;

drop table if exists bakeoff_fix_hours;
drop table if exists daily_summaries;

-- `realised_paise` is not dropped: 0009 added it, not this revision.
alter table positions
  drop column if exists exit_reason,
  drop column if exists funding_paise,
  drop column if exists gst_paise,
  drop column if exists fees_paise,
  drop column if exists exit_price,
  drop column if exists peak_contracts;
