'use client';

import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { MoneyText, cn } from '@fortitude/ui';

import { tightenLimit } from '../../lib/api/actions';
import type { TightenKey, Tightened } from '../../lib/api/decode/actions';
import type { SignedLimit } from '../../lib/wire/trust';

/**
 * "Tighten a limit" (K1, `docs/design/kisa/limits.html#tighten`).
 *
 * Tighter only, on the server's word. The range runs from the server's floor
 * (`tighten_min`) up to the limit he has now, so it cannot even be dragged
 * looser, and `PUT /v1/limits` refuses a looser figure with one sentence if
 * one ever arrives. Nothing is shown as done until the server has answered with
 * the version that now applies.
 *
 * **Two deliberate taps, not a slide.** This screen is what a limit alert
 * opens, so it carries no approval control (rule 15; `tests/screen-guards`).
 * Tightening approves nothing and can only make trading stricter, but it
 * cannot be undone in the beta, so the first tap only shows what will change
 * and the second does it.
 */

const KEYS: readonly TightenKey[] = ['per_trade', 'day', 'trades', 'open'];

const NAMES: Record<TightenKey, string> = {
  per_trade: 'Most I’ll lose on one trade',
  day: 'Most I’ll lose in a day',
  trades: 'Trades a day',
  open: 'Open trades at once',
};

/** Whole rupees from integer paise, rounded down (`up` rounds a part rupee up). */
function rupees(paise: string, up = false): number | null {
  if (!/^\d+$/.test(paise)) return null;
  const whole = paise.length > 2 ? Number(paise.slice(0, -2)) : 0;
  const part = paise.length > 2 ? paise.slice(-2) : paise;
  return up && Number(part) > 0 ? whole + 1 : whole;
}

interface Choice {
  key: TightenKey;
  money: boolean;
  /** Now, as paise or a count. */
  now: string;
  /** Range bounds and step in whole rupees, or in counts. */
  min: number;
  max: number;
  step: number;
}

function choices(limits: SignedLimit[]): Choice[] {
  const out: Choice[] = [];
  for (const key of KEYS) {
    const l = limits.find((x) => x.id === key);
    if (l === undefined || !l.tightenable || l.tightenMin === undefined) continue;
    const money = key === 'per_trade' || key === 'day';
    const now = money ? l.paise : l.value;
    if (now === undefined || !/^\d+$/.test(now)) continue;
    const max = money ? rupees(now) : Number(now);
    const min = money ? rupees(l.tightenMin, true) : Number(l.tightenMin);
    if (max === null || min === null || min >= max) continue;
    out.push({ key, money, now, min, max, step: money ? 10 : 1 });
  }
  return out;
}

const asSent = (c: Choice, v: number): string => (c.money ? `${v}00` : String(v));
const tighter = (c: Choice, v: number): boolean => BigInt(asSent(c, v)) < BigInt(c.now);

function Shown({ money, value }: { money: boolean; value: string }) {
  return money ? <MoneyText paise={value} whole /> : <span className="num">{value}</span>;
}

type Stage =
  { name: 'pick' } | { name: 'confirm' } | { name: 'saving' } | { name: 'done'; done: Tightened };

