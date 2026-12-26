import { toIstParts } from '../../lib/time';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * "12 Nov", on the Asia/Kolkata calendar, from the api's ISO timestamp.
 *
 * A value that is not a timestamp is shown as it came rather than as "Invalid
 * Date": the words are the api's, and a wrong date is worse than a raw one.
 */
export function istDay(value: string): string {
  const at = new Date(value);
  if (Number.isNaN(at.getTime()) || !/^\d{4}-\d{2}-\d{2}/.test(value)) return value;
  const [, month, day] = toIstParts(at).date.split('-');
  return `${Number(day)} ${MONTHS[Number(month) - 1] ?? ''}`.trim();
}
