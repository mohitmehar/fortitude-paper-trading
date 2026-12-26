/**
 * The risk a screen suggests or prefills is never above his own per-trade
 * limit. `/v1/paper-account`'s `default_risk_paise` ignores a limit he has
 * tightened (it stays at the account default), so every place that shows or
 * prefills it clamps it with the limit `/v1/limits` returns. The risk engine
 * still refuses an order over the limit; this only stops the web from offering
 * one. The default stays Rs 500 for an account with no tighter limit.
 */

/** What the ticket suggests when nothing else says, in rupees. */
export const STANDARD_RISK_RUPEES = 500;

interface LimitRow {
  id?: string;
  paise?: string | number | bigint | null;
}

/** His per-trade limit, integer paise, from `/v1/limits`' account limits; null if it did not say. */
export function perTradeLimitPaise(rows: readonly LimitRow[] | null | undefined): bigint | null {
  const row = rows?.find((r) => r.id === 'per_trade');
  if (row?.paise === undefined || row.paise === null) return null;
  try {
    const value = BigInt(row.paise);
    return value > 0n ? value : null;
  } catch {
    return null;
  }
}

/** min(default, limit) as integer-paise text. No limit known: the default, unchanged. */
export function clampRiskPaise(
  defaultPaise: string | number | bigint,
  limit: bigint | null,
): string {
  const base = BigInt(defaultPaise);
  return String(limit !== null && limit < base ? limit : base);
}

/** The same, read straight from a `/v1/limits` body (snake_case), for server code that has only the raw body. */
export function perTradeLimitFromBody(body: unknown): bigint | null {
  const list = (body as { account_limits?: unknown } | null)?.account_limits;
  if (!Array.isArray(list)) return null;
  return perTradeLimitPaise(list as LimitRow[]);
}

/** The ticket's starting risk, in whole rupees as text: min(Rs 500, his limit). */
export function startingRiskRupees(limit: bigint | null): string {
  const standard = BigInt(STANDARD_RISK_RUPEES) * 100n;
  return String(BigInt(clampRiskPaise(standard, limit)) / 100n);
}

/** The "what if I risk" chips that are not above his limit. */
export function riskChips(limit: bigint | null, chips: readonly string[]): string[] {
  return chips.filter((c) => limit === null || BigInt(c) * 100n <= limit);
}
