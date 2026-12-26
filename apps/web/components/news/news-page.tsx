import { unstable_rethrow } from 'next/navigation';
import { notFound } from 'next/navigation';

import { ApiState, apiStateMessage } from '@/components/api-state';
import { ScreenTitle } from '@/components/screen-title';
import { getNews, getResearch, getWeekCalendar } from '@/lib/api/server';
import { apiSymbolOf } from '@/lib/news-view';

import { NewsScreen } from './news-screen';

/**
 * The server half of the news screen: three reads in parallel, then the
 * client screen. Headlines are the screen's spine, so a failed `/v1/news`
 * shows the honest error state; research and the calendar fail on their own
 * card and leave the rest standing.
 */
export async function NewsPage({ segment }: { segment: string | null }) {
  let news: Awaited<ReturnType<typeof getNews>>;
  try {
    news = await getNews();
  } catch (error) {
    unstable_rethrow(error);
    return (
      <>
        <ScreenTitle title="News" />
        <ApiState error={error} />
      </>
    );
  }
  const covered = Object.keys(news.names);
  const symbol =
    segment === null
      ? covered.includes('XAUTUSD')
        ? 'XAUTUSD'
        : covered[0]
      : apiSymbolOf(segment);
  if (symbol === null || symbol === undefined) notFound();

  const [research, calendar] = await Promise.allSettled([
    getResearch(symbol),
    getWeekCalendar(new Date()),
  ]);

  return (
    <NewsScreen
      symbol={symbol}
      news={news}
      research={research.status === 'fulfilled' ? research.value : null}
      researchError={
        research.status === 'rejected' ? apiStateMessage(research.reason).detail : null
      }
      calendar={calendar.status === 'fulfilled' ? calendar.value : null}
    />
  );
}
