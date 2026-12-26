/**
 * The trades CSV's columns and its row cap, for the sentence on S32.
 *
 * `GET /v1/export` answers with the tax note and the open-positions note and
 * **nothing else**: the column list and the 5,000-row cap live in
 * `fortitude_api.trades` as `TRADES_HEADER` and `MAX_ROWS` and are not on the
 * wire. So they are mirrored here, which means they can drift - a column added
 * to the CSV would not change this list, and the screen would undercount the
 * "and 13 more".
 *
 * Filed in `docs/schema-requests/module-4.md` section 11: the export route
 * should send its own columns and cap. Until it does, this is the honest shape
 * of the problem - a copy with a note on it, not a fetch that quietly invents
 * them.
 */

/** `fortitude_api.trades.TRADES_HEADER`, in its order. */
export const TRADES_COLUMNS = [
  'trade_id',
  'order_id',
  'instrument',
  'direction',
  'opened_at',
  'closed_at',
  'entry_price_usd',
  'exit_price_usd',
  'contracts',
  'leverage',
  'fees_inr',
  'gst_inr',
  'funding_inr',
  'gross_result_inr',
  'net_result_inr',
  'exit_reason',
  'mode',
  'strategy_name',
  'account_type',
] as const;

/** `fortitude_api.trades.MAX_ROWS` (Assumption, spec 06). */
export const TRADES_MAX_ROWS = 5000;
