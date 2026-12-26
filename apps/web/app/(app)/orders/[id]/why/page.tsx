import { notFound } from 'next/navigation';

import { ApiState } from '@/components/api-state';
import { HeadTag, ScreenHead } from '@/components/trust/screen-head';
import { RecentOrders, WhyTrace } from '@/components/trust/why-trace';
import { getOrders, getWhy } from '@/lib/api/server';
import { ApiError } from '@/lib/api/transport';
import { readInstruments } from '@/lib/server/position-prices';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Why did this happen · Fortitude' };

export const instant = false;

const TOUR = [
  {
    el: 'nav[aria-label="Recent orders"]',
    text: 'Your recent orders. Tap one to read its story; nothing here changes anything.',
  },
  {
    el: '[aria-label="This order"]',
    text: 'Where this order stands, in rupees.',
  },
  {
    el: '[data-part="story"]',
    text: 'Then the whole chain, in the order it happened: what started it, the checks, and each order and fill.',
  },
  {
    el: '[data-part="sealed"]',
    text: 'Each line was written at the moment it happened, and the record can’t be edited, not even by us.',
  },
] as const;

/**
 * S28 (C1), from `GET /v1/orders/{order_ref}/why`, with his recent orders from
 * `GET /v1/orders` above it as a picker (docs/design/kisa/why.html).
 *
 * An order id that is not his is a plain not-found, and that is the api's
 * doing rather than ours: `open_why` reads through the trader's own
 * transaction, so another trader's order and a made-up id are the same 404.
 * The difference between "no such order" and "not yours" is itself
 * information.
 *
 * The picker is a second read and a lesser one: if it fails, the story still
 * renders without it.
 */
export default async function WhyPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [traceRead, ordersRead, instrumentsRead] = await Promise.allSettled([
    getWhy(id),
    getOrders(30),
    readInstruments(),
  ]);
  const orders = ordersRead.status === 'fulfilled' ? ordersRead.value : [];
  const head = (
    <ScreenHead
      face
      label="Why did this happen"
      title="Every order, step by step"
      tags={<HeadTag>Paper · Not real money</HeadTag>}
      tourKey="why"
      tour={TOUR}
    />
  );

  if (traceRead.status === 'rejected') {
    const error: unknown = traceRead.reason;
    unstable_rethrow(error);
    if (error instanceof ApiError && error.status === 404) notFound();
    return (
      <>
        {head}
        <RecentOrders orders={orders} />
        <ApiState error={error} />
      </>
    );
  }

  const trace = traceRead.value;
  const thisOrder = orders.find((o) => o.orderId === trace.orderId || o.orderId === id);
  const instrument =
    thisOrder === undefined || instrumentsRead.status !== 'fulfilled'
      ? undefined
      : instrumentsRead.value.find((i) => i.symbol === thisOrder.symbol);
  const rate =
    instrument?.mark != null && instrument.markPaise !== null
      ? { mark: instrument.mark, markPaise: instrument.markPaise }
      : null;
  return (
    <>
      {head}
      <RecentOrders
        orders={orders}
        current={orders.some((o) => o.orderId === id) ? id : trace.orderId}
      />
      <WhyTrace trace={trace} orderRef={id} order={thisOrder} orders={orders} rate={rate} />
    </>
  );
}
