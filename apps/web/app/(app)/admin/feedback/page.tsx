import Link from 'next/link';
import { unstable_rethrow } from 'next/navigation';

import { ApiState } from '@/components/api-state';
import { ScreenTitle } from '@/components/screen-title';
import { decodeFeedbackPage, type FeedbackPage } from '@/lib/api/decode/feedback';
import { apiGet } from '@/lib/api/transport';
import { istDayLabel, istClock } from '@/lib/news-view';

export const metadata = { title: 'Feedback · Admin · Fortitude' };
export const instant = false;

const PAGE = 50;

/**
 * Staff: traders' notes from `POST /v1/feedback`, newest first, from
 * `GET /v1/admin/feedback` (admins only, refused on the server, and every
 * read writes an `access_log` row the trader can see). A name and an email show
 * only on a note whose sender said we may contact him.
 */
export default async function AdminFeedbackPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = await searchParams;
  const offset =
    typeof query.offset === 'string' && /^\d{1,6}$/.test(query.offset) ? Number(query.offset) : 0;
  let page: FeedbackPage;
  try {
    page = decodeFeedbackPage(
      await apiGet('/v1/admin/feedback', { query: { limit: PAGE, offset } }),
    );
  } catch (error) {
    unstable_rethrow(error);
    return (
      <>
        <ScreenTitle title="Feedback" />
        <ApiState error={error} />
      </>
    );
  }
  const now = new Date();
  return (
    <div className="mt-2 flex max-w-3xl flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <span className="bg-fg rounded-full px-2.5 py-0.5 text-xs font-bold text-white">
            Staff
          </span>
          <h1 className="mt-2 text-[28px] font-bold leading-[1.1] sm:text-[34px]">
            Traders&rsquo; feedback
          </h1>
          <p className="text-fg-2 mt-1.5 text-[15px]">
            <span className="num">{page.total.toLocaleString('en-IN')}</span>{' '}
            {page.total === 1 ? 'note' : 'notes'}, newest first. Each read is logged where the
            trader can see it.
          </p>
        </div>
        <Link
          href="/admin"
          className="border-line-faint hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold"
        >
          Back to admin
        </Link>
      </div>
      {page.items.length === 0 ? (
        <p className="text-fg-2 text-sm">No notes yet.</p>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-3 p-0">
          {page.items.map((n) => (
            <li
              key={n.id}
              className="rounded-card border-line-strong bg-raised shadow-card border p-4"
            >
              <div className="text-fg-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                <span>
                  {istDayLabel(n.createdAt, now)}, {istClock(n.createdAt)} IST
                </span>
                {n.path ? <span className="num">{n.path}</span> : null}
                {n.screen ? <span>from {n.screen}</span> : null}
                {n.contactOk ? (
                  <span className="text-fg-2">
                    Happy to be contacted{n.name ? `: ${n.name}` : ''}
                    {n.email ? (
                      <>
                        {' '}
                        <a href={`mailto:${n.email}`} className="text-link hover:text-link-hover">
                          {n.email}
                        </a>
                      </>
                    ) : null}
                  </span>
                ) : (
                  <span>Trader {n.userId.slice(0, 8)}</span>
                )}
              </div>
              <p className="mt-2 whitespace-pre-wrap break-words text-sm">{n.message}</p>
            </li>
          ))}
        </ol>
      )}
      <div className="flex gap-2">
        {offset > 0 ? (
          <Link
            href={`/admin/feedback?offset=${Math.max(0, offset - PAGE)}`}
            className="border-line-faint hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold"
          >
            Newer
          </Link>
        ) : null}
        {page.nextOffset === null ? null : (
          <Link
            href={`/admin/feedback?offset=${page.nextOffset}`}
            className="border-line-faint hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold"
          >
            Older
          </Link>
        )}
      </div>
    </div>
  );
}
