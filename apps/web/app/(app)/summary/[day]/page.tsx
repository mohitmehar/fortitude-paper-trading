import Link from 'next/link';
import { notFound } from 'next/navigation';

import { ApiState } from '@/components/api-state';
import { DaySummaryCard } from '@/components/trust/day-summary';
import { getSummary } from '@/lib/api/server';
import { ApiError } from '@/lib/api/transport';

export const metadata = { title: 'Daily summary · Fortitude' };

export const instant = false;

/**
 * C3: one trading day's summary, where the daily-summary alert and its push
 * land. It reads only; every figure is the stored one.
 */
export default async function SummaryPage({ params }: { params: Promise<{ day: string }> }) {
  const { day } = await params;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) notFound();
  let body: Awaited<ReturnType<typeof getSummary>>;
  try {
    body = await getSummary(day);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) notFound();
    return <ApiState error={error} />;
  }
  return (
    <>
      <p className="mb-3 text-sm">
        <Link href="/alerts" className="text-link hover:text-link-hover font-semibold">
          ← All alerts
        </Link>
      </p>
      <DaySummaryCard summary={body} headingLevel={1} />
    </>
  );
}
