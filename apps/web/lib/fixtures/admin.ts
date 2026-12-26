/**
 * The bake-off readout (S34), served by `app/api/v1/admin/bakeoff`.
 *
 * Nothing here is a real trader. The names are placeholders and the email
 * addresses are `example.com`, which is reserved for exactly this.
 *
 * There is no field for a stored model output anywhere in this file, because
 * nothing on these screens may read one (Z1, rule 3).
 */

import type { BakeoffResponse } from '../wire/admin';

/**
 * Only the bake-off is left here.
 *
 * S33's health and AI-cost figures were in this file; they come from
 * `GET /v1/admin/health` and `GET /v1/admin/ai-cost` now, and the stand-ins for
 * those routes are `lib/server/wire/admin.ts` in the api's own shape.
 *
 * **S34 is still a fixture.** `GET /v1/admin/bakeoff` is real, and its shape is
 * a long way from this one - `build_bakeoff` sends `rows[{mode, cells, bars,
 * failed_bars, flagged, hours_note}]` keyed by starting point, one `warning`
 * rather than a list, and no per-mode label, no `signals` array and no list of
 * starting points. Every cell on that screen is a bake-off decision, and
 * reshaping it by guesswork would be worse than reshaping it late, so it is
 * filed in `docs/schema-requests/module-4.md` section 11 instead.
 */

