'use client';

import { useEffect, useMemo, useState, type ReactNode } from 'react';

import { Callout, MoneyText, SlideToConfirm } from '@fortitude/ui';

import { Badge, CARD, CARD_LIFT, Label, ToggleChip } from './bits';
import { shortInstrumentName } from '../../lib/instruments';
import { comingUp } from '../../lib/agent-calendar';
import { previewMandate, signMandate } from '../../lib/api/actions';
import type { CalendarEventWire } from '../../lib/calendar';
import type { MandateDefaults, MandatePreview } from '../../lib/wire/agent';
import { useKisa } from '../kisa';

/**
 * S22, "Switch it on": what the agent watches (step 1) and the mandate it may
 * act inside (step 2), signed with the slide (A1, A2).
 *
 * There is **no brief to write** — a free-text brief is an injection surface
 * and A1 says no brief — and **no second approval mode**, because Q18
 * (DECISIONS D8) holds agent-originated trades at confirm-each for the whole
 * beta. The approval row is fixed text, and the body this form sends carries
 * confirm-each and nothing else.
 *
 * The three limits start as the server's figures (from his limits, or the
 * mandate in force) and are **amber until he confirms each**, like any value
 * he did not type (rule 4). Changing one confirms it. The slide stays asleep
 * until all three are his and the server's preview says the mandate is allowed.
 *
 * With `live`, every change is re-priced by `POST /v1/agent/mandate` with
 * `confirm: false`, and the slide posts the same body with `confirm: true`.
 * "Signed" is shown only on a version the server made; a refusal is the
 * server's sentence. Without `live` (the stand-in build) the slide signs
 * nothing and says so.
 *
 * Left out, because the mandate has no field for it: the design's large-wallet
 * toggle. The event card shows wallet figures whenever the agent had them.
 */

/** The step a − or + moves each limit by, in whole rupees. (Assumption: design defaults.) */
const STEP = { budget: 1000, perTrade: 50, daily: 100 } as const;

type Field = keyof typeof STEP;

function rupees(paise: string): number {
  return paise.length <= 2 ? 0 : Number(paise.slice(0, -2));
}

export type MandateSignedResult =
  { live: true; version: number; message: string } | { live: false };

