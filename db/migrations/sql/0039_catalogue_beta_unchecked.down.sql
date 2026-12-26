-- 0039 down: the 0026 constraint as it was. A row listed on its backtest alone
-- would violate it, so such rows go to `watch` first (visible, no new switch-ons),
-- the same safe direction the desk takes for a listed strategy that stops passing.
update strategy_catalogue
   set status = 'watch'
 where status = 'listed' and beta_unchecked and gate_status <> 'passed';

alter table strategy_catalogue
  drop constraint strategy_catalogue_listed_needs_a_passed_gate;
alter table strategy_catalogue
  add constraint strategy_catalogue_listed_needs_a_passed_gate check (
    status <> 'listed' or gate_status = 'passed'
  );

alter table strategy_catalogue drop column beta_unchecked;
