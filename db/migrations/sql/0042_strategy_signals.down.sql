update positions set exit_reason = 'manual' where exit_reason = 'strategy';
alter table positions drop constraint positions_exit_reason_check;
alter table positions add constraint positions_exit_reason_check
  check (exit_reason in ('stop', 'target', 'manual', 'stop_button', 'forced', 'reset'));
-- Released claims are not put back: they protected nothing.
drop function if exists app.release_idle_instruments(uuid, text);
revoke select, delete on instrument_owners from fortitude_definer;
drop table if exists strategy_signals;
drop table if exists strategy_run_state;
