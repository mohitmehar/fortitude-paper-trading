'use client';

import { useEffect, useState, type ReactNode } from 'react';

import { Callout, MoneyText, SlideToConfirm } from '@fortitude/ui';

import { switchOnStrategy } from '../../lib/api/actions';
import { fetchSwitchOnPreviewAt, switchOnPath } from '../../lib/api/browser';
import type { Approval, SwitchOnDefaults, SwitchOnPreview } from '../../lib/wire/marketplace';
import { ClarityPrompt } from '../trust/clarity-prompt';

/**
 * S19, switching a strategy on (M3), drawn as the design's switch-on sheet.
 *
 * Four things he sets — budget, rupees per trade, daily loss limit, and who
 * places each trade — and one thing he reads before he signs: the worst day.
 * Every figure comes back from the server on each change, including each limit's
 * ceiling, so this form never works out 2% of anything.
 *
 * **"Ask me each time" is preselected** (D14), so letting it place trades by
 * itself is always his own deliberate choice. What he picked here is what the
 * slide signs, never what an earlier answer from the server echoed.
 *
 * **The slide is real when `signPath` is given**: it posts the same body with
 * `confirm: true`, and the screen shows "switched on" only on a run id the
 * server sent. A refusal (one owner per market, the gate, a ceiling) is the
 * server's own sentence and the form stays as it was. Without `signPath` the
 * slide is the old demo and says so, which keeps a caller that has not wired
 * its own sign route (a rule's "Run on paper") exactly as it was.
 */

export interface SwitchOnFormProps {
  /** `GET /api/v1/strategies/<slug>/switch-on`: the server's starting figures. */
  defaults: SwitchOnDefaults;
  strategyName: string;
  /**
   * Where to re-price. Defaults to the marketplace's route; one of his own
   * rules passes `rulesSwitchOnPath(ruleId)`, because spec 08's "Run on paper"
   * is this same step over `/v1/rules/{id}/switch-on`.
   */
  previewPath?: string;
  /**
   * Where the slide signs. Set it to make the slide real (`switchOnPath(slug)`
   * for a strategy). Left out, the slide is a demo that starts nothing.
   */
  signPath?: string;
}

/**
 * Whole rupees from integer paise, for a rupee input's starting value.
 *
 * Dropping the last two characters of an integer paise string, not dividing by
 * a hundred: the input is a text box of rupees, and the server scales it back.
 */
function rupeeInputValue(paise: string): string {
  return paise.length <= 2 ? '0' : paise.slice(0, -2);
}

/** The same figures the server just sent, carried into the first render. */
function asPreview(defaults: SwitchOnDefaults): SwitchOnPreview {
  return {
    slug: defaults.slug,
    instrument: defaults.instrument,
    version: defaults.version,
    budgetPaise: defaults.budgetPaise,
    perTradePaise: defaults.perTradePaise,
    perTradeCapPaise: defaults.perTradeCapPaise,
    dailyLossPaise: defaults.dailyLossPaise,
    dailyLossCapPaise: defaults.dailyLossCapPaise,
    totalLossPaise: defaults.totalLossPaise,
    worstDayPaise: defaults.worstDayPaise,
    approval: 'confirm_each',
    automaticUnlocked: defaults.automaticUnlocked,
    automaticNote: defaults.automaticNote,
    expiryDays: defaults.expiryDays,
    allowed: true,
  };
}

type Signed = { live: true; message: string } | { live: false };

