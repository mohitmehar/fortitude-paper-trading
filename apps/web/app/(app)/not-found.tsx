import Link from 'next/link';

import { KisaFace } from '@/components/kisa/face';

export const metadata = { title: 'Not found · Fortitude' };

/**
 * An address that is not a screen, or a screen that does not exist for what he
 * asked (an instrument we do not list), inside the signed-in frame so STOP and
 * the tabs are still there. Kisa says so in plain words and offers the two
 * places most people wanted.
 */
export default function NotFound() {
  return (
    <section
      aria-labelledby="not-found-title"
      className="mx-auto flex max-w-xl flex-col items-center gap-4 py-12 text-center"
    >
      <KisaFace size={72} mood="oh" />
      <h1 id="not-found-title" className="font-display text-[28px] font-bold leading-tight">
        I can&rsquo;t find that page
      </h1>
      <p className="text-fg-2 max-w-md text-base">
        The address may have a typo, or that screen has moved. Nothing is wrong with your account or
        your trades.
      </p>
      <div className="mt-2 flex flex-wrap justify-center gap-3">
        <Link
          href="/home"
          className="bg-fg inline-flex min-h-11 items-center rounded-full px-5 text-sm font-semibold text-white"
        >
          Go to Home
        </Link>
        <Link
          href="/trade/ticket"
          className="border-line-strong bg-raised text-fg inline-flex min-h-11 items-center rounded-full border px-5 text-sm font-semibold"
        >
          Make a trade
        </Link>
      </div>
    </section>
  );
}
