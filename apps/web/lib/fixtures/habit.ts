/**
 * The habit profile block on S32 (T12) - **the one part of settings with no
 * endpoint behind it**.
 *
 * `POST /v1/habit-profile/clear` exists and answers with the counts it
 * cleared; nothing answers with the counts as they stand. Spec 04 asks for
 * them inside `GET /v1/settings`, and the real `GET /v1/me/settings` does not
 * carry them. So this stays a fixture rather than becoming an invented read of
 * a real table, and it is filed in `docs/schema-requests/module-4.md` section
 * 11.
 *
 * It is a fixture and not a stand-in response, which is why it lives here and
 * not under `lib/server/wire/`: there is no wire shape to stand in for yet.
 *
 * The wording is a rule, not copy. `trade_pattern_tags` has a `cleared_at`
 * column and **no DELETE grant** (migration 0024 granted exactly that one
 * UPDATE), so clearing stops the counting and erases nothing. This text must
 * not promise erasure.
 */

import type { HabitProfile } from '../wire/trust';

export function habitProfile(): HabitProfile {
  return {
    patterns: [
      { pattern: 'revenge_trade', label: 'Trading again straight after a loss', count: 6 },
      { pattern: 'sizing_up_after_a_loss', label: 'Risking more after a loss', count: 3 },
      { pattern: 'late_night', label: 'Trading after midnight', count: 9 },
      { pattern: 'chasing_a_move', label: 'Buying after a sharp move', count: 4 },
    ],
    clearNote:
      'Clearing it stops the counting and empties this list. Your trades stay as they are, and a note that explains a past nudge stays with that nudge.',
    clearedNote: 'Cleared. Nothing is being counted now; new trades start a fresh list.',
  };
}
