import Link from 'next/link';

import { Badge, CARD } from './bits';

/** What `/agent` shows in place of its views while `AGENT_OPEN` is false. */
export function AgentComingSoon() {
  return (
    <section id="agent-coming-soon" aria-labelledby="agent-soon-h" className={CARD}>
      <Badge>Coming soon</Badge>
      <h2 id="agent-soon-h" className="mt-3 text-xl font-bold">
        You can&rsquo;t switch it on yet
      </h2>
      <p className="text-fg-2 mt-1 max-w-[620px] text-sm">
        The event agent is not watching anything or writing cards for now. Until it is ready, you
        can write a rule of your own or switch on a strategy.
      </p>
      <div className="mt-4 flex flex-wrap gap-2.5">
        <Link
          href="/strategies"
          className="rounded-control bg-accent hover:bg-accent-deep inline-flex min-h-11 items-center px-5 text-sm font-semibold text-white"
        >
          Browse strategies
        </Link>
        <Link
          href="/rules"
          className="rounded-control border-line-strong hover:bg-hover inline-flex min-h-11 items-center border px-[18px] text-sm font-semibold"
        >
          Your rules
        </Link>
      </div>
    </section>
  );
}
