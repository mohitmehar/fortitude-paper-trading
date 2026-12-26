-- Undo 0031. Both tables are records of what STOP did, so dropping them
-- discards that history. Whether trading is halted is not lost: that lives in
-- `kill_switches`, which this revision never touched. What the older schema
-- cannot do is make a second tap return the first receipt across a restart, or
-- remember what an agent was before it was paused.

drop table if exists close_all_tokens;
drop table if exists stop_receipts;
