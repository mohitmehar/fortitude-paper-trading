import { unstable_rethrow } from 'next/navigation';
import Link from 'next/link';

import { ApiState } from '@/components/api-state';
import { CloseResult } from '@/components/close-result';
import { tradeDirection } from '@/components/trust/why-trace';
import { istWhen } from '@/lib/ist-format';
import { orderStatement, plainName } from '@/lib/order-words';
import { ScreenHead } from '@/components/trust/screen-head';
import { getClosedTrades, getOrders } from '@/lib/api/server';
import { resultByCloseOrder } from '@/lib/api/decode/closed';

export const metadata = { title: 'Why did this happen · Fortitude' };

export const instant = false;

/**
 * S28's way in: "Why did this happen" from the You menu lands here, on his
 * recent orders, and each one opens its story. It reads only (rule 15).
 */
export default async function OrdersPage() {
  let orders: Awaited<ReturnType<typeof getOrders>>;
  // The rupee column: each closing order's trade result, from the server's
  // record. If that read fails the list still shows, without the figures.
  const results = getClosedTrades(200).then(resultByCloseOrder, () => new Map<string, number>());
  try {
    orders = await getOrders(30);
  } catch (error) {
    unstable_rethrow(error);
    return (
      <>
        <ScreenHead label="Why did this happen" title="Every order, step by step" />
        <ApiState error={error} />
      </>
    );
  }
  const byOrder = await results;
  return (
    <>
      <ScreenHead
        label="Why did this happen"
        title="Your orders"
        lead="Every order, newest first. Open one to see what started it, what was checked, and how it filled."
      />
      {orders.length === 0 ? (
        <p className="rounded-kisa border-line bg-raised text-fg-2 border px-4 py-5 text-sm">
          No orders yet. Once you place a trade, its story is here.{' '}
          <Link href="/trade" className="text-link hover:text-link-hover font-semibold">
            New trade
          </Link>
        </p>
      ) : (
        <ul
          aria-label="Orders"
          className="divide-line rounded-card border-line-strong bg-raised divide-y border"
        >
          {orders.map((o) => (
            <li
              key={o.orderId}
              className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-0.5 px-4 py-3 sm:grid-cols-[130px_1fr_auto]"
            >
              <span className="text-fg-3 col-span-2 text-xs sm:col-span-1 sm:text-[13px]">
                {istWhen(o.createdAt)}
              </span>
              <span className="min-w-0 text-sm">
                <b className="font-semibold">
                  {plainName(o.displayName)}, {tradeDirection(o)}
                </b>
                <span className="text-fg-2 block text-[13px]">
                  {orderStatement(o)}
                  {byOrder.has(o.orderId) ? (
                    <>
                      {' '}
                      · <CloseResult paise={byOrder.get(o.orderId)} />
                    </>
                  ) : null}
                </span>
              </span>
              <Link
                href={`/orders/${encodeURIComponent(o.orderId)}/why`}
                prefetch={false}
                className="text-link hover:text-link-hover inline-flex min-h-11 items-center whitespace-nowrap text-[13px] font-semibold"
              >
                Why →
              </Link>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
