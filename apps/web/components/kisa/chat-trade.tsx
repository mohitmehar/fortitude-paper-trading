'use client';

import Link from 'next/link';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';

import { Callout, KisaFace, cn, formatRupees } from '@fortitude/ui';

import { AssetBadge } from '@/components/asset-badge';
import { BacktestRequest } from '@/components/rules/backtest-request';
import { ReadbackCard } from '@/components/rules/readback-card';
import {
  amberChoice,
  askKisa,
  BrowserApiError,
  fetchReadback,
  readIntent,
  saveRule,
} from '@/lib/api/browser';
import {
  buildsCard,
  cardAmber,
  CHAT_SUGGESTIONS,
  previousWords,
  type CardAmber,
} from '@/lib/chat-trade';
import { draftToQuery } from '@/lib/draft';
import { findInstrument } from '@/lib/instruments';
import type { ChatIntent } from '@/lib/wire/chat';
import type { KisaAnswer } from '@/lib/wire/kisa';
import type { ReadbackResponse } from '@/lib/wire/rules';

import { KisaAnswerView } from './kisa-chat';
import {
  SizedResult,
  SizingControls,
  StopAndTarget,
  useSizedTrade,
} from '@/components/trade/option-a';

/**
 * Chat trade (`/trade/chat`, and the orb's sheet on every signed-in screen).
 *
 * He types what he wants; the api labels it (`POST /v1/kisa/intent`) and code
 * does the rest, the same way the other screens do:
 *
 * - a **trade** or a **limit** becomes the engine's own card preview, the one
 *   the ticket shows, and "Review and slide" opens the normal card page;
 * - a **rule** is read back by the plain-words rules reader from his words,
 *   then saved (it runs from Automate) and tested on past prices;
 * - a **backtest** tests the rule saved in this chat;
 * - anything else goes to Ask Kisa.
 *
 * Kisa never places anything. The model has no order tool, every figure here
 * comes from the engine, a value the model chose is amber until he taps it, and
 * only his slide on the card page places a trade (rules 3 and 4). Only his own
 * words travel back up; nothing Kisa said is ever sent.
 */

export interface ChatTradeProps {
  /** The market on the screen he is on, so "buy this" means it. */
  screenInstrument?: string;
  /** Tighter spacing for the orb's sheet. */
  compact?: boolean;
  className?: string;
}

type Reply =
  | { type: 'reading' }
  | { type: 'say'; text: string }
  | { type: 'card'; intent: ChatIntent }
  | { type: 'rule'; intent: ChatIntent }
  | { type: 'backtest' }
  | { type: 'answer'; answer: KisaAnswer }
  | { type: 'failed'; text: string };

interface Turn {
  id: number;
  words: string;
  reply: Reply;
}

interface SavedRuleRef {
  ruleId: string;
  version: number;
}

const FAILED = 'Kisa could not answer just now. Try again in a moment.';

function failure(error: unknown, fallback = FAILED): string {
  return error instanceof BrowserApiError && error.detail ? error.detail : fallback;
}