export function SwitchOnForm({ defaults, strategyName, previewPath, signPath }: SwitchOnFormProps) {
  const path = previewPath ?? switchOnPath(defaults.slug);
  const [budget, setBudget] = useState(() => rupeeInputValue(defaults.budgetPaise));
  const [perTrade, setPerTrade] = useState(() => rupeeInputValue(defaults.perTradePaise));
  const [dailyLoss, setDailyLoss] = useState(() => rupeeInputValue(defaults.dailyLossPaise));
  const [approval, setApproval] = useState<Approval>('confirm_each');
  const [server, setServer] = useState<SwitchOnPreview>(() => asPreview(defaults));
  // The inputs the server's last answer was for. While they differ from what
  // is in the boxes, the figures on screen are stale and there is no slide.
  const [pricedFor, setPricedFor] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<string | undefined>();
  const [signed, setSigned] = useState<Signed | null>(null);

  const key = [budget, perTrade, dailyLoss, approval].join('|');
  const pricing = pricedFor !== key;

  useEffect(() => {
    let live = true;
    fetchSwitchOnPreviewAt(path, {
      budgetRupees: budget,
      perTradeRupees: perTrade,
      dailyLossRupees: dailyLoss,
      approval,
    })
      .then((answer) => {
        if (live) {
          setPricedFor(key);
          setServer({
            ...answer,
            automaticUnlocked: answer.automaticUnlocked || defaults.automaticUnlocked,
            automaticNote: answer.automaticNote ?? defaults.automaticNote,
          });
        }
      })
      .catch(() => {
        // Keep the last answer the server gave; nothing is recomputed here.
        if (live) setPricedFor(key);
      });

    return () => {
      live = false;
    };
  }, [defaults, path, key, budget, perTrade, dailyLoss, approval]);

  async function sign() {
    if (signPath === undefined) {
      setSigned({ live: false });
      return;
    }
    setSending(true);
    setRefusal(undefined);
    const result = await switchOnStrategy(signPath, {
      budgetRupees: budget,
      perTradeRupees: perTrade,
      dailyLossRupees: dailyLoss,
      approval,
      version: server.version,
    });
    setSending(false);
    if (result.ok) setSigned({ live: true, message: result.value.message });
    else setRefusal(result.message);
  }

  if (signed !== null) {
    return (
      <div className="flex flex-col gap-4">
        {signed.live ? (
          <div
            role="status"
            className="rounded-section border-protected-line bg-protected-bg border px-4 py-3"
          >
            <p className="text-up font-semibold">{signed.message}</p>
            <p className="text-fg-2 mt-1 text-sm">
              {strategyName} runs on paper on {server.instrument}, version{' '}
              <span className="num">{server.version}</span>, for{' '}
              <span className="num">{server.expiryDays}</span> days. STOP pauses it at any time.
            </p>
          </div>
        ) : (
          <>
            <Callout tone="info">
              Demo screen: nothing is connected yet, so no strategy was started.
            </Callout>
            <p role="status" className="text-sm">
              {strategyName} would now run on paper on {server.instrument}, version{' '}
              <span className="num">{server.version}</span>,{' '}
              {approval === 'automatic' ? 'placing trades for you' : 'asking you each time'}, for{' '}
              <span className="num">{server.expiryDays}</span> days.
            </p>
          </>
        )}
        <ClarityPrompt mode="strategy" />
      </div>
    );
  }

  const blocked = !server.allowed;

  return (
    <div className="flex flex-col gap-5">
      {signPath === undefined ? (
        <Callout tone="info">
          Demo screen: nothing is connected yet, so nothing starts when you slide.
        </Callout>
      ) : null}

      <section>
        <p className="text-fg-3 text-xs font-semibold uppercase tracking-wide">Market</p>
        <p className="mt-1 font-semibold">{server.instrument}</p>
        <p className="text-fg-3 text-[13px]">Set by the strategy, not by you.</p>
      </section>

      <RupeeField
        id="budget"
        label="Budget for this strategy"
        value={budget}
        onChange={setBudget}
        note={
          <>
            At most <MoneyText paise={defaults.maxBudgetPaise} whole />, your free money. The rest
            of your account stays out.
          </>
        }
      />
      <RupeeField
        id="per-trade"
        label="Most each trade can lose"
        value={perTrade}
        onChange={setPerTrade}
        note={
          <>
            At most <MoneyText paise={server.perTradeCapPaise} whole />, which is 2% of the budget.
          </>
        }
      />
      <RupeeField
        id="daily-loss"
        label="Daily loss limit"
        value={dailyLoss}
        onChange={setDailyLoss}
        note={
          <>
            At most <MoneyText paise={server.dailyLossCapPaise} whole />. Everything pauses until
            5:30 in the morning.
          </>
        }
      />

      {blocked && server.blockReason !== undefined ? (
        <p role="alert" className="text-down text-sm font-medium">
          {server.blockReason}
        </p>
      ) : null}

      <section
        aria-busy={pricing}
        className="rounded-section border-down/30 bg-risk-band border px-4 py-3"
      >
        <p className="text-fg-2 text-xs font-semibold uppercase tracking-wide">
          Most you can lose in a day, all trades together
        </p>
        <p className="money mt-0.5 text-[28px]">
          <MoneyText paise={server.worstDayPaise} whole tone="down" />
        </p>
        <p className="text-fg-2 mt-1 text-[13px]">
          Fees and funding are already inside that figure. It stops for good at{' '}
          <MoneyText paise={server.totalLossPaise} whole /> lost in total, and ends after{' '}
          <span className="num">{server.expiryDays}</span> days.
        </p>
      </section>

      <fieldset>
        <legend className="text-fg-3 text-xs font-semibold uppercase tracking-wide">
          Who places each trade
        </legend>
        <div className="mt-2 grid gap-2.5">
          <ApprovalChoice
            value="confirm_each"
            chosen={approval}
            onChoose={setApproval}
            title="Ask me each time"
            note="You get an alert when it finds a trade. Open it before the time shown and slide, or it is skipped."
          />
          <ApprovalChoice
            value="automatic"
            chosen={approval}
            onChoose={setApproval}
            title="Place trades for me"
            note={server.automaticNote ?? defaults.automaticNote}
            disabled={!server.automaticUnlocked}
          />
        </div>
        <p className="text-fg-3 mt-2 text-[13px]">
          Either way, a trade closes by itself at its stop or when its own exit rule is met, and you
          get an alert.
        </p>
      </fieldset>

      <div className="flex flex-col gap-2">
        <span className="bg-paper-2 text-fg-2 self-start rounded-full px-3 py-1 text-xs font-medium">
          Paper · nothing here is real money
        </span>
        <SlideToConfirm
          label={sending ? 'Switching on…' : 'Slide to switch on'}
          disabled={blocked || pricing || sending}
          disabledReason={
            blocked ? server.blockReason : pricing ? 'Working out the figures…' : undefined
          }
          onConfirm={() => void sign()}
        />
        {refusal === undefined ? null : (
          <p role="alert" className="text-down text-sm font-medium">
            {refusal}
          </p>
        )}
      </div>
    </div>
  );
}

