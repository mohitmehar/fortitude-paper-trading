import Link from 'next/link';

/**
 * A strategy the desk has not published, or a slug that was never real, inside
 * the app's own frame rather than Next's bare 404. The api answers 404 for a
 * strategy with no stored figures, because an invented number on a strategy
 * card is worse than no card.
 */
export default function StrategyNotFound() {
  return (
    <>
      <nav aria-label="Breadcrumb" className="text-fg-3 mt-1 text-[13px]">
        <Link href="/automate" className="text-fg-2 hover:text-fg">
          Automate
        </Link>{' '}
        ›{' '}
        <Link href="/strategies" className="text-fg-2 hover:text-fg">
          Strategies
        </Link>
      </nav>
      <h1 className="mt-3 text-[28px] font-bold sm:text-[34px]">There is no strategy here</h1>
      <p className="text-fg-2 mt-2 max-w-prose text-[15px]">
        It may not have passed its checks yet, or it was taken off the list. Only strategies with a
        full record of their tests are shown.
      </p>
      <Link
        href="/strategies"
        className="rounded-control bg-accent hover:bg-accent-deep mt-5 inline-flex min-h-11 items-center px-5 text-sm font-semibold text-white"
      >
        See the strategies
      </Link>
    </>
  );
}