export function ChatTrade({ screenInstrument, compact = false, className }: ChatTradeProps) {
  const inputId = useId();
  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [saved, setSaved] = useState<SavedRuleRef | null>(null);
  const next = useRef(1);
  const end = useRef<HTMLDivElement>(null);
  const busy = turns.some((t) => t.reply.type === 'reading');

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'nearest' });
  }, [turns]);

  const settle = (id: number, reply: Reply) =>
    setTurns((all) => all.map((t) => (t.id === id ? { ...t, reply } : t)));

  async function send(message: string) {
    const words = message.trim();
    if (!words || busy) return;
    const id = next.current++;
    const previous = previousWords(turns.map((t) => t.words));
    setDraft('');
    setTurns((all) => [...all, { id, words, reply: { type: 'reading' } }]);

    let intent: ChatIntent | null = null;
    try {
      intent = await readIntent(words, { previousText: previous, screenInstrument });
    } catch {
      // A label that could not be read is a question, never a card.
      intent = null;
    }

    if (intent !== null && intent.kind !== 'question') {
      if (intent.missing.length > 0) return settle(id, { type: 'say', text: intent.say });
      if (buildsCard(intent)) return settle(id, { type: 'card', intent });
      if (intent.kind === 'rule') return settle(id, { type: 'rule', intent });
      if (intent.kind === 'backtest') return settle(id, { type: 'backtest' });
    }
    try {
      settle(id, { type: 'answer', answer: await askKisa(words, previous) });
    } catch (error) {
      settle(id, { type: 'failed', text: failure(error) });
    }
  }

  return (
    <div className={cn('flex min-h-0 flex-col', className)}>
      <div
        className={cn(
          'flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto',
          compact ? 'p-3' : 'py-2',
        )}
        aria-live="polite"
        aria-busy={busy}
        aria-label="Your chat with Kisa"
        role="log"
      >
        <p className="rounded-kisa border-protected-line bg-protected-bg flex items-start gap-2.5 border px-4 py-3 text-[13px]">
          <KisaFace size={22} className="mt-0.5 shrink-0" />
          <span>
            <strong>Kisa never places anything.</strong> Every card waits for your slide. Amber
            means she filled it in, so check it first.
          </span>
        </p>

        {turns.map((t) => (
          <div key={t.id} className="flex flex-col gap-2">
            <p className="bg-fg max-w-[85%] self-end rounded-[18px] rounded-br-md px-4 py-2.5 text-sm text-white">
              {t.words}
            </p>
            <KisaReply reply={t.reply} words={t.words} saved={saved} onSaved={setSaved} />
          </div>
        ))}
        <div ref={end} />
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void send(draft);
        }}
        className={cn('pt-3', compact ? 'border-line-strong border-t px-3 pb-3' : '')}
      >
        <ul className="mb-2 flex gap-2 overflow-x-auto pb-1 [scrollbar-width:none]">
          {CHAT_SUGGESTIONS.map((s) => (
            <li key={s} className="shrink-0">
              <button
                type="button"
                disabled={busy}
                onClick={() => void send(s)}
                className="border-line-strong bg-raised text-fg-2 hover:text-fg hover:bg-hover inline-flex min-h-11 items-center whitespace-nowrap rounded-full border px-3.5 text-[13px]"
              >
                {s}
              </button>
            </li>
          ))}
        </ul>
        <div className="border-line-strong bg-raised focus-within:border-kisa focus-within:ring-kisa-soft flex items-center gap-2 rounded-[28px] border p-1.5 pl-4 shadow-sm focus-within:ring-4">
          <label htmlFor={inputId} className="sr-only">
            Tell Kisa what you want
          </label>
          <input
            id={inputId}
            type="text"
            autoComplete="off"
            maxLength={500}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Tell Kisa what you want, in plain words"
            className="text-fg placeholder:text-fg-3 min-h-11 min-w-0 flex-1 bg-transparent text-sm outline-none"
          />
          <button
            type="submit"
            disabled={busy || draft.trim() === ''}
            aria-label="Send"
            className="bg-fg grid size-11 shrink-0 place-items-center rounded-full text-lg text-white disabled:opacity-40"
          >
            <span aria-hidden="true">↑</span>
          </button>
        </div>
      </form>
    </div>
  );
}

function KisaSays({ children, mood = 'smile' }: { children: ReactNode; mood?: 'smile' | 'oh' }) {
  return (
    <div className="flex items-start gap-2.5">
      <KisaFace size={28} mood={mood} className="mt-1 shrink-0" />
      <div className="bg-raised border-line-faint min-w-0 flex-1 rounded-[18px] rounded-tl-md border px-4 py-3 text-sm">
        {children}
      </div>
    </div>
  );
}

