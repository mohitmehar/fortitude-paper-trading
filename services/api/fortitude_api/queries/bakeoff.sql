-- The bake-off readout (Z2, Z3), S34. One SELECT with common table expressions;
-- the application joins nothing. Rows are the five modes, columns the five
-- starting points plus 'all'; each cell carries the raw counts for the six
-- signals and the page applies the bars.
--
-- Runs as fortitude_admin: events, ai_calls (cost columns only),
-- orders (three columns) and bakeoff_fix_hours.
--
-- :start, :end  the range, as timestamptz. Week 1 is the first 7 days of it,
--               week 2 the next 7 (spec 06).
with params as (
  select cast(:start as timestamptz) as s, cast(:end as timestamptz) as e
),
modes(mode) as (
  values ('manual'), ('chart'), ('rules'), ('agent'), ('strategy')
),
cells(cell) as (
  values ('charts'), ('news'), ('research'), ('link'), ('strategy'), ('all')
),
grid as (
  select m.mode, c.cell from modes m cross join cells c
),
ev as (
  select e.user_id, e.name, e.mode, e.props,
         coalesce(e.starting_point, 'unknown') as sp,
         e.starting_point is null              as untagged,
         e.ts >= p.s + interval '7 days'       as wk2,
         -- an expiry counts only if the card it expired was a confirm-each card
         case when e.name = 'card_expired' then exists (
           select 1 from events s
            where s.name = 'card_shown'
              and s.user_id = e.user_id
              and s.props ->> 'card_id' = e.props ->> 'card_id'
              and s.props ->> 'approval' = 'confirm_each')
         else false end                        as expired_confirm_each
    from events e, params p
   where e.ts >= p.s and e.ts < p.e
     and e.mode in ('manual', 'chart', 'rules', 'agent', 'strategy')
     and e.name in ('flow_started', 'flow_completed', 'clarity_answered',
                    'card_shown', 'card_expired', 'safety_incident')
),
fan as (
  select ev.*, ev.sp as cell from ev
  union all
  select ev.*, 'all' as cell from ev
),
repeaters as (
  select mode, cell, count(*) as n
    from (select mode, cell, user_id
            from fan
           where name = 'flow_started'
           group by mode, cell, user_id
          having bool_or(not wk2) and bool_or(wk2)) r
   group by mode, cell
),
agg as (
  select mode, cell,
         count(distinct user_id) filter (where name = 'flow_started')       as traders,
         count(*) filter (where name = 'flow_started')                      as started,
         count(*) filter (where name = 'flow_completed')                    as completed,
         count(*) filter (where name = 'clarity_answered')                  as clarity_n,
         avg(cast(props ->> 'score' as numeric))
           filter (where name = 'clarity_answered')                         as clarity_avg,
         count(*) filter (where name = 'card_shown'
                            and props ->> 'approval' = 'confirm_each')      as cards_shown,
         count(*) filter (where expired_confirm_each)                       as cards_expired,
         count(*) filter (where name = 'safety_incident')                   as safety_incidents,
         count(*) filter (where untagged)                                   as untagged_events
    from fan
   group by mode, cell
),
-- Active trader (PRD true-north): placed a trade, took a strategy action, or
-- sent 3+ trading prompts in the range. Event names are an Assumption.
active as (
  select count(*) as n
    from (
      select o.user_id from orders o, params p
       where o.role = 'entry' and o.created_at >= p.s and o.created_at < p.e
      union
      select e.user_id from events e, params p
       where e.name in ('strategy_on', 'strategy_action')
         and e.ts >= p.s and e.ts < p.e
      union
      select e.user_id from events e, params p
       where e.name = 'prompt_sent' and e.ts >= p.s and e.ts < p.e
       group by e.user_id having count(*) >= 3
    ) u
),
cost as (
  select case
           when c.task like 'readback%' then 'rules'
           when c.task like 'agent%'    then 'agent'
           when c.task like 'chart%'    then 'chart'
           when c.task like 'strategy%' then 'strategy'
           else 'manual'
         end as mode,
         sum(c.cost_paise) as paise
    from ai_calls c, params p
   where c.ts >= p.s and c.ts < p.e and c.user_id is not null
   group by 1
)
select g.mode,
       g.cell                                   as starting_point,
       coalesce(a.traders, 0)                   as traders,
       coalesce(a.started, 0)                   as started,
       coalesce(a.completed, 0)                 as completed,
       coalesce(r.n, 0)                         as repeat_traders,
       coalesce(a.clarity_n, 0)                 as clarity_n,
       cast(a.clarity_avg as text)              as clarity_avg,
       coalesce(a.cards_shown, 0)               as cards_shown,
       coalesce(a.cards_expired, 0)             as cards_expired,
       coalesce(a.safety_incidents, 0)          as safety_incidents,
       case when g.cell = 'all' then coalesce(a.untagged_events, 0) else 0 end
                                                as untagged_events,
       case when g.cell = 'all' then coalesce(k.paise, 0) else 0 end
                                                as ai_cost_paise,
       (select n from active)                   as active_traders,
       cast(h.hours as text)                    as fix_hours
  from grid g
  left join agg a       on a.mode = g.mode and a.cell = g.cell
  left join repeaters r on r.mode = g.mode and r.cell = g.cell
  left join cost k      on k.mode = g.mode
  left join bakeoff_fix_hours h on h.mode = g.mode
 order by g.mode, g.cell