export function TightenLimit({ limits }: { limits: SignedLimit[] }) {
  const router = useRouter();
  const options = choices(limits);
  const [key, setKey] = useState<TightenKey | null>(options[0]?.key ?? null);
  const choice = options.find((c) => c.key === key) ?? options[0];
  const [value, setValue] = useState<number | null>(choice?.max ?? null);
  const [stage, setStage] = useState<Stage>({ name: 'pick' });
  const [error, setError] = useState<string | null>(null);

  if (choice === undefined) {
    return (
      <p className="text-fg-2 text-sm">
        Every limit you can tighten here is already as tight as it goes.
      </p>
    );
  }
  const v = value === null || value > choice.max || value < choice.min ? choice.max : value;
  const on = tighter(choice, v);

  function pick(next: TightenKey) {
    const c = options.find((o) => o.key === next);
    setKey(next);
    setValue(c?.max ?? null);
    setError(null);
    setStage({ name: 'pick' });
  }

  async function save(c: Choice, chosen: number) {
    setStage({ name: 'saving' });
    setError(null);
    const result = await tightenLimit(c.key, asSent(c, chosen));
    if (result.ok) {
      setStage({ name: 'done', done: result.value });
      router.refresh();
    } else {
      setError(result.message);
      setStage({ name: 'confirm' });
    }
  }

  return (
    <div className="grid items-start gap-6 md:grid-cols-2">
      <div>
        <label htmlFor="tighten-pick" className="text-fg-2 block text-[13px] font-semibold">
          Which limit
        </label>
        <select
          id="tighten-pick"
          value={choice.key}
          onChange={(e) => pick(e.target.value as TightenKey)}
          disabled={stage.name === 'saving'}
          className="rounded-control border-line-faint bg-high text-fg mt-1 min-h-11 w-full border px-3 text-sm"
        >
          {options.map((o) => (
            <option key={o.key} value={o.key}>
              {NAMES[o.key]}
            </option>
          ))}
        </select>
        <div className="mt-3.5 flex items-center gap-3.5">
          <input
            type="range"
            aria-label="New limit"
            min={choice.min}
            max={choice.max}
            step={choice.step}
            value={v}
            disabled={stage.name === 'saving'}
            onChange={(e) => {
              setValue(Number(e.target.value));
              setError(null);
              if (stage.name !== 'saving') setStage({ name: 'pick' });
            }}
            className="accent-fg flex-1"
          />
          <span className="font-display min-w-[100px] text-right text-[28px] font-bold tracking-tight">
            <Shown money={choice.money} value={asSent(choice, v)} />
          </span>
        </div>
        <p className="text-fg-3 mt-1.5 text-xs">
          {on ? (
            <>
              From <Shown money={choice.money} value={choice.now} /> to{' '}
              <Shown money={choice.money} value={asSent(choice, v)} />. It starts with your next
              order.
            </>
          ) : (
            <>
              Now <Shown money={choice.money} value={choice.now} />. Drag left to tighten. The
              lowest it can go is <Shown money={choice.money} value={asSent(choice, choice.min)} />.
            </>
          )}
        </p>
      </div>

      <div>
        <div className="bg-paper-2 rounded-card text-fg-2 [&_b]:text-fg px-4 py-3.5 text-sm">
          <b>You can always tighten, and it works at once.</b> Loosening isn&rsquo;t available in
          the beta, so a tighter limit stays. Open trades keep the stops they were opened with.
        </div>

        {stage.name === 'done' ? (
          <div
            role="status"
            className="bg-kisa-soft rounded-card text-fg mt-4 flex flex-col gap-1 px-4 py-3 text-sm"
          >
            <b>{stage.done.message}</b>
            <span className="text-fg-2 text-[13px]">
              Open trades keep the stops they were opened with.
            </span>
          </div>
        ) : stage.name === 'pick' ? (
          <button
            type="button"
            disabled={!on}
            onClick={() => setStage({ name: 'confirm' })}
            className={cn(
              'mt-4 inline-flex min-h-12 w-full items-center justify-center rounded-full px-5 text-sm font-semibold',
              on ? 'bg-fg text-white' : 'bg-paper-2 text-fg-3',
            )}
          >
            {on ? (
              <>
                Tighten to&nbsp;
                <Shown money={choice.money} value={asSent(choice, v)} />
              </>
            ) : (
              'Move the limit down first'
            )}
          </button>
        ) : (
          <div
            role="group"
            aria-label="Check the new limit"
            className="border-line-strong rounded-card mt-4 flex flex-col gap-3 border p-4"
          >
            <p className="text-sm">
              <b>
                {NAMES[choice.key]}: <Shown money={choice.money} value={choice.now} /> to{' '}
                <Shown money={choice.money} value={asSent(choice, v)} />.
              </b>{' '}
              You can&rsquo;t loosen it again in the beta.
            </p>
            {error === null ? null : (
              <p role="alert" className="text-down text-[13px]">
                Not changed. {error}
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={stage.name === 'saving'}
                onClick={() => void save(choice, v)}
                className="bg-fg min-h-11 rounded-full px-5 text-sm font-semibold text-white disabled:opacity-60"
              >
                {stage.name === 'saving' ? 'Saving…' : 'Yes, tighten it'}
              </button>
              <button
                type="button"
                disabled={stage.name === 'saving'}
                onClick={() => {
                  setError(null);
                  setStage({ name: 'pick' });
                }}
                className="border-line-faint text-fg-2 min-h-11 rounded-full border px-5 text-sm disabled:opacity-60"
              >
                Not now
              </button>
            </div>
          </div>
        )}
        <p className="text-fg-3 mt-2.5 text-center text-xs">
          Only you change a limit, never Kisa, a strategy or the agent.
        </p>
      </div>
    </div>
  );
}
