-- Undo 0025.
--
-- `news_items` and `eval_suites` survive the downgrade, so their changes are
-- undone by hand. The restrictive policy is dropped by name; the permissive
-- `news_items_read` was never touched, which is why 0018's downgrade still
-- finds the policy set it expects.

set local role fortitude_system;
delete from eval_suites where suite in ('research_answers', 'research_tip_request');
reset role;

drop table if exists research_answers;
drop table if exists screen_log;
drop table if exists news_fetch_state;

drop table if exists macro_observations;
drop table if exists macro_series;
drop table if exists filings;
drop table if exists open_interest_samples;
drop table if exists event_reactions;
drop table if exists instrument_stats;
drop table if exists news_queries;

drop policy if exists news_items_clean_only on news_items;
alter table news_items
  drop column if exists screen_status,
  drop column if exists lang,
  drop column if exists domain;
