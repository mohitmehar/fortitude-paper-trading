import { unstable_rethrow } from 'next/navigation';
import Link from 'next/link';

import { BakeoffReadoutTable } from '@/components/admin/bakeoff-readout';
import { BakeoffTable } from '@/components/admin/bakeoff-table';
import { ApiState } from '@/components/api-state';
import { isNotTeam, TeamOnly } from '@/components/admin/team-only';
import { DemoBadge } from '@/components/demo-notice';
import { getBakeoff } from '@/lib/api/server';
import { bakeoff, BAKEOFF_DEFAULT_FROM, BAKEOFF_DEFAULT_TO } from '@/lib/fixtures/admin';
import { fixturesOn } from '@/lib/server/origin';

export const metadata = { title: 'Bake-off · Fortitude' };

export const instant = false;

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * S34 (Z3), from `GET /v1/admin/bakeoff`. The range is in the query string,
 * defaulting to the bake-off's own two weeks, so changing it changes the
 * result without a form. The CSV is the api's own file, through
 * `/api/v1/admin/bakeoff.csv`. Under `FORTITUDE_FIXTURES=1` only, the demo
 * table stands in, badged as such.
 */
export default async function BakeoffPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = await searchParams;
  const from =
    typeof query.from === 'string' && DAY.test(query.from) ? query.from : BAKEOFF_DEFAULT_FROM;
  const to = typeof query.to === 'string' && DAY.test(query.to) ? query.to : BAKEOFF_DEFAULT_TO;

  const head = (
    <div className="mt-2 flex flex-wrap items-end justify-between gap-3">
      <div>
        <span className="bg-fg rounded-full px-2.5 py-0.5 text-xs font-bold text-white">Staff</span>
        <h1 className="mt-2 text-[28px] font-bold leading-[1.1] sm:text-[34px]">
          Five ways to trade, compared
        </h1>
        <p className="text-fg-2 mt-1.5 text-[15px]">
          Six signals each, and where each trader started. {from} to {to}.
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Link
          href="/admin"
          className="border-line-faint hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold"
        >
          Back to admin
        </Link>
        <a
          href={`/api/v1/admin/bakeoff.csv?from=${from}&to=${to}`}
          className="bg-accent hover:bg-accent-deep inline-flex min-h-11 items-center rounded-full px-5 text-sm font-semibold text-white"
        >
          Download CSV
        </a>
      </div>
    </div>
  );

  if (fixturesOn()) {
    return (
      <>
        {head}
        <DemoBadge className="my-4" />
        <BakeoffTable data={bakeoff(from, to)} />
      </>
    );
  }

  let data: Awaited<ReturnType<typeof getBakeoff>>;
  try {
    data = await getBakeoff(from, to);
  } catch (error) {
    unstable_rethrow(error);
    if (isNotTeam(error)) return <TeamOnly />;
    return (
      <>
        {head}
        <div className="mt-4">
          <ApiState error={error} />
        </div>
      </>
    );
  }

  return (
    <>
      {head}
      <section className="rounded-card border-line-strong bg-raised shadow-card mt-5 border p-5">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-xl font-bold">The readout</h2>
          <span className="text-fg-3 text-[13px]">
            Over {data.weeks} weeks · judged by the server
          </span>
        </div>
        <BakeoffReadoutTable data={data} />
      </section>
    </>
  );
}
