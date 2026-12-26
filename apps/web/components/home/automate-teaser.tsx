import Link from 'next/link';

import { cn } from '@fortitude/ui';

import { BADGE_PLAIN, BADGE_SAFE, CARD } from '@/components/onboarding/styles';
import { soft } from '@/lib/server/soft';
import { AGENT_OPEN } from '@/lib/agent-open';
import { marketNames } from '@/lib/api/decode/home';
import { getAgentState } from '@/lib/api/home';
import { getRules } from '@/lib/api/server';

/**
 * The way into Automate, with what is actually running: his rules on paper
 * (`/v1/rules`) and whether the agent has a signed mandate
 * (`/v1/agent/mandate`). Either that cannot be read is simply not mentioned;
 * the card is still the door to Automate.
 *
 * Strategy runs are not listed: no route lists a trader's own runs yet.
 */
export async function AutomateTeaser() {
  const [rules, agent] = await Promise.all([
    getRules().catch(soft),
    AGENT_OPEN ? getAgentState().catch(soft) : null,
  ]);
  const running = rules?.filter((r) => r.running) ?? [];
  const badges: { text: string; on: boolean }[] = [];
  if (rules !== null) {
    if (running.length === 1)
      badges.push({ text: `1 rule on paper: ${running[0].name}`, on: true });
    else if (running.length > 1)
      badges.push({ text: `${running.length} rules on paper`, on: true });
    else if (rules.length > 0)
      badges.push({
        text: `${rules.length} saved ${rules.length === 1 ? 'rule' : 'rules'}, none running`,
        on: false,
      });
  }
  if (AGENT_OPEN && agent?.status === 'signed') {
    const names = marketNames(agent.instruments);
    badges.push({
      text:
        names.length > 0
          ? `Agent: on paper for ${names.join(', ')}, you confirm each`
          : 'Agent: on paper, you confirm each',
      on: true,
    });
  }

  return (
    <Link
      id="automate"
      href="/automate"
      className={cn(
        CARD,
        'hover:shadow-lift grid min-w-0 grid-cols-[auto_1fr_auto] items-center gap-4 transition hover:-translate-y-0.5',
      )}
    >
      <span
        aria-hidden="true"
        className="bg-kisa-soft text-kisa-deep grid size-11 place-items-center rounded-[14px]"
      >
        <svg
          width="22"
          height="22"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M12 3l1.8 4.6L18.5 9l-4.7 1.4L12 15l-1.8-4.6L5.5 9l4.7-1.4z" />
          <path d="M18 15l.9 2.1L21 18l-2.1.9L18 21l-.9-2.1L15 18l2.1-.9z" />
        </svg>
      </span>
      <div className="min-w-0">
        <b className="font-display text-[17px]">Automate</b>
        <div className="text-fg-3 text-xs">
          {AGENT_OPEN
            ? 'Rules, strategies and the agent. All on paper.'
            : 'Rules and strategies. All on paper.'}
        </div>
        {badges.length > 0 ? (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {badges.map((b) => (
              <span key={b.text} className={b.on ? BADGE_SAFE : BADGE_PLAIN}>
                {b.text}
              </span>
            ))}
          </div>
        ) : (
          <div className="text-fg-2 mt-2 text-sm">Nothing running yet.</div>
        )}
      </div>
      <span aria-hidden="true" className="text-fg-3 text-xl">
        →
      </span>
    </Link>
  );
}
