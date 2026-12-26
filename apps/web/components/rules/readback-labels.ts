import type { ReadbackLine } from '../../lib/wire/rules';

/**
 * The left-hand word on a read-back line. A plain module, not the client card,
 * so S21's server-rendered read-back uses the same words as S20's.
 */
const KIND_LABELS = {
  when: 'When',
  then: 'Then',
  stop: 'Stop',
  target: 'Target',
  time_exit: 'Also exit',
  signal_exit: 'Also exit',
} as const;

export function labelFor(line: ReadbackLine): string {
  if (line.valueRef.startsWith('size')) return 'Risk';
  return KIND_LABELS[line.kind];
}