function KisaReply({
  reply,
  words,
  saved,
  onSaved,
}: {
  reply: Reply;
  words: string;
  saved: SavedRuleRef | null;
  onSaved: (rule: SavedRuleRef) => void;
}) {
  switch (reply.type) {
    case 'reading':
      return (
        <p role="status" className="text-fg-3 pl-10 text-sm">
          Kisa is reading that&hellip;
        </p>
      );
    case 'say':
      return <KisaSays>{reply.text}</KisaSays>;
    case 'failed':
      return (
        <KisaSays mood="oh">
          <p role="alert">{reply.text}</p>
        </KisaSays>
      );
    case 'answer':
      return (
        <KisaSays>
          <KisaAnswerView answer={reply.answer} />
        </KisaSays>
      );
    case 'card':
      return (
        <KisaSays>
          <p>{reply.intent.say}</p>
          <ChatTradeCard intent={reply.intent} />
        </KisaSays>
      );
    case 'rule':
      return (
        <KisaSays>
          <p>{reply.intent.say}</p>
          <ChatRule words={words} onSaved={onSaved} />
        </KisaSays>
      );
    case 'backtest':
      return (
        <KisaSays>
          {saved === null ? (
            <p>
              I test rules you have saved. Tell me the rule first, for example &ldquo;Buy gold when
              RSI is under 30&rdquo;, then save it and ask again.
            </p>
          ) : (
            <div className="flex flex-col gap-2">
              <p>
                I&rsquo;ll test your saved rule on past prices. The numbers come from the test, not
                from me, and land on the rule&rsquo;s page.
              </p>
              <BacktestRequest
                ruleId={saved.ruleId}
                version={saved.version}
                label="Test it on past prices"
              />
              <Link
                href={`/rules/${saved.ruleId}`}
                className="text-link hover:text-link-hover inline-flex min-h-11 items-center text-sm font-semibold"
              >
                See the results →
              </Link>
            </div>
          )}
        </KisaSays>
      );
  }
}

// --- a trade or a limit: the engine's preview, then the normal card page -------------

const AMBER_LABEL: Record<CardAmber, string> = {
  instrument: 'market',
  side: 'side',
  rupees_at_risk: 'risk',
  limit_price_rupees: 'limit price',
  stop: 'stop',
};

function Amber({
  field,
  pending,
  onConfirm,
  children,
}: {
  field: CardAmber;
  pending: boolean;
  onConfirm: (field: CardAmber) => void;
  children: ReactNode;
}) {
  if (!pending) return <span className="num font-semibold">{children}</span>;
  return (
    <button
      type="button"
      onClick={() => onConfirm(field)}
      aria-label={`Confirm the ${AMBER_LABEL[field]}`}
      title="Kisa filled this in. Tap to confirm."
      className="num border-amber-bright bg-warn-bg text-fg min-h-9 rounded-full border-[1.5px] px-2.5 text-[13px] font-semibold"
    >
      {children}
    </button>
  );
}

function rupees(paise: string): string {
  return formatRupees(paise, { whole: true });
}