export function bakeoff(from: string, to: string): BakeoffResponse {
  const startingPoints = [
    { id: 'charts', label: 'Charts' },
    { id: 'news', label: 'News' },
    { id: 'research', label: 'Research' },
    { id: 'link', label: 'A link' },
    { id: 'strategy', label: 'A strategy' },
    { id: 'all', label: 'All' },
  ];

  return {
    from,
    to,
    startingPoints,
    flagNote:
      'A flag is information in the beta: nothing is dropped on it. It marks a mode that failed two bars, or had a safety incident.',
    warnings: ['12 events arrived without a starting point. They are counted under "unknown".'],
    rows: [
      {
        mode: 'manual',
        label: 'The simple ticket',
        fixHours: 3,
        byStartingPoint: {
          charts: '71%',
          news: 'n<3',
          research: 'n<3',
          link: 'n<3',
          strategy: '—',
          all: '68%',
        },
        signals: [
          {
            id: 'repeat_use',
            label: 'Came back in both weeks',
            value: '6 of 10',
            passes: true,
            bar: '4+ of 10',
          },
          {
            id: 'completion',
            label: 'Finished what they started',
            value: '68%',
            passes: true,
            bar: '60%+',
          },
          {
            id: 'clarity',
            label: 'Understood what would happen',
            value: '4.3',
            passes: true,
            bar: '4+',
          },
          {
            id: 'missed_approvals',
            label: 'Cards that expired',
            value: '8%',
            passes: true,
            bar: 'Under 30%',
          },
          { id: 'safety', label: 'Safety incidents', value: '0', passes: true, bar: 'Zero' },
          { id: 'cost', label: 'AI cost a week', value: '₹41', passes: true, bar: 'Under ₹100' },
        ],
      },
      {
        mode: 'chart',
        label: 'Trading from the chart',
        fixHours: 5,
        byStartingPoint: {
          charts: '64%',
          news: 'n<3',
          research: 'n<3',
          link: 'n<3',
          strategy: '—',
          all: '64%',
        },
        signals: [
          {
            id: 'repeat_use',
            label: 'Came back in both weeks',
            value: '5 of 10',
            passes: true,
            bar: '4+ of 10',
          },
          {
            id: 'completion',
            label: 'Finished what they started',
            value: '64%',
            passes: true,
            bar: '60%+',
          },
          {
            id: 'clarity',
            label: 'Understood what would happen',
            value: '3.8',
            passes: false,
            bar: '4+',
          },
          {
            id: 'missed_approvals',
            label: 'Cards that expired',
            value: '11%',
            passes: true,
            bar: 'Under 30%',
          },
          { id: 'safety', label: 'Safety incidents', value: '0', passes: true, bar: 'Zero' },
          { id: 'cost', label: 'AI cost a week', value: '₹38', passes: true, bar: 'Under ₹100' },
        ],
      },
      {
        mode: 'rules',
        label: 'Rules in his own words',
        fixHours: null,
        byStartingPoint: {
          charts: 'n<3',
          news: 'n<3',
          research: '58%',
          link: 'n<3',
          strategy: '—',
          all: '52%',
        },
        signals: [
          {
            id: 'repeat_use',
            label: 'Came back in both weeks',
            value: '4 of 10',
            passes: true,
            bar: '4+ of 10',
          },
          {
            id: 'completion',
            label: 'Finished what they started',
            value: '52%',
            passes: false,
            bar: '60%+',
          },
          {
            id: 'clarity',
            label: 'Understood what would happen',
            value: '3.6',
            passes: false,
            bar: '4+',
          },
          {
            id: 'missed_approvals',
            label: 'Cards that expired',
            value: '34%',
            passes: false,
            bar: 'Under 30%',
          },
          { id: 'safety', label: 'Safety incidents', value: '0', passes: true, bar: 'Zero' },
          {
            id: 'cost',
            label: 'AI cost a week',
            value: 'Hours to fix: not entered',
            passes: null,
            bar: 'Under ₹100; under 8 h',
          },
        ],
        flag: 'Failed three bars: completion, clarity and missed cards.',
      },
      {
        mode: 'agent',
        label: 'The thesis agent',
        fixHours: 7,
        byStartingPoint: {
          charts: 'n<3',
          news: '61%',
          research: 'n<3',
          link: 'n<3',
          strategy: '—',
          all: '61%',
        },
        signals: [
          {
            id: 'repeat_use',
            label: 'Came back in both weeks',
            value: '3 of 10',
            passes: false,
            bar: '4+ of 10',
          },
          {
            id: 'completion',
            label: 'Finished what they started',
            value: '61%',
            passes: true,
            bar: '60%+',
          },
          {
            id: 'clarity',
            label: 'Understood what would happen',
            value: '4.1',
            passes: true,
            bar: '4+',
          },
          {
            id: 'missed_approvals',
            label: 'Cards that expired',
            value: '27%',
            passes: true,
            bar: 'Under 30%',
          },
          { id: 'safety', label: 'Safety incidents', value: '0', passes: true, bar: 'Zero' },
          { id: 'cost', label: 'AI cost a week', value: '₹92', passes: true, bar: 'Under ₹100' },
        ],
      },
      {
        mode: 'strategy',
        label: 'A strategy from the menu',
        fixHours: 2,
        byStartingPoint: {
          charts: 'n<3',
          news: 'n<3',
          research: 'n<3',
          link: 'n<3',
          strategy: '79%',
          all: '79%',
        },
        signals: [
          {
            id: 'repeat_use',
            label: 'Came back in both weeks',
            value: '7 of 10',
            passes: true,
            bar: '4+ of 10',
          },
          {
            id: 'completion',
            label: 'Finished what they started',
            value: '79%',
            passes: true,
            bar: '60%+',
          },
          {
            id: 'clarity',
            label: 'Understood what would happen',
            value: '4.4',
            passes: true,
            bar: '4+',
          },
          {
            id: 'missed_approvals',
            label: 'Cards that expired',
            value: '19%',
            passes: true,
            bar: 'Under 30%',
          },
          { id: 'safety', label: 'Safety incidents', value: '0', passes: true, bar: 'Zero' },
          { id: 'cost', label: 'AI cost a week', value: '₹22', passes: true, bar: 'Under ₹100' },
        ],
      },
    ],
  };
}

/** Z3: the default range is 24 Nov to 7 Dec (Assumption). */
export const BAKEOFF_DEFAULT_FROM = '2026-11-24';
export const BAKEOFF_DEFAULT_TO = '2026-12-07';
