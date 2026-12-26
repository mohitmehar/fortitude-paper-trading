import { NewsPage } from '@/components/news/news-page';

export const metadata = { title: 'News and research · Fortitude' };
export const instant = false;

/**
 * One market's news and research (T9). The segment is a web id (`gold`) or
 * the api's symbol (`XAUTUSD`, which Kisa's links use); anything else is 404.
 */
export default async function Page({ params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  return <NewsPage segment={symbol} />;
}
