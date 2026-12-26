import { NewsPage } from '@/components/news/news-page';

export const metadata = { title: 'News · Fortitude' };
export const instant = false;

/**
 * S16 (T5, T6, T9) on the Kisa design (`docs/design/kisa/news.html`). With no
 * market in the path it opens on gold; the switcher moves to `/news/<market>`.
 * Nothing on this screen says which way to trade.
 */
export default function Page() {
  return <NewsPage segment={null} />;
}
