import type { EquityCurve } from '../../lib/wire/marketplace';

/**
 * The rupee equity curve with its deepest fall shaded (M2, discuss 1), so the
 * picture says the same thing as the figures above it: worst first.
 *
 * The server sends points already scaled to 0–1000 in both directions. That is
 * deliberate: a browser that divided rupees to find a pixel would be doing
 * money arithmetic, and the only figures here are plot coordinates.
 *
 * The curve is one image to a screen reader, labelled with the same caption
 * sighted readers get, because the numbers it draws are all above it in words.
 */

const TOP = 16;
const BOTTOM = 304;
const WIDTH = 1000;

function y(value: number): number {
  return BOTTOM - (value / 1000) * (BOTTOM - TOP);
}

export function EquityCurveFigure({ curve }: { curve: EquityCurve }) {
  const points = curve.points;
  if (points.length < 2) return null;

  const path = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x} ${y(p.y)}`).join(' ');
  const from = points[Math.min(curve.deepestFallFrom, points.length - 1)];
  const to = points[Math.min(curve.deepestFallTo, points.length - 1)];

  return (
    <figure className="m-0">
      <svg
        role="img"
        aria-label={curve.caption}
        viewBox={`0 0 ${WIDTH} 320`}
        preserveAspectRatio="none"
        className="border-line rounded-section bg-high h-32 w-full border"
      >
        {from === undefined || to === undefined ? null : (
          <rect
            x={from.x}
            y={TOP}
            width={Math.max(to.x - from.x, 4)}
            height={BOTTOM - TOP}
            fill="var(--color-risk-band)"
          />
        )}
        <path d={path} fill="none" stroke="currentColor" strokeWidth="4" className="text-fg-2" />
      </svg>
      <figcaption className="text-fg-3 mt-1.5 text-[13px]">{curve.caption}</figcaption>
    </figure>
  );
}
