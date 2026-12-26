/**
 * Plain words for orders: no raw states, roles or causes on screen.
 *
 * The api names an order's role (`entry`, `stop`, `target`, `close`), its state
 * (`sent`, `protected`, `partly_filled`...) and the cause of each change
 * (`card`, `venue`, `tap`...). Those are the engine's words. These functions
 * say the same thing the way a trader would: one short statement per order,
 * and no word he would have to look up. A code this build does not know is
 * said as "in progress", never shown raw.
 */

/** "Silver (tracks the SLV silver fund)" -> "Silver": the name without its fund note. */
export function plainName(name: string): string {
  const short = name.replace(/\s*\([^)]*\)\s*/g, ' ').trim();
  return short === '' ? name : short;
}

export type OrderFacts = {
  role: string;
  state: string;
  filledContracts: number;
  sizeContracts: number;
};

/** One statement about one order: "Stop is in place", "Target order waiting". */
export function orderStatement(o: OrderFacts): string {
  const { role, state } = o;
  const partly = o.filledContracts > 0 && o.filledContracts < o.sizeContracts;
  switch (role) {
    case 'entry':
      if (state === 'filled' || state === 'protected') return 'Entry filled';
      if (state === 'partly_filled' || partly) {
        return `Entry partly filled: ${o.filledContracts} of ${o.sizeContracts}`;
      }
      if (state === 'cancelled') return 'Entry cancelled';
      if (state === 'rejected') return 'Entry was not accepted';
      if (state === 'proposed' || state === 'checked') return 'Entry waiting for your go-ahead';
      return 'Entry waiting to fill';
    case 'stop':
    case 'protective_stop':
      if (state === 'filled') return 'Stop was hit';
      if (state === 'cancelled') return 'Stop cancelled with the trade';
      if (state === 'rejected') return 'Stop was not accepted';
      return 'Stop is in place';
    case 'target':
      if (state === 'filled') return 'Target was hit';
      if (state === 'cancelled') return 'Target cancelled with the trade';
      if (state === 'rejected') return 'Target was not accepted';
      return 'Target order waiting';
    case 'close':
      if (state === 'filled' || state === 'protected') return 'Closed';
      if (state === 'cancelled') return 'Close cancelled';
      if (state === 'rejected') return 'Close was not accepted';
      return 'Closing';
    default:
      return 'In progress';
  }
}

/** The step an order reached, as a verb for a timeline. */
export function stepWords(state: string): string {
  switch (state) {
    case 'proposed':
      return 'Proposed';
    case 'checked':
      return 'Checked';
    case 'approved':
      return 'Approved';
    case 'sent':
      return 'Sent';
    case 'partly_filled':
      return 'Partly filled';
    case 'filled':
      return 'Filled';
    case 'protected':
      return 'Stop in place';
    case 'cancelled':
      return 'Cancelled';
    case 'rejected':
      return 'Not accepted';
    default:
      return 'Updated';
  }
}

/** Why a state changed, as a short phrase after the step ("because ..."). */
export function causeWords(cause: string): string | null {
  switch (cause) {
    case 'card':
      return 'from your card';
    case 'tap':
      return 'by your tap';
    case 'timer':
      return 'when time ran out';
    case 'venue':
      return 'by the market';
    case 'reconciler':
      return 'in a routine check';
    case 'rule':
      return 'by its own exit rule';
    case 'stop_button':
    case 'stop':
    case 'user_pressed_stop':
      return 'when you pressed STOP';
    case 'forced_close':
    case 'liquidation':
    case 'forced':
      return 'as a forced close';
    default:
      return null;
  }
}

/** The kind of order, in a word: a market order is "market", never "limit". */
export function kindWords(role: string, orderType: string): string {
  const type = orderType.replace(/_/g, ' ').toLowerCase();
  if (role === 'stop' || role === 'protective_stop') return 'stop order';
  if (type === 'market') return 'market order';
  if (type === 'limit') return 'limit order';
  if (type.includes('stop')) return 'stop order';
  return 'order';
}

/** Habit notes the api names with a code: said in words. Unknown ones are left out. */
export function nudgeWords(code: string): string | null {
  const known: Record<string, string> = {
    late_night: 'the late-night note',
    revenge_trade: 'the note about trading straight after a loss',
    sizing_up_after_a_loss: 'the note about a bigger trade after a loss',
    widening_the_stop: 'the note about moving a stop further away',
    averaging_down: 'the note about adding to a trade that is down',
    overtrading: 'the note about a lot of trades today',
    chasing_a_move: 'the note about chasing a move',
    trading_into_an_event: 'the note about an event coming up',
    quiet_hours: 'the quiet-hours note',
  };
  const exact = known[code];
  if (exact !== undefined) return exact;
  const words = code.replace(/_/g, ' ').trim();
  return /^[a-z ]{3,40}$/.test(words) ? `the “${words}” note` : null;
}