export function MandateForm({
  defaults,
  live = false,
  events,
  now,
  onSigned,
}: {
  defaults: MandateDefaults;
  /** Re-price and sign against the api. Off in the stand-in build. */
  live?: boolean;
  /** The curated calendar, for "the next one it would cover". */
  events: readonly CalendarEventWire[];
  /** The render's clock, from the server. */
  now: Date;
  onSigned: (signed: MandateSignedResult) => void;
}) {
  const kisa = useKisa();
  const current = defaults.current ?? null;
  const [kinds, setKinds] = useState<ReadonlySet<string>>(
    () => new Set<string>(current?.eventTypes ?? []),
  );
  const [instruments, setInstruments] = useState<ReadonlySet<string>>(
    () => new Set<string>(current?.instruments ?? []),
  );
  const [values, setValues] = useState<Record<Field, number>>(() => ({
    budget: rupees(current?.budgetPaise ?? defaults.budgetPaise),
    perTrade: rupees(current?.perTradePaise ?? defaults.perTradePaise),
    daily: rupees(current?.dailyLossPaise ?? defaults.dailyLossPaise),
  }));
  const [mine, setMine] = useState<ReadonlySet<Field>>(() => new Set());
  const [server, setServer] = useState<MandatePreview | null>(null);
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<string | undefined>();

  const nothingPicked = kinds.size === 0 || instruments.size === 0;

  useEffect(() => {
    if (!live || nothingPicked) return;
    let fresh = true;
    previewMandate({
      eventTypes: [...kinds],
      instruments: [...instruments],
      budgetRupees: String(values.budget),
      perTradeRupees: String(values.perTrade),
      dailyLossRupees: String(values.daily),
    }).then((result) => {
      if (!fresh) return;
      if (result.ok) {
        setServer(result.value);
        setRefusal(undefined);
      } else {
        setServer(null);
        setRefusal(result.message);
      }
    });
    return () => {
      fresh = false;
    };
  }, [live, nothingPicked, kinds, instruments, values]);

  const next = useMemo(
    () =>
      comingUp(
        events,
        { eventTypes: [...kinds], instruments: [...instruments], expiresAt: null },
        now,
        1,
      )[0],
    [events, kinds, instruments, now],
  );

  const left = 3 - mine.size;
  const reason = nothingPicked
    ? 'Pick at least one kind of event and one market.'
    : left > 0
      ? 'Confirm the amber parts first.'
      : (server?.blockReason ?? defaults.blockReason);

  function set(field: Field, value: number) {
    setValues((v) => ({ ...v, [field]: Math.max(0, Math.floor(value)) }));
    setMine((m) => new Set(m).add(field));
  }

  async function sign() {
    if (!live) {
      onSigned({ live: false });
      return;
    }
    setSending(true);
    setRefusal(undefined);
    const result = await signMandate({
      eventTypes: [...kinds],
      instruments: [...instruments],
      budgetRupees: String(values.budget),
      perTradeRupees: String(values.perTrade),
      dailyLossRupees: String(values.daily),
    });
    setSending(false);
    if (result.ok) onSigned({ live: true, ...result.value });
    else setRefusal(result.message);
  }

  const shownTotal = server?.totalLossPaise ?? current?.totalLossPaise ?? defaults.totalLossPaise;
  const shownBudget = server?.budgetPaise ?? current?.budgetPaise ?? defaults.budgetPaise;
  const expiry = server?.expiryDays ?? defaults.expiryDays;

  return (
    <div className="mt-5 grid items-start gap-[22px] lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
      <section id="agent-watch" aria-labelledby="watch-h" className={CARD}>
        <Label>Step 1 of 2</Label>
        <h2 id="watch-h" className="mt-1.5 text-xl font-bold">
          What should it watch?
        </h2>
        <p className="text-fg-2 mt-1.5 text-sm">
          No brief to write. Pick the events and the markets. You can change them whenever you sign
          again.
        </p>

        <fieldset className="m-0 mt-[18px] border-0 p-0">
          <legend>
            <Label>Events</Label>
          </legend>
          <div className="mt-2.5 flex flex-wrap gap-2">
            {defaults.eventTypes.map((type) => (
              <ToggleChip
                key={type.kind}
                on={kinds.has(type.kind)}
                onToggle={() =>
                  setKinds((previous) => {
                    const nextSet = new Set(previous);
                    if (nextSet.has(type.kind)) nextSet.delete(type.kind);
                    else nextSet.add(type.kind);
                    return nextSet;
                  })
                }
              >
                {type.name}
              </ToggleChip>
            ))}
          </div>
        </fieldset>

        <fieldset className="m-0 mt-[18px] border-0 p-0">
          <legend>
            <Label>Markets</Label>
          </legend>
          <div className="mt-2.5 flex flex-wrap gap-2">
            {defaults.instruments.map((instrument) => (
              <ToggleChip
                key={instrument.id}
                on={instruments.has(instrument.id)}
                onToggle={() =>
                  setInstruments((previous) => {
                    const nextSet = new Set(previous);
                    if (nextSet.has(instrument.id)) nextSet.delete(instrument.id);
                    else nextSet.add(instrument.id);
                    return nextSet;
                  })
                }
              >
                {shortInstrumentName(instrument.name)}
              </ToggleChip>
            ))}
          </div>
        </fieldset>

        <p className="text-fg-3 mt-3.5 text-[13px]" aria-live="polite">
          {nothingPicked ? (
            'Pick at least one event and one market.'
          ) : (
            <>
              <span className="num">{kinds.size}</span> kind{kinds.size === 1 ? '' : 's'} of event,{' '}
              <span className="num">{instruments.size}</span> market
              {instruments.size === 1 ? '' : 's'}.{' '}
              {next === undefined
                ? 'Nothing on the calendar for these in the next two weeks.'
                : `The next one it would cover: ${next.title}, ${next.weekday} ${next.time}.`}
            </>
          )}
        </p>

        <ul className="mt-4 flex flex-col gap-1.5 text-[13px]">
          {defaults.cannotDo.map((line) => (
            <li key={line} className="text-fg-2 flex gap-2">
              <span aria-hidden="true" className="text-kisa-deep">
                ✓
              </span>
              {line}
            </li>
          ))}
        </ul>
      </section>

      <section id="agent-draft" aria-labelledby="draft-h" className={CARD_LIFT}>
        <div className="flex items-center justify-between gap-2">
          <Label>Step 2 of 2 · Your mandate</Label>
          <Badge>Paper</Badge>
        </div>
        <h2 id="draft-h" className="mt-1.5 text-xl font-bold">
          What the agent may do
        </h2>
        <p className="text-fg-2 mt-1.5 text-sm">
          These start from your limits, in <b className="text-amber">amber</b>. Change any of them,
          or confirm them as they are. Nothing runs until you sign.
        </p>

        {live ? null : (
          <Callout tone="info" className="mt-3">
            Demo screen: nothing is connected, so nothing starts when you slide.
          </Callout>
        )}

        <LimitRow
          label="Budget"
          hint={
            <>
              Up to <MoneyText paise={defaults.maxBudgetPaise} whole />, your paper account
            </>
          }
          value={values.budget}
          step={STEP.budget}
          confirmed={mine.has('budget')}
          onSet={(v) => set('budget', v)}
          onConfirm={() => setMine((m) => new Set(m).add('budget'))}
        />
        <LimitRow
          label="Most per trade"
          hint="The most one trade can lose"
          value={values.perTrade}
          step={STEP.perTrade}
          confirmed={mine.has('perTrade')}
          onSet={(v) => set('perTrade', v)}
          onConfirm={() => setMine((m) => new Set(m).add('perTrade'))}
        />
        <LimitRow
          label="Daily loss"
          hint="It stops proposing for the day after this"
          value={values.daily}
          step={STEP.daily}
          confirmed={mine.has('daily')}
          onSet={(v) => set('daily', v)}
          onConfirm={() => setMine((m) => new Set(m).add('daily'))}
        />

        {shownTotal === null ? null : (
          <FixedRow
            label="Total loss"
            note={
              <>
                Of the agent&rsquo;s <MoneyText paise={shownBudget} whole /> budget, not of your
                account
              </>
            }
          >
            <MoneyText paise={shownTotal} whole />
          </FixedRow>
        )}
        <FixedRow label="Most leverage" note="Never above 5x">
          <span className="num">{defaults.maxLeverage}x</span>
        </FixedRow>
        <FixedRow label="Open at once · trades a day" note="Fixed for the agent">
          <span className="num">
            {defaults.openPositions} · {defaults.tradesPerDay}
          </span>
        </FixedRow>
        <FixedRow label="Approval" note="The only way for the agent">
          You confirm each one
        </FixedRow>
        <p className="text-fg-2 mt-1.5 px-1 text-[13px]">{defaults.approvalNote}</p>
        <FixedRow label="Ends" note="After you sign">
          <span className="num">{expiry}</span> days
        </FixedRow>

        <div className="mt-3 flex items-center justify-between gap-2">
          <span className="text-fg-3 text-[13px]">
            {left > 0 ? (
              <>
                <span className="num">{left}</span> to confirm
              </>
            ) : (
              'All yours'
            )}
          </span>
          <button
            type="button"
            disabled={left === 0}
            onClick={() => setMine(new Set<Field>(['budget', 'perTrade', 'daily']))}
            className="rounded-control bg-kisa-soft text-kisa-deep min-h-11 px-4 text-sm font-semibold disabled:opacity-50"
          >
            ✓ Confirm all
          </button>
        </div>

        {server === null ? null : (
          <div className="rounded-section bg-risk-band mt-4 px-4 py-3">
            <Label>Most it can lose in a day, all trades together</Label>
            <p className="money text-risk mt-1 text-[22px]">
              <MoneyText paise={server.worstDayPaise} whole />
            </p>
          </div>
        )}

        <div
          className="mt-4"
          onPointerDownCapture={() => {
            if (left > 0) {
              kisa.point(
                '#agent-draft',
                'Confirm each amber value first, or tap Confirm all. Then the slide wakes up.',
                { yes: 'Okay', noSpot: true },
              );
            }
          }}
        >
          <SlideToConfirm
            label={
              sending
                ? 'Signing…'
                : left > 0
                  ? 'Confirm the amber parts first'
                  : `Slide to sign for ${expiry} days`
            }
            disabled={reason !== undefined || sending || (live && server === null)}
            disabledReason={reason}
            onConfirm={() => void sign()}
          />
          <p className="text-fg-3 mt-2.5 text-center text-[12.5px]">
            Signing lets it propose for <span className="num">{expiry}</span> days. It still can’t
            place anything without you.
          </p>
          {refusal === undefined ? null : (
            <p role="alert" className="text-down mt-2 text-sm font-medium">
              {refusal}
            </p>
          )}
        </div>
      </section>
    </div>
  );
}

