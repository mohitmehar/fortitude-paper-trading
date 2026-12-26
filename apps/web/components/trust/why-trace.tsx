import Link from 'next/link';

import { Callout, KisaFace, MoneyText } from '@fortitude/ui';

import type { OrderRow } from '../../lib/api/decode/trade';
import { orderStatement, plainName } from '../../lib/order-words';
import { priceToPaise } from '../../lib/server/prices';
import type { StopMove, TraceSection, WhyResponse } from '../../lib/wire/trust';
import {
  CHECK_NAMES,
  checkNote,
  friendlyTimes,
  isClosedResult,
  isStopMoveLine,
  nudgeLine,
  parseCardLine,
  parseFill,
  parseOrderLines,
  resultLine,
  roleTitle,
  stepLine,
  tidy,
  wholeRupeesIn,
  type Rate,
} from '../../lib/why-words';
import { istWhen } from '../../lib/ist-format';

/**
 * S28, "Why did this happen" (C1), drawn as docs/design/kisa/why.html.
 *
 * It reads top to bottom as a short story, in spec 06's order: what started it,
 * the card he saw, how it was approved, the checks, the orders and their steps,
 * the fills and costs, and where it stands. **The screen renders the sections in
 * the order the server sends them** and has no control that reorders or hides
 * one - `why.SECTIONS` is that order, and `tests/trust.test.tsx` holds it. The
 * numbers beside each title are its place in that order, nothing more.
 *
 * The sections arrive as a title and finished sentences with the engine's codes
 * in them. `lib/why-words.ts` reads those exact shapes and says them in plain
 * words (a step is "Filled, by the market", a nudge is "the late-night note", a
 * price is rupees a unit at the api's own rate); a line it does not know is
 * shown as it is. It works out no money: `result_paise` stays integer paise and
 * goes through `<MoneyText/>`, and every other rupee figure is the api's own,
 * rounded to whole rupees.
 *
 * Every sentence is built by code from a stored record. **The AI writes none of
 * it**, which is why there is no amber anywhere on this page and no slide: it
 * is a record, and it is reachable from a push (rule 15).
 *
 * Narrow screens: every grid child is `min-w-0` and only the recent-orders
 * strip and the checks table scroll sideways, so the page is never wider than
 * the phone.
 */

/** Sections that read better across the whole width: the long ones. */
const WIDE = new Set(['Orders and states', 'Risk checks']);

/** `build_trace`'s check line: "Check 3: passed. (card build)", with an optional sentence. */
const CHECK_LINE = /^Check (\d+): (passed|blocked)\.(?: (.*?))? \((card build|pre send)\)$/;

type CheckCell = { passed: boolean; note: string | null };
type CheckRow = { n: number; card?: CheckCell; send?: CheckCell };

/**
 * The check lines as a table: one row per check, one column per run (at the
 * card, before sending). Null when any line is not in the shape above, so an
 * unfamiliar record is shown as the lines it is rather than guessed at.
 * A check that ran more than once in a phase shows blocked if any run blocked.
 */
export function checkTable(lines: readonly string[]): CheckRow[] | null {
  if (lines.length === 0) return null;
  const rows = new Map<number, CheckRow>();
  for (const line of lines) {
    const m = CHECK_LINE.exec(line.trim());
    if (m === null) return null;
    const n = Number(m[1]);
    const cell: CheckCell = { passed: m[2] === 'passed', note: m[3] ?? null };
    const row = rows.get(n) ?? { n };
    const key = m[4] === 'card build' ? 'card' : 'send';
    const prior = row[key];
    row[key] = prior === undefined || cell.passed === false ? cell : prior;
    rows.set(n, row);
  }
  return [...rows.values()].sort((a, b) => a.n - b.n);
}

