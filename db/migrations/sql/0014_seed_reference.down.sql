set local role fortitude_system;

-- Only the rows this revision inserted. A holiday or a suite someone added by
-- hand stays, because a downgrade should undo what it did and nothing else.

delete from eval_suites
 where suite in ('readback', 'mandate_violation', 'injection', 'tip_request',
                 'blind_historical', 'link_image');

delete from market_holidays
 where market = 'NYSE'
   and date >= '2026-01-01'
   and date <= '2027-12-31';

reset role;
