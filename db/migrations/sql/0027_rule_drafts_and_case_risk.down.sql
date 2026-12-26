-- Undo 0027.
--
-- `readback` goes back to inactive, which is how 0014 seeded it. The bar is
-- left alone: 0014 owns that number.

set local role fortitude_system;
update eval_suites set active = false where suite = 'readback';
reset role;

drop table if exists rule_drafts;

comment on column strategy_versions.spec_hash is null;

alter table strategy_versions
  drop constraint if exists strategy_versions_risk_per_case_is_an_object;
alter table strategy_versions drop column if exists risk_per_case;
