-- "Why did this happen" (C1, S28): one statement, one row, one jsonb document.
--
-- Everything the page says is made from this row by code, so the readout is a
-- single query over trade_cards, orders, order_transitions and audit_events
-- (plus the tables that hang off them) and nothing is stitched together in
-- Python. Runs as fortitude_app: forced RLS scopes every table to the signed-in
-- trader, so another trader's order id finds no `target` row and the answer is
-- no row at all, the same as an id that does not exist.
--
-- :oid  the order's uuid, or null.   :cid  its Fortitude id (FT-1124-0047), or null.
with target as (
  select o.*
    from orders o
   where o.id = cast(:oid as uuid) or o.client_order_id = :cid
   limit 1
),
-- The bracket: entry, stop and target read as one story. An order with no
-- bracket is its own group.
grp as (
  select o.*
    from orders o, target t
   where o.id = t.id
      or (t.bracket_id is not null and o.bracket_id = t.bracket_id)
),
root as (
  select g.*
    from grp g
   order by (g.role = 'entry') desc, g.created_at
   limit 1
),
card as (
  select c.*
    from trade_cards c
   where c.id = (select g.trade_card_id from grp g
                  where g.trade_card_id is not null
                  order by g.created_at limit 1)
),
receipt as (
  select r.*
    from intent_receipts r, card c
   where r.trade_card_id = c.id
   order by r.created_at
   limit 1
),
pos as (
  select p.*
    from positions p, root r
   where p.instrument_id = r.instrument_id
     and p.opened_at <= coalesce((select min(f.ts) from fills f where f.order_id = r.id),
                                 r.created_at) + interval '1 minute'
   order by p.opened_at desc
   limit 1
)
select
  (select t.id from target t)                                   as order_id,
  (select r.user_id from root r)                                as user_id,
  (select coalesce(jsonb_agg(jsonb_build_object(
            'id', g.id,
            'client_order_id', g.client_order_id,
            'role', g.role,
            'side', g.side,
            'order_type', g.order_type,
            'size_contracts', g.size_contracts,
            'filled_contracts', g.filled_contracts,
            'limit_price', cast(g.limit_price as text),
            'stop_price', cast(g.stop_price as text),
            'leverage', cast(g.leverage as text),
            'state', g.state,
            'state_reason', g.state_reason,
            'created_at', g.created_at,
            'instrument', i.display_name
          ) order by g.created_at, g.client_order_id), '[]'::jsonb)
     from grp g join instruments i on i.id = g.instrument_id)    as orders,
  (select coalesce(jsonb_agg(jsonb_build_object(
            'client_order_id', g.client_order_id,
            'from_state', x.from_state,
            'to_state', x.to_state,
            'cause', x.cause,
            'at', x.at
          ) order by x.at, x.id), '[]'::jsonb)
     from order_transitions x join grp g on g.id = x.order_id)   as transitions,
  (select coalesce(jsonb_agg(jsonb_build_object(
            'client_order_id', g.client_order_id,
            'price', cast(f.price as text),
            'size_contracts', f.size_contracts,
            'fee_paise', f.fee_paise,
            'liquidity', f.liquidity,
            'ts', f.ts
          ) order by f.ts, f.id), '[]'::jsonb)
     from fills f join grp g on g.id = f.order_id)               as fills,
  (select to_jsonb(c) - 'user_id' - 'body' from card c)          as card,
  (select c.body from card c)                                    as card_body,
  -- The strategy or rule behind it (ADR 0015): the card's owner, or for a close
  -- with no card the run its audit row names.
  (select jsonb_build_object(
            'name', coalesce(cat.name, s.name),
            'noun', case when sr.catalogue_id is null then 'rule' else 'strategy' end)
     from strategy_runs sr
     left join strategy_catalogue cat on cat.id = sr.catalogue_id
     left join strategy_versions sv on sv.id = sr.strategy_version_id
     left join strategies s on s.id = sv.strategy_id
    where sr.id = coalesce(
            (select c.owner_id from card c where c.owner_kind = 'strategy_run'),
            (select cast(a.inputs ->> 'run_id' as uuid) from audit_events a, target t
              where a.action = 'position.closed' and a.subject_kind = 'order'
                and a.subject_id = t.client_order_id
              order by a.id limit 1)))                            as run,
  (select jsonb_build_object(
            'user_words', r.user_words,
            'card_snapshot', r.card_snapshot,
            'approval_kind', r.approval_kind,
            'created_at', r.created_at)
     from receipt r)                                             as receipt,
  (select coalesce(jsonb_agg(jsonb_build_object(
            'phase', k.phase,
            'passed', k.passed,
            'results', k.results,
            'at', k.created_at
          ) order by k.created_at), '[]'::jsonb)
     from risk_checks k join card c on c.id = k.trade_card_id)   as risk_checks,
  (select coalesce(jsonb_agg(jsonb_build_object(
            'action', a.action,
            'actor_kind', a.actor_kind,
            'subject_kind', a.subject_kind,
            'subject_id', a.subject_id,
            'ts', a.ts,
            -- A stop move's own figures (both prices, both rupees at risk, the
            -- verdict), so the page can show the move. Nothing else's inputs.
            'inputs', case when a.action in ('stop.moved', 'stop.move_refused')
                           then a.inputs end
          ) order by a.ts, a.id), '[]'::jsonb)
     from audit_events a
    where (a.subject_kind = 'trade_card' and a.subject_id = (select cast(c.id as text) from card c))
       or (a.subject_kind = 'order'
           and a.subject_id in (select g.client_order_id from grp g)))
                                                                 as audit,
  (select coalesce(jsonb_agg(jsonb_build_object(
            'name', e.name, 'ts', e.ts, 'props', e.props
          ) order by e.ts), '[]'::jsonb)
     from events e, card c
    where e.name in ('nudge_shown', 'nudge_chosen')
      and e.props ->> 'card_id' = cast(c.id as text))            as nudges,
  (select jsonb_build_object(
            'realised_paise', p.realised_paise,
            'fees_paise', p.fees_paise,
            'gst_paise', p.gst_paise,
            'funding_paise', p.funding_paise,
            'unrealised_paise', p.unrealised_paise,
            'closed', p.closed_at is not null,
            'protected', p.protected)
     from pos p)                                            as position
 where exists (select 1 from target)