export function ChatTradeCard({ intent }: { intent: ChatIntent }) {
  const instrument = intent.instrument ?? '';
  const side = intent.side ?? 'buy';
  const limit = intent.kind === 'limit';
  const spec = findInstrument(instrument);
  const amber = cardAmber(intent);
  const [confirmed, setConfirmed] = useState<ReadonlySet<CardAmber>>(new Set());
  const [editing, setEditing] = useState(false);
  // Option A, as on Simple trade and the chart: his stop from sign-up, and
  // leverage or capital. The engine places the stop and target and sizes the
  // card; nothing here is worked out in the browser.
  const trade = useSizedTrade({
    instrument,
    side,
    entryRupees: limit && intent.limitPriceRupees !== null ? intent.limitPriceRupees : undefined,
  });
  const sized = trade.sized;
  const preview = sized?.preview ?? null;
  const failed = preview === null ? trade.failed : null;

  const pending = (f: CardAmber) => amber.includes(f) && !confirmed.has(f);
  const left = amber.filter((f) => !confirmed.has(f)).length;
  const confirm = (f: CardAmber) => setConfirmed((s) => new Set(s).add(f));
  const name = spec?.plainName ?? instrument;

  if (failed !== null)
    return (
      <Callout tone="warning" className="mt-3">
        {failed}
      </Callout>
    );
  if (preview === null) {
    return (
      <p role="status" className="text-fg-3 mt-3 text-sm">
        Building your card on live prices&hellip;
      </p>
    );
  }

  const href = `/trade/card?${draftToQuery({
    instrument,
    side,
    maxLossPaise: preview.requestedMaxLossPaise,
    entry: limit ? preview.entry : undefined,
    stop: preview.stop,
    target: preview.target,
    leverage: sized?.leverage ?? preview.leverage,
    orderType: limit ? 'limit' : 'market',
    from: 'chat',
  })}`;
  const ready = left === 0 && preview.allowed && !trade.pending;
  // He named a different amount: every trade uses the stop from sign-up, and
  // the card says so rather than quietly using another figure.
  const saidOther =
    intent.rupeesAtRisk !== null && `${intent.rupeesAtRisk}00` !== preview.requestedMaxLossPaise;

  return (
    <section
      aria-label={`${name} trade card`}
      className="border-line-faint bg-raised shadow-soft mt-3 flex flex-col gap-3 rounded-[20px] border p-4"
    >
      <header className="flex items-start gap-3">
        <AssetBadge instrument={instrument} size={40} />
        <div className="min-w-0 flex-1">
          <p className="font-semibold">
            <Amber field="instrument" pending={pending('instrument')} onConfirm={confirm}>
              {name}
            </Amber>
            ,{' '}
            <Amber field="side" pending={pending('side')} onConfirm={confirm}>
              {side === 'buy' ? 'up' : 'down'}
            </Amber>{' '}
            · {limit ? `limit ${rupees(preview.entryPaise)}` : 'market'}
          </p>
          <p className="text-fg-3 text-xs">Live prices · paper, not real money</p>
        </div>
        <span className="text-amber border-amber-bright rounded-full border px-2 py-0.5 text-[11px] font-semibold">
          Drafted by Kisa
        </span>
      </header>

      {sized === null ? null : <StopAndTarget sized={sized} pending={trade.pending} />}

      <dl className="grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1.5 text-[13px]">
        {limit ? (
          <>
            <dt className="text-fg-2">{side === 'buy' ? 'Buys' : 'Sells'} when at</dt>
            <dd className="text-right">
              <Amber
                field="limit_price_rupees"
                pending={pending('limit_price_rupees')}
                onConfirm={confirm}
              >
                {rupees(preview.entryPaise)}
              </Amber>
            </dd>
          </>
        ) : null}
        <dt className="text-fg-2">Stop</dt>
        <dd className="text-right">
          <Amber field="stop" pending={pending('stop')} onConfirm={confirm}>
            {rupees(preview.stopPaise)}
          </Amber>
        </dd>
        <dt className="text-fg-2">Your stop</dt>
        <dd className="num text-right font-semibold">
          {rupees(preview.requestedMaxLossPaise)} from Limits
        </dd>
        <dt className="text-fg-2">Leverage</dt>
        <dd className="num text-right font-semibold">
          {preview.leverage}x · {rupees(preview.marginPaise)} of yours held
        </dd>
      </dl>
      {saidOther ? (
        <p className="text-fg-2 text-xs leading-snug">
          You said ₹{intent.rupeesAtRisk}. Every trade uses your per-trade limit,{' '}
          {rupees(preview.requestedMaxLossPaise)};{' '}
          <Link href="/limits" className="text-link font-medium">
            change it in Limits
          </Link>
          .
        </p>
      ) : null}

      <button
        type="button"
        aria-expanded={editing}
        onClick={() => setEditing((e) => !e)}
        className="text-link hover:text-link-hover inline-flex min-h-11 items-center self-start text-[13px] font-medium"
      >
        {editing ? 'Done changing the size' : 'Change leverage, capital or target'}
      </button>
      {editing ? (
        <div className="border-line flex flex-col gap-3 border-t pt-3">
          <SizingControls trade={trade} />
          <SizedResult trade={trade} name={name.replace(/\s*\(.*\)$/, '')} />
        </div>
      ) : null}

      {preview.allowed ? null : (
        <Callout tone="warning">
          {preview.blockReason ?? 'The risk check blocked this card.'}
        </Callout>
      )}

      {ready ? (
        <Link
          href={href}
          className="bg-fg inline-flex min-h-12 items-center justify-center rounded-full px-5 text-sm font-semibold text-white"
        >
          Review and slide →
        </Link>
      ) : (
        <button
          type="button"
          disabled
          className="bg-fg min-h-12 rounded-full px-5 text-sm font-semibold text-white opacity-40"
        >
          Review and slide →
        </button>
      )}
      <p className="text-fg-3 text-center text-xs">
        {left > 0
          ? `Waiting for you. Confirm the ${left} amber value${left === 1 ? '' : 's'}, then review and slide.`
          : limit
            ? 'Waiting for you. If the price never gets there, nothing happens.'
            : 'Waiting for you. Nothing is placed until you slide.'}
      </p>
    </section>
  );
}

// --- a rule: the plain-words reader, then save, then test ----------------------------

