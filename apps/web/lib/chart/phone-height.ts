/**
 * How tall the chart may be on a phone so its bottom edge, and so the stop
 * line and its pill, sits above the collapsed trade sheet instead of under it.
 *
 * The sheet is fixed above the tab bar, so the chart's bottom must end at
 * `viewport - tabBar - sheet`. `chartTop` is the chart's top edge measured from
 * the top of the page (not the window), because the sheet covers the same part
 * of the screen however far the page is scrolled: this is the height at which
 * the whole chart is clear of it when the page is at the top, and a chart that
 * is scrolled up is clear of it a fortiori.
 */

/** The collapsed sheet's handle row (`min-h-14`) plus its top border and shadow. */
export const SHEET_COLLAPSED_PX = 60;
export const PHONE_CHART_MIN = 240;
export const PHONE_CHART_MAX = 420;

export function phoneChartHeight(input: {
  viewportHeight: number;
  chartTop: number;
  tabBar: number;
}): number {
  const room = input.viewportHeight - input.tabBar - SHEET_COLLAPSED_PX - input.chartTop;
  return Math.max(PHONE_CHART_MIN, Math.min(PHONE_CHART_MAX, Math.floor(room)));
}
