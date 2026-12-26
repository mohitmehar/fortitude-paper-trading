import { shortInstrumentName } from '../../lib/instruments';
import { Callout, KisaFace, MoneyText, type TradeCardData } from '@fortitude/ui';

import { ProposalCard } from './proposal-card';
import type { EventCardResponse, Outcome } from '../../lib/wire/agent';
import type { NudgeCostPart } from '../../lib/contracts';

/**
 * S23, the event card (A3), on the design's two columns.
 *
 * The main column, in spec 09's order: two or three ways it could go, how the
 * market moved after similar events, his own event trades, and the large-wallet
 * figures with a source and a time where the server sent them. The side column
 * is the proposal — or "Nothing to do", which is a real answer and shown as one.
 *
 * The model words the outcomes. Every number here comes from code, and every
 * impact line arrives in parts so a rupee inside it is still integer paise
 * rendered by `<MoneyText/>`. There are no probabilities anywhere, because the
 * schema has no field for one.
 *
 * The proposal becomes the ordinary trade card, with its "Because" amber until
 * he confirms it and the slide behind that. **Confirm-each, always** (Q18):
 * there is no other path to this card.
 *
 * Left out, because the event card does not send them: the design's chart of
 * past releases, the per-position impact table and the scenario timeline.
 */

function Impact({ parts }: { parts: NudgeCostPart[] }) {
  return (
    <>
      {parts.map((part, index) =>
        'paise' in part ? (
          <MoneyText
            key={index}
            paise={part.paise}
            whole
            signed
            tone={part.paise.startsWith('-') ? 'down' : 'up'}
          />
        ) : (
          <span key={index}>{part.text}</span>
        ),
      )}
    </>
  );
}

function OutcomeBlock({ outcome }: { outcome: Outcome }) {
  return (
    <li className="rounded-section border-line bg-high flex flex-col gap-1.5 border px-3.5 py-3">
      <p className="text-amber text-sm">{outcome.text}</p>
      {outcome.typicalImpact.length === 0 ? null : (
        <p className="text-fg-2 text-[13px]">
          <Impact parts={outcome.typicalImpact} />
        </p>
      )}
      {outcome.worstImpact.length === 0 ? null : (
        <p className="text-fg-2 text-[13px]">
          <Impact parts={outcome.worstImpact} />
        </p>
      )}
    </li>
  );
}

const SAFETY = 'Stop placed with the entry, watched on the mark price.';