function ChatRule({ words, onSaved }: { words: string; onSaved: (rule: SavedRuleRef) => void }) {
  const [answer, setAnswer] = useState<ReadbackResponse | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState<ReadonlySet<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<SavedRuleRef | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    // His own words go to the rules reader, never anything the model wrote.
    fetchReadback(words)
      .then((r) => {
        if (live) setAnswer(r);
      })
      .catch((error: unknown) => {
        if (live) setRefused(failure(error, 'Rule writing is not available right now.'));
      });
    return () => {
      live = false;
    };
  }, [words]);

  if (refused !== null)
    return (
      <Callout tone="warning" className="mt-3">
        {refused}
      </Callout>
    );
  if (answer === null) {
    return (
      <p role="status" className="text-fg-3 mt-3 text-sm">
        Reading it back&hellip;
      </p>
    );
  }

  const amberLines = answer.cases.flatMap((c) => c.lines).filter((l) => l.amber);
  const left = amberLines.filter((l) => !confirmed.has(l.valueRef)).length;
  const noStop =
    answer.refusal?.reason === 'NO_STOP_POSSIBLE' ||
    answer.unsupported.some((p) => p.reason === 'NO_STOP_POSSIBLE');
  const canSave = answer.cases.length > 0 && !noStop && left === 0;

  async function save() {
    if (!canSave || saving) return;
    setSaving(true);
    setSaveError(null);
    try {
      const rule = await saveRule(words, [...confirmed].map(amberChoice), {
        acknowledged: answer?.unsupported.some((p) => p.needsAck) ?? false,
      });
      const ref = { ruleId: rule.ruleId, version: rule.version };
      setSaved(ref);
      onSaved(ref);
    } catch (error) {
      setSaveError(failure(error, 'That could not be saved. Try again.'));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="mt-3 flex flex-col gap-3">
      {answer.question === null ? null : <Callout tone="info">{answer.question}</Callout>}
      {answer.cases.map((c) => (
        <ReadbackCard
          key={c.caseId}
          readbackCase={c}
          confirmed={confirmed}
          onConfirm={(ref) => setConfirmed((s) => new Set(s).add(ref))}
          footer={answer.footer}
          notes={answer.notes}
        />
      ))}
      {answer.unsupported.map((p) => (
        <Callout key={`${p.reason}-${p.quote}`} tone="info">
          I can&rsquo;t do &ldquo;{p.quote}&rdquo; yet. Open Rules to see what I can read.
        </Callout>
      ))}
      {noStop ? (
        <Callout tone="warning">
          {answer.refusal?.message ?? 'Every rule needs a stop, so this one cannot be saved.'}
        </Callout>
      ) : saved === null ? (
        answer.cases.length === 0 ? null : (
          <div className="flex flex-col gap-2">
            <button
              type="button"
              disabled={!canSave || saving}
              onClick={() => void save()}
              className="bg-accent min-h-11 rounded-full px-5 text-sm font-semibold text-white disabled:opacity-50"
            >
              {saving ? 'Saving…' : 'Save as a rule (runs in Automate)'}
            </button>
            {left > 0 ? (
              <p className="text-amber text-xs">
                Confirm the <span className="num">{left}</span> amber value
                {left === 1 ? '' : 's'} first.
              </p>
            ) : null}
            <p className="text-fg-3 text-xs">
              Saved rules live under Automate. Nothing runs until it is tested and you switch it on,
              and then you choose: it asks you before each trade, or places them for you.
            </p>
            {saveError === null ? null : <Callout tone="warning">{saveError}</Callout>}
          </div>
        )
      ) : (
        <div className="rounded-kisa border-protected-line bg-protected-bg flex flex-col gap-2 border p-4">
          <p role="status" className="text-sm">
            Saved as version <span className="num">{saved.version}</span>. Ask &ldquo;how would that
            have done?&rdquo; or test it now.
          </p>
          <BacktestRequest
            ruleId={saved.ruleId}
            version={saved.version}
            label="Test it on past prices"
          />
          <Link
            href={`/rules/${saved.ruleId}`}
            className="text-link hover:text-link-hover inline-flex min-h-11 items-center text-sm font-semibold"
          >
            Open it in Automate →
          </Link>
        </div>
      )}
    </div>
  );
}
