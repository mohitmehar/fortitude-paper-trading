-- Put the paper mirror back as 0011 and 0013 left it, and take `run_id` and
-- `fills.env` off the three surviving tables.
--
-- CI runs up, down, up, so the restored tables have to be close enough that the
-- second `up` can archive them again: the names, the policies and the grants all
-- matter, the row contents do not (there are none in a test database).

-- ---------------------------------------------------------------------------
-- Back to public, under their original names
-- ---------------------------------------------------------------------------

do $$
declare
  spec record;
  item record;
begin
  for spec in
    select * from (values
      ('paper_orders'), ('paper_positions'), ('paper_fills')
    ) as t(name)
  loop
    execute format('alter table archive.%I set schema public',
                   'fortitude_' || spec.name);
    execute format('alter table public.%I rename to %I',
                   'fortitude_' || spec.name, spec.name);

    for item in
      execute format(
        'select conname as n from pg_constraint where conrelid = %L::regclass',
        'public.' || spec.name)
    loop
      if item.n like 'fortitude\_%' then
        execute format('alter table public.%I rename constraint %I to %I',
                       spec.name, item.n, substr(item.n, length('fortitude_') + 1));
      end if;
    end loop;

    for item in
      execute format(
        'select indexname as n from pg_indexes
          where schemaname = ''public'' and tablename = %L', spec.name)
    loop
      if item.n like 'fortitude\_%' then
        execute format('alter index public.%I rename to %I',
                       item.n, substr(item.n, length('fortitude_') + 1));
      end if;
    end loop;
  end loop;
end
$$;

comment on table paper_orders is
  'R14. Paper runs never touch the live tables and the signer never reads '
  'these. Shape copied from `orders` with LIKE, so the two cannot drift.';

-- ---------------------------------------------------------------------------
-- 0013's policies and grants for the three of them
-- ---------------------------------------------------------------------------

do $$
declare
  t text;
begin
  foreach t in array array['paper_orders', 'paper_fills', 'paper_positions'] loop
    execute format(
      $p$create policy %I on %I for all
           to fortitude_app, fortitude_agent, fortitude_signer
           using (user_id = app.current_user_id())
           with check (user_id = app.current_user_id())$p$,
      t || '_owner', t);

    execute format(
      $p$create policy %I on %I for all to fortitude_system
           using (true) with check (true)$p$,
      t || '_system', t);

    execute format('grant select, insert, update on %I to fortitude_app', t);
    execute format('grant select, insert, update on %I to fortitude_system', t);
  end loop;
end
$$;

-- ---------------------------------------------------------------------------
-- Undo the additions to orders, fills and positions
-- ---------------------------------------------------------------------------

drop index if exists positions_run_idx;
drop index if exists fills_run_idx;
drop index if exists orders_run_idx;

alter table orders alter column env drop default;
alter table positions alter column env drop default;
alter table trade_cards alter column env drop default;
alter table instrument_owners alter column env drop default;

alter table fills drop column if exists env;

alter table fills drop column if exists run_id;
alter table positions drop column if exists run_id;
alter table orders drop column if exists run_id;
