drop table if exists paper_positions;
drop table if exists paper_fills;
drop table if exists paper_orders;

drop table if exists agent_actions;
drop table if exists agent_runs;

alter table agents drop constraint if exists agents_current_mandate_fk;
drop table if exists mandates;
drop table if exists agents;

drop table if exists strategy_runs;