function Cell({ cell }: { cell: CheckCell | undefined }) {
  if (cell === undefined) return <span className="text-fg-3">Not run</span>;
  return (
    <span className={cell.passed ? 'text-up font-semibold' : 'text-down font-semibold'}>
      {cell.passed ? '✓ Passed' : '✕ Blocked'}
      {cell.note ? (
        <span className="text-fg-2 block text-xs font-normal">{checkNote(cell.note)}</span>
      ) : null}
    </span>
  );
}

/** "All 8 checks passed, twice." The engine's check 0 is the safety gate before the eight: counted apart. */
function checksSummary(rows: CheckRow[], both: boolean): string {
  const gate = rows.some((r) => r.n === 0);
  const count = rows.filter((r) => r.n !== 0).length;
  const checks = count === 1 ? '1 check' : `${count} checks`;
  const subject = gate
    ? count === 0
      ? 'The safety gate'
      : `The safety gate and all ${checks}`
    : `All ${checks}`;
  return `${subject} passed${both ? ', twice' : ''}.`;
}

function Checks({ rows }: { rows: CheckRow[] }) {
  const both = rows.every((r) => r.card?.passed && r.send?.passed);
  const once = rows.every((r) => (r.card ?? r.send)?.passed);
  const allOnce = once && rows.every((r) => r.send === undefined || r.card === undefined);
  return (
    <>
      <p className="text-fg-2 mb-2.5 text-sm">
        {both
          ? checksSummary(rows, true)
          : allOnce
            ? checksSummary(rows, false)
            : 'Not every check passed. The blocked one is marked.'}
      </p>
      <div className="-mx-1 max-w-full overflow-x-auto px-1">
        <table className="w-full min-w-[420px] text-left text-[13.5px]">
          <thead>
            <tr className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
              <th className="py-1.5 pr-3 font-semibold">Check</th>
              <th className="py-1.5 pr-3 font-semibold">At the card</th>
              <th className="py-1.5 font-semibold">Before sending</th>
            </tr>
          </thead>
          <tbody className="divide-line divide-y">
            {rows.map((r) => (
              <tr key={r.n}>
                <td className="py-2 pr-3">
                  {r.n === 0 ? (
                    <span className="text-fg-3 mr-1.5 text-xs font-semibold uppercase">Gate</span>
                  ) : (
                    <span className="num text-fg-3 mr-1.5">{r.n}.</span>
                  )}
                  {CHECK_NAMES[r.n] ?? `Check ${r.n}`}
                </td>
                <td className="py-2 pr-3">
                  <Cell cell={r.card} />
                </td>
                <td className="py-2">
                  <Cell cell={r.send} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/** The design's asset tiles (`.asset.gold` ...), by the instrument's first word. */
const TILES: Record<string, { glyph: string; className: string }> = {
  gold: { glyph: 'Au', className: 'bg-[#fbf0d4] text-[#8a6410]' },
  silver: { glyph: 'Ag', className: 'bg-[#eceef2] text-[#4d5260]' },
  oil: { glyph: 'Oil', className: 'bg-[#e9e5f5] text-[#4b3f86]' },
};

function tile(name: string): { glyph: string; className: string } {
  return (
    TILES[name.toLowerCase().split(' ')[0] ?? ''] ?? {
      glyph: name.replace(/[^A-Za-z0-9]/g, '').slice(0, 3) || '·',
      className: 'bg-paper-2 text-fg-2',
    }
  );
}

/**
 * The way the trade went, from an order: an entry is as it says, but a close,
 * a stop or a target is the other side of the trade it ends (a sell to close an
 * up trade is "up", not "down").
 */
export function tradeDirection(o: Pick<OrderRow, 'role' | 'side'>): 'up' | 'down' {
  const exit =
    o.role === 'close' || o.role === 'stop' || o.role === 'target' || o.role === 'protective_stop';
  const buy = o.side === 'buy';
  return exit ? (buy ? 'down' : 'up') : buy ? 'up' : 'down';
}

/** Orders that start a story: an entry, or a close he asked for. */
const STORY_ROLES = new Set(['entry', 'close']);

/** A rupee price a unit from a dollar price, at the api's own rate; null without one. */
function rupeeOf(usd: string | null, rate: Rate): string | null {
  if (usd === null || rate === null) return null;
  return priceToPaise(usd, rate.mark, rate.markPaise)?.toString() ?? null;
}

/**
 * The recent-orders picker (from `GET /v1/orders`): jump to another order's
 * story without going back. Links only - it opens records, it changes nothing.
 * Only this strip scrolls sideways; it never widens the page.
 */
export function RecentOrders({ orders, current }: { orders: OrderRow[]; current?: string }) {
  const shown = orders.filter((o) => STORY_ROLES.has(o.role)).slice(0, 8);
  if (shown.length === 0) return null;
  return (
    <div className="mb-5 min-w-0 max-w-full">
      <span className="text-fg-3 mb-2 block text-xs font-semibold uppercase tracking-[0.08em]">
        Recent orders
      </span>
      <nav
        aria-label="Recent orders"
        className="-mx-1 flex max-w-full gap-2 overflow-x-auto px-1 pb-1"
      >
        {shown.map((o) => {
          const on = o.orderId === current;
          const name = plainName(o.displayName);
          const t = tile(name);
          return (
            <Link
              key={o.orderId}
              href={`/orders/${encodeURIComponent(o.orderId)}/why`}
              prefetch={false}
              aria-current={on ? 'page' : undefined}
              className={`rounded-kisa grid min-h-11 shrink-0 grid-cols-[32px_auto] items-center gap-x-2.5 border px-3 py-2 text-left text-sm transition-colors ${
                on
                  ? 'border-fg bg-raised text-fg shadow-[0_0_0_2px_var(--color-fg)]'
                  : 'border-line-strong bg-raised text-fg hover:bg-hover'
              }`}
            >
              <span
                aria-hidden="true"
                className={`font-display row-span-2 grid size-8 place-items-center rounded-lg text-xs font-bold ${t.className}`}
              >
                {t.glyph}
              </span>
              <span className="font-semibold">
                {name}, {tradeDirection(o)}
                {o.role === 'close' ? ' · closed' : ''}
              </span>
              <span className="text-fg-3 text-xs">
                {orderStatement(o)} · {istWhen(o.createdAt)}
              </span>
            </Link>
          );
        })}
      </nav>
    </div>
  );
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type Ctx = {
  rate: Rate;
  orders: OrderRow[];
  stopMoves: StopMove[];
};

/**
 * One stop move in plain words, with rupees. A passed move says what the risk
 * went from and to; a refused one says what it would have risked. The prices
 * sit one tap behind (rule 1), in rupees a unit when there is a rate.
 */
export function StopMoveLine({ move, rate }: { move: StopMove; rate: Rate }) {
  const when = istWhen(move.at);
  const from = rupeeOf(move.fromPrice, rate);
  const to = rupeeOf(move.toPrice, rate);
  const after = move.atRiskPaise;
  const before = move.previousAtRiskPaise;
  const refused = move.verdict === 'refused';
  return (
    <p data-part="stop-move" data-verdict={move.verdict} className="text-[15px] leading-snug">
      {refused ? (
        <>
          A wider stop was refused
          {to === null ? null : (
            <>
              {' '}
              (at <MoneyText paise={to} whole /> a unit)
            </>
          )}
          :{' '}
          {after === null ? (
            'it was more than your limits allow.'
          ) : (
            <>
              it would have risked <MoneyText paise={after} whole round="up" />, more than your
              limits allow.
            </>
          )}{' '}
          Your old stop stayed where it was.
        </>
      ) : (
        <>
          You moved the stop
          {from === null || to === null ? null : (
            <>
              {' '}
              from <MoneyText paise={from} whole /> to <MoneyText paise={to} whole /> a unit
            </>
          )}
          :{' '}
          {before !== null && after !== null ? (
            <>
              at risk went from <MoneyText paise={before} whole round="up" /> to{' '}
              <MoneyText paise={after} whole round="up" />.
            </>
          ) : after !== null ? (
            <>
              at risk is now <MoneyText paise={after} whole round="up" />.
            </>
          ) : (
            'it is recorded.'
          )}
        </>
      )}
      {when === '' ? null : <span className="text-fg-3"> · {when}</span>}
    </p>
  );
}

function Timeline({ lines, ctx }: { lines: readonly string[]; ctx: Ctx }) {
  const parsed = parseOrderLines(lines);
  if (parsed === null) return <Plain lines={lines} />;
  return (
    <div className="flex flex-col gap-4">
      {parsed.groups.map((g) => {
        const row = ctx.orders.find((o) => o.orderId === g.orderId);
        const level = row?.stopPrice ?? row?.limitPrice ?? null;
        const rupees =
          g.role === 'stop' || g.role === 'protective_stop' || g.role === 'target'
            ? rupeeOf(level, ctx.rate)
            : null;
        return (
          <div key={g.orderId} data-part="order-steps">
            <p className="text-[15px] font-semibold">
              {roleTitle(g.role)}
              {rupees === null ? null : (
                <>
                  {' '}
                  at <MoneyText paise={rupees} whole /> a unit
                </>
              )}
              <span className="num text-fg-3 ml-2 text-xs font-normal">{g.orderId}</span>
            </p>
            {g.note ? (
              <p className="text-fg-2 mt-0.5 text-[13px]">{wholeRupeesIn(g.note)}</p>
            ) : null}
            <ol className="border-line ml-1 mt-1.5 flex flex-col gap-1 border-l-2 pl-3">
              {g.steps.map((s, i) => (
                <li key={`${s.at}-${i}`} className="text-fg-2 text-[13.5px]">
                  {stepLine(s.state, s.cause)}
                  <span className="text-fg-3"> · {friendlyTimes(s.at)}</span>
                </li>
              ))}
            </ol>
          </div>
        );
      })}
      {ctx.stopMoves.map((move, i) => (
        <StopMoveLine key={`${move.at}-${i}`} move={move} rate={ctx.rate} />
      ))}
      {parsed.rest
        .filter((line) => ctx.stopMoves.length === 0 || !isStopMoveLine(line))
        .map((line, i) => (
          <p key={`${line}-${i}`} className="text-[15px] leading-snug">
            {nudgeLine(line) ?? friendlyTimes(tidy(line))}
          </p>
        ))}
    </div>
  );
}

function Plain({ lines }: { lines: readonly string[] }) {
  return (
    <ul className="flex flex-col gap-1.5">
      {lines.map((line, index) => (
        <li
          key={`${line}-${index}`}
          // `build_trace` indents an order's step changes under it.
          className={
            line === line.trimStart()
              ? 'text-[15px] leading-snug'
              : 'border-line text-fg-2 num ml-1 border-l-2 pl-3 text-[13px]'
          }
        >
          {friendlyTimes(tidy(line.trim()))}
        </li>
      ))}
    </ul>
  );
}

/** Which fee a fill carries: the order's own job. A close or a stop closes the trade. */
const FEE_TO: Record<string, string> = {
  entry: 'Fee to open',
  close: 'Fee to close',
  stop: 'Fee to close',
  protective_stop: 'Fee to close',
  target: 'Fee to close',
};

/** A fee in whole rupees (it carries its GST), or "under ₹1" when it is less than that, never ₹0. */
export function feeInRupees(fee: string): string {
  const m = /^(-|−)?₹([\d,]+)(?:\.(\d{1,2}))?$/.exec(fee);
  if (m !== null && m[2] === '0' && m[3] !== undefined && Number(m[3]) > 0 && Number(m[3]) < 50) {
    return 'under ₹1';
  }
  return wholeRupeesIn(fee);
}

function Fills({ lines, ctx }: { lines: readonly string[]; ctx: Ctx }) {
  return (
    <ul className="flex flex-col gap-1.5">
      {lines.map((line, i) => {
        const fill = parseFill(line);
        if (fill === null) {
          return (
            <li key={`${line}-${i}`} className="text-[15px] leading-snug">
              {friendlyTimes(wholeRupeesIn(tidy(line.trim())))}
            </li>
          );
        }
        const order = ctx.orders.find((o) => o.orderId === fill.orderId);
        const size = order?.sizeContracts;
        const role = order?.role;
        const price = rupeeOf(fill.price, ctx.rate);
        const how =
          size === undefined || size === fill.contracts
            ? `all ${fill.contracts}`
            : `${fill.contracts} of ${size}`;
        return (
          <li key={`${line}-${i}`} className="text-[15px] leading-snug">
            Filled, {how}
            {price === null ? null : (
              <>
                {' '}
                at <MoneyText paise={price} whole /> a unit
              </>
            )}
            {fill.fee === null ? null : (
              <>
                . {FEE_TO[role ?? 'entry'] ?? 'Fee'} {feeInRupees(fill.fee)}
              </>
            )}
            .
          </li>
        );
      })}
    </ul>
  );
}

function CardMini({ lines, order }: { lines: readonly string[]; order?: OrderRow }) {
  const card = lines.length > 0 ? parseCardLine(lines[0]) : null;
  if (card === null) return <Plain lines={lines} />;
  const name = order ? plainName(order.displayName) : card.name;
  const t = tile(name);
  return (
    <div>
      <div
        data-part="card-mini"
        className="rounded-kisa border-line bg-bg flex items-center gap-3 border px-3.5 py-3"
      >
        <span
          aria-hidden="true"
          className={`font-display grid size-10 shrink-0 place-items-center rounded-xl text-sm font-bold ${t.className}`}
        >
          {t.glyph}
        </span>
        <div className="min-w-0">
          <p className="font-display text-base font-bold">
            {name}, {card.direction}
          </p>
          <p className="text-fg-2 text-[13px]">
            The most you could lose was <b>{wholeRupeesIn(card.loss, true)}</b>
          </p>
        </div>
      </div>
      {lines.length > 1 ? (
        <div className="mt-2.5">
          <Plain lines={lines.slice(1)} />
        </div>
      ) : null}
    </div>
  );
}

function Section({
  section,
  n,
  ctx,
  order,
}: {
  section: TraceSection;
  n: number;
  ctx: Ctx;
  order?: OrderRow;
}) {
  const checks = section.title === 'Risk checks' ? checkTable(section.lines) : null;
  const lines = section.lines;
  let body;
  if (lines.length === 0) {
    body = <p className="text-fg-3 text-sm">Nothing recorded here.</p>;
  } else if (checks !== null) {
    body = <Checks rows={checks} />;
  } else if (section.title === 'Orders and states') {
    body = <Timeline lines={lines} ctx={ctx} />;
  } else if (section.title === 'Fills and costs') {
    body = <Fills lines={lines} ctx={ctx} />;
  } else if (section.title === 'Card') {
    body = <CardMini lines={lines} order={order} />;
  } else if (section.title === 'Result') {
    body = <Plain lines={lines.map(resultLine)} />;
  } else {
    body = <Plain lines={lines} />;
  }
  return (
    <section
      aria-label={section.title}
      className={`rounded-card border-line-strong bg-raised shadow-card min-w-0 border p-5 sm:p-6 ${
        WIDE.has(section.title) ? 'md:col-span-2' : ''
      }`}
    >
      <div className="mb-3 flex items-center gap-2.5">
        <span
          aria-hidden="true"
          className="bg-paper-2 text-fg-2 num grid size-7 shrink-0 place-items-center rounded-full text-[13px] font-bold"
        >
          {n}
        </span>
        <h2 className="font-display text-base font-bold">{section.title}</h2>
      </div>
      {body}
    </section>
  );
}

export function WhyTrace({
  trace,
  order,
  orderRef,
  orders = [],
  rate = null,
}: {
  trace: WhyResponse;
  order?: OrderRow;
  /** The id in the address, which is the Fortitude id when he came from a list. */
  orderRef?: string;
  /** His recent orders, to name the size and the stop level of each order in the story. */
  orders?: OrderRow[];
  /** The api's own rate for this instrument (its mark in dollars and in paise), to give prices in rupees. */
  rate?: Rate;
}) {
  const result = trace.resultPaise;
  const shownId =
    order?.orderId ??
    (orderRef !== undefined && !UUID.test(orderRef)
      ? orderRef
      : UUID.test(trace.orderId)
        ? null
        : trace.orderId);
  const resultLines = trace.sections.find((s) => s.title === 'Result')?.lines ?? [];
  const closed = isClosedResult(resultLines) || order?.role === 'close';
  const cardLine = trace.sections.find((s) => s.title === 'Card')?.lines[0];
  const card = cardLine === undefined ? null : parseCardLine(cardLine);
  const ctx: Ctx = { rate, orders, stopMoves: trace.stopMoves ?? [] };
  const direction = order ? tradeDirection(order) : null;
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <section
        aria-label="This order"
        className="rounded-card border-line-strong bg-raised shadow-lift flex min-w-0 flex-wrap items-end justify-between gap-5 border p-5 sm:p-7"
      >
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="font-display text-xl font-bold">
              {order ? `${plainName(order.displayName)}, ${direction}` : 'This order'}
            </h2>
            {shownId === null ? null : (
              <span className="num bg-paper-2 text-fg-2 rounded-full px-2.5 py-0.5 text-xs font-semibold">
                {shownId}
              </span>
            )}
            {order ? (
              <span className="bg-paper-2 text-fg-2 rounded-full px-2.5 py-0.5 text-xs font-semibold">
                {orderStatement(order)}
              </span>
            ) : null}
          </div>
          {result === null ? (
            <p className="text-fg-2 mt-2 text-sm">No result recorded yet.</p>
          ) : (
            <>
              <p className="mt-2">
                <MoneyText
                  paise={result}
                  whole
                  signed={!/^-?0*$/.test(result)}
                  size="xl"
                  tone={
                    result.startsWith('-') && !/^-0*$/.test(result)
                      ? 'down'
                      : /^0*$/.test(result)
                        ? 'default'
                        : 'up'
                  }
                  className="whitespace-nowrap"
                />
              </p>
              <p className="text-fg-2 mt-1 text-[13px]">
                {closed ? 'Final result' : 'So far'}
                {card === null ? (
                  ''
                ) : (
                  <> · the most it could lose was {wholeRupeesIn(card.loss, true)}</>
                )}
              </p>
            </>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {closed ? null : (
            <Link
              href={order ? `/positions#pos-${encodeURIComponent(order.symbol)}` : '/positions'}
              className="border-line-faint bg-raised hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-5 text-sm font-semibold"
            >
              {order ? 'Open the trade' : 'Your trades'}
            </Link>
          )}
          <Link
            href={closed ? '/positions' : '/limits'}
            className="bg-paper-2 hover:bg-line-faint inline-flex min-h-11 items-center rounded-full px-5 text-sm font-semibold"
          >
            {closed ? 'Your trades' : 'Your limits'}
          </Link>
        </div>
      </section>

      {trace.causeRecorded ? null : (
        <Callout tone="warning">
          What started this was not recorded. Everything else below is still from the record.
        </Callout>
      )}

      <div data-part="story" className="grid min-w-0 gap-4 md:grid-cols-2">
        {trace.sections.map((section, i) => (
          <Section key={section.title} section={section} n={i + 1} ctx={ctx} order={order} />
        ))}
      </div>

      <div
        data-part="sealed"
        className="rounded-kisa border-line text-fg-2 flex items-start gap-3 border border-dashed px-4 py-3.5 text-[13px]"
      >
        <KisaFace size={24} className="mt-0.5 shrink-0" />
        <p>
          Every line here comes from a record written when it happened, and the record can&apos;t be
          edited, not even by us. Nothing on this page was worded by the assistant. Times are IST.
        </p>
      </div>
    </div>
  );
}