function LimitRow({
  label,
  hint,
  value,
  step,
  confirmed,
  onSet,
  onConfirm,
}: {
  label: string;
  hint: ReactNode;
  value: number;
  step: number;
  confirmed: boolean;
  onSet: (value: number) => void;
  onConfirm: () => void;
}) {
  const id = `limit-${label.toLowerCase().replace(/\W+/g, '-')}`;
  return (
    <div
      data-confirmed={confirmed}
      className={`rounded-section min-[28rem]:grid-cols-[minmax(0,1fr)_auto] mt-2 grid grid-cols-1 items-center gap-x-2.5 gap-y-1 border-[1.5px] px-3 py-2.5 transition-colors ${
        confirmed ? 'border-line bg-raised' : 'border-amber bg-warn-bg'
      }`}
    >
      <label htmlFor={id} className="text-fg-2 text-[13px] font-semibold">
        {label}
        <small className={`block text-xs font-medium ${confirmed ? 'text-fg-3' : 'text-amber'}`}>
          {confirmed ? 'Yours' : 'Filled from your limits'} · {hint}
        </small>
      </label>
      <div className="flex items-center justify-end gap-1.5">
        <button
          type="button"
          aria-label={`Lower ${label.toLowerCase()}`}
          disabled={value <= 0}
          onClick={() => onSet(value - step)}
          className="border-line-strong bg-raised flex size-11 items-center justify-center rounded-full border text-lg disabled:opacity-35"
        >
          −
        </button>
        <span className="money flex items-center text-[17px]">
          ₹
          <input
            id={id}
            type="text"
            inputMode="numeric"
            pattern="[0-9]*"
            value={value.toLocaleString('en-IN')}
            onChange={(e) => onSet(Number(e.target.value.replace(/[^0-9]/g, '') || '0'))}
            className="money w-[92px] bg-transparent text-right outline-none"
          />
        </span>
        <button
          type="button"
          aria-label={`Raise ${label.toLowerCase()}`}
          onClick={() => onSet(value + step)}
          className="border-line-strong bg-raised flex size-11 items-center justify-center rounded-full border text-lg"
        >
          +
        </button>
        {confirmed ? null : (
          <button
            type="button"
            aria-label={`Confirm ${label.toLowerCase()}`}
            onClick={onConfirm}
            className="border-amber text-amber bg-raised flex size-11 items-center justify-center rounded-full border font-bold"
          >
            ✓
          </button>
        )}
      </div>
    </div>
  );
}

function FixedRow({
  label,
  note,
  children,
}: {
  label: string;
  note: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="rounded-section border-line bg-high mt-2 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2.5 border-[1.5px] px-3 py-2.5">
      <div className="text-fg-2 text-[13px] font-semibold">
        {label}
        <small className="text-fg-3 block text-xs font-medium">{note}</small>
      </div>
      <b className="money text-[17px]">{children}</b>
    </div>
  );
}