function ApprovalChoice({
  value,
  chosen,
  onChoose,
  title,
  note,
  disabled = false,
}: {
  value: Approval;
  chosen: Approval;
  onChoose: (next: Approval) => void;
  title: string;
  note: string;
  disabled?: boolean;
}) {
  const on = chosen === value;
  return (
    <label
      className={`rounded-kisa has-[:focus-visible]:outline-link flex cursor-pointer items-start gap-3 border-[1.5px] p-3.5 has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60 has-[:focus-visible]:outline-2 ${
        on ? 'border-fg bg-raised' : 'border-line bg-hover'
      }`}
    >
      <input
        type="radio"
        name="approval"
        value={value}
        checked={on}
        disabled={disabled}
        onChange={() => onChoose(value)}
        aria-labelledby={`approval-${value}`}
        aria-describedby={`approval-${value}-note`}
        className="accent-accent mt-0.5 size-4 shrink-0"
      />
      <span className="text-[13px]">
        <b id={`approval-${value}`} className="mb-0.5 block text-sm">
          {title}
        </b>
        <span id={`approval-${value}-note`} className="text-fg-2">
          {note}
        </span>
      </span>
    </label>
  );
}

function RupeeField({
  id,
  label,
  value,
  onChange,
  note,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (next: string) => void;
  note: ReactNode;
}) {
  return (
    <div>
      <label htmlFor={id} className="text-fg-2 block text-sm font-medium">
        {label}
      </label>
      <div className="rounded-control border-line-faint bg-raised focus-within:border-link mt-1.5 flex min-h-12 items-center gap-1.5 border px-3">
        <span aria-hidden="true" className="money text-fg-2 text-xl">
          ₹
        </span>
        <input
          id={id}
          name={id}
          type="text"
          inputMode="numeric"
          pattern="[0-9]*"
          value={value === '' ? '' : Number(value).toLocaleString('en-IN')}
          onChange={(e) => onChange(e.target.value.replace(/[^0-9]/g, ''))}
          aria-describedby={`${id}-note`}
          className="money text-fg w-full bg-transparent text-xl outline-none"
        />
      </div>
      <p id={`${id}-note`} className="text-fg-3 mt-1 text-[13px]">
        {note}
      </p>
    </div>
  );
}
