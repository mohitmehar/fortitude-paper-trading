/**
 * @fortitude/core - domain logic shared by every Kisa surface.
 *
 * Kisa trades perpetual futures: crypto perps and perps on TradFi underlyings.
 * Nothing in here may import React, Next.js, Supabase or any browser API, which
 * is what lets a future React Native app reuse it unchanged.
 *
 * Nothing in here settles money either. Exact figures - PnL, fees, funding,
 * margin, liquidation - come from the Python engine. These helpers format them
 * and project indicative values between updates.
 */

export * from './types';
export * from './clock';
export * from './funding';
export * from './money';
export * from './pnl';