export function EventCardView({ event }: { event: EventCardResponse }) {
  const card: TradeCardData | null =
    event.proposal === null ||
    event.cardTitle === undefined ||
    event.maxLossPaise === undefined ||
    event.maxGainPaise === undefined
      ? null
      : {
          title: shortInstrumentName(event.cardTitle),
          subtitle: event.cardSubtitle ?? 'Suggested by your agent',
          status: { label: 'Waiting for you', tone: 'info' },
          maxLossPaise: event.maxLossPaise,
          maxGainPaise: event.maxGainPaise,
          costToHoldPaisePerDay: event.costToHoldPaisePerDay ?? '0',
          // The thesis is the agent's words, so it is amber until he confirms
          // it, like any AI-filled value (rule 4).
          why: { text: event.proposal.thesis, aiFilled: true },
          safety: { text: event.safetyLine ?? SAFETY, protected: true },
          details: event.details ?? [],
          expiresInSeconds: event.expiresInSeconds ?? 600,
        };

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_400px]">
      <div className="flex min-w-0 flex-col gap-5">
        <section id="event-outcomes" aria-labelledby="outcomes-h" className="panel p-5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="outcomes-h" className="text-xl font-bold">
              Ways it could go
            </h2>
            <span className="text-fg-3 text-[13px]">Scenarios, not a forecast</span>
          </div>
          <p className="rounded-section bg-kisa-soft/60 text-fg mb-3 mt-2 flex items-center gap-2.5 px-3 py-2.5 text-[13px]">
            <KisaFace size={26} className="shrink-0" />
            <span>
              No odds on these. I can show you what happened after past events like this. I can’t
              tell you what this one will bring, and nobody can. The rupee figures are what each way
              would do to the trades you hold now.
            </span>
          </p>
          <ul className="grid gap-2 md:grid-cols-3">
            {event.outcomes.map((outcome) => (
              <OutcomeBlock key={outcome.id} outcome={outcome} />
            ))}
          </ul>
        </section>

        <section aria-labelledby="past-h" className="panel p-5">
          <h2 id="past-h" className="text-xl font-bold">
            What happened last time
          </h2>
          <p className={`mt-1 text-sm ${event.pastMovesTooFew ? 'text-amber' : 'text-fg-2'}`}>
            {event.pastMoves}
          </p>
        </section>

        <section aria-labelledby="you-h" className="panel p-5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="you-h" className="text-xl font-bold">
              You, around this event
            </h2>
            <span className="text-fg-3 text-[13px]">Your paper history</span>
          </div>
          <p className="text-fg-2 mt-1 text-sm">
            {event.hisEventTrades ?? 'You have not traded around enough of these yet to say.'}
          </p>
        </section>

        {event.wallets.length === 0 ? null : (
          <section aria-labelledby="wallets-h" className="panel p-5">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 id="wallets-h" className="text-xl font-bold">
                Large-wallet data
              </h2>
              <span className="text-fg-3 text-[13px]">Read as data, not a signal</span>
            </div>
            <ul className="divide-line mt-2 flex flex-col divide-y">
              {event.wallets.map((wallet) => (
                <li key={wallet.text} className="py-2 text-sm">
                  {wallet.text}
                  {wallet.source === undefined && wallet.at === undefined ? null : (
                    <span className="text-fg-3 block text-xs">
                      {[wallet.source, wallet.at].filter(Boolean).join(' · ')}
                    </span>
                  )}
                </li>
              ))}
            </ul>
            <p className="text-fg-2 mt-2 text-[13px]">
              Big holders hedge, shuffle between their own wallets, and are often wrong. These
              figures tell you who moved, not what happens next.
            </p>
          </section>
        )}
      </div>

      <aside id="event-proposal" className="flex flex-col gap-4 lg:sticky lg:top-24">
        {event.ignoredInstruction === undefined ? null : (
          <Callout tone="warning">{event.ignoredInstruction}</Callout>
        )}

        {event.proposal === null ? (
          <section aria-labelledby="nothing-h" className="panel p-5">
            <p className="text-fg-3 text-xs font-semibold uppercase tracking-wide">
              The agent proposes
            </p>
            <h2 id="nothing-h" className="mt-1 text-xl font-bold">
              Nothing to do
            </h2>
            <p className="text-fg-2 mt-1 text-sm">{event.nothingNote}</p>
          </section>
        ) : (
          <>
            <section aria-labelledby="proposal-h" className="panel p-5">
              <p className="text-fg-3 text-xs font-semibold uppercase tracking-wide">
                The agent proposes
              </p>
              <h2 id="proposal-h" className="mt-1 text-xl font-bold">
                {event.proposal.kind === 'hedge' ? 'A hedge' : 'A trade'}:{' '}
                {shortInstrumentName(event.cardTitle ?? event.proposal.instrument)}
              </h2>
              <p className="text-amber mt-2 text-sm">{event.proposal.thesis}</p>
              <div className="mt-3 grid grid-cols-2 gap-2 text-[13px]">
                <div className="rounded-section bg-high px-3 py-2">
                  <p className="text-fg-3 text-[11px] font-semibold uppercase tracking-wide">
                    For it
                  </p>
                  <p className="text-amber">{event.proposal.forIt}</p>
                </div>
                <div className="rounded-section bg-high px-3 py-2">
                  <p className="text-fg-3 text-[11px] font-semibold uppercase tracking-wide">
                    Against it
                  </p>
                  <p className="text-amber">{event.proposal.againstIt}</p>
                </div>
              </div>
              <p className="rounded-section bg-warn-bg mt-3 px-3 py-2 text-[13px]">
                <b>Wrong if:</b> <span className="text-amber">{event.proposal.invalidation}</span>
              </p>
              {event.proposal.reduceOnlyNote === undefined ? null : (
                <p className="text-fg-2 mt-2 text-[13px]">{event.proposal.reduceOnlyNote}</p>
              )}
              <p className="text-fg-3 mt-3 text-xs">
                The words in amber are the agent’s. Every rupee below is worked out by our code.
              </p>
            </section>

            {card === null ? null : (
              <>
                <span className="bg-paper-2 text-fg-2 self-start rounded-full px-3 py-1 text-xs font-medium">
                  Paper · nothing here is real money
                </span>
                <ProposalCard card={card} cardId={event.proposal.cardId} />
              </>
            )}
          </>
        )}
      </aside>
    </div>
  );
}
