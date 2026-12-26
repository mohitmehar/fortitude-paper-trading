-- 0039: a strategy may be listed without the robustness gate only while the
-- owner's beta switch is on (DESK_BETA_SKIP_GATE, ADR 0011), and then only with
-- a flag that every reader can see.
--
-- `beta_unchecked` is true for a row the desk listed on its backtest alone. The
-- gate still runs and `gate_status` still records its real verdict; the flag is
-- what lets a `listed` row carry a verdict other than `passed`, and the card says
-- "Backtested only, not yet quality-checked" whenever it is true.

alter table strategy_catalogue
  add column beta_unchecked boolean not null default false;

comment on column strategy_catalogue.beta_unchecked is
  'True when the desk listed this version on its backtest alone, without the '
  'robustness gate or the 14-day paper stage (DESK_BETA_SKIP_GATE, ADR 0011). '
  'The card says so. Off by default; never set by a trader.';

-- 0026's "listed needs a passed gate" keeps its meaning for every row without the
-- flag. With it, the row is listed on its backtest and says so.
alter table strategy_catalogue
  drop constraint strategy_catalogue_listed_needs_a_passed_gate;
alter table strategy_catalogue
  add constraint strategy_catalogue_listed_needs_a_passed_gate check (
    status <> 'listed' or gate_status = 'passed' or beta_unchecked
  );
