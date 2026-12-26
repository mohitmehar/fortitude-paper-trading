/**
 * Where Kisa's orb, spotlight and speech bubble go. Pure functions of a target
 * rectangle and the viewport, ported from docs/design/kisa/kisa.js, so the
 * rules can be tested without a browser:
 *
 * - Docked on a wide screen, the orb sits in the bottom-right corner.
 * - Docked on a phone, it is smaller and sits **inside** the bottom tab bar's
 *   row, at its right end, as a sixth slot (the bar pads itself by
 *   `TAB_BAR_ORB_SLOT`). It never floats over the page, so it cannot cover a
 *   sticky action button or a figure. Without a measured bar it sits where the
 *   bar's row would be.
 * - Pointing, it sits just outside the target's top-right corner; if there is
 *   no room either side (phones) it perches above the target's right edge, or
 *   below it - never on top of it.
 * - The bubble never covers the target: below it, or above it when there is no
 *   room below, aligned to its left edge.
 */

export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
}

export interface Viewport {
  width: number;
  height: number;
}

export interface Point {
  x: number;
  y: number;
}

/** The orb's size on a wide screen, in px. */
export const ORB = 64;
/** The orb's size on a phone, in px: it fits inside the tab bar. */
export const ORB_PHONE = 44;
/** Phones get a bottom tab bar at this width and below (matches the shell). */
export const PHONE_MAX = 760;
/** The tab bar's height when it cannot be measured, so the orb clears it. */
const TAB_BAR = 64;
/** The tab bar's top padding: the orb's row starts this far below its top edge. */
const TAB_BAR_PAD_TOP = 6;
const EDGE = 12;
const DOCK_GAP = 20;
const DOCK_PHONE_GAP = 12;
/**
 * Room the phone tab bar keeps at its right end for the docked orb, in px
 * (orb + the gap at its right + 4 between it and the last tab). The shell pads
 * the bar by this much.
 */
export const TAB_BAR_ORB_SLOT = ORB_PHONE + DOCK_PHONE_GAP + 4;
/** The sticky header (and STOP in it) is this tall; a bubble stays below it. */
const TOP_CLEAR = 64;
const SPOT_PAD = 10;

export function isPhone(vp: Viewport): boolean {
  return vp.width <= PHONE_MAX;
}

/** How big the orb is drawn at this width. */
export function orbSize(vp: Viewport): number {
  return isPhone(vp) ? ORB_PHONE : ORB;
}

export function bubbleWidth(vp: Viewport): number {
  return Math.min(340, vp.width - 32);
}

/**
 * The corner Kisa rests in. `tabBar` is the phone tab bar's rectangle when it
 * is on screen: the orb then rests just above it, at the right.
 */
export function dockPoint(vp: Viewport, tabBar?: Box | null): Point {
  if (!isPhone(vp)) return { x: vp.width - ORB - DOCK_GAP, y: vp.height - ORB - DOCK_GAP };
  // On a phone she is the sixth slot of the tab bar: inside its row, at the
  // right, where the shell keeps TAB_BAR_ORB_SLOT of room. So she never floats
  // over the page (a sticky Review button, a money figure, "Details").
  const x = vp.width - ORB_PHONE - DOCK_PHONE_GAP;
  const barTop = tabBar && tabBar.height > 0 ? tabBar.top : vp.height - TAB_BAR;
  return { x, y: barTop + TAB_BAR_PAD_TOP };
}

export function orbBeside(r: Box, vp: Viewport): Point {
  const size = orbSize(vp);
  let x = r.right + 14;
  let y = r.top - 18;
  const roomRight = x + size <= vp.width - EDGE;
  const roomLeft = r.left - size - 14 >= EDGE;
  if (!roomRight && roomLeft) x = r.left - size - 14;
  if (!roomRight && !roomLeft) {
    x = Math.min(vp.width - size - EDGE, Math.max(EDGE, r.right - size));
    y = r.top - size - 16 >= EDGE ? r.top - size - 16 : r.bottom + 16;
  }
  y = Math.max(EDGE, Math.min(y, vp.height - size - EDGE));
  return { x, y };
}

export function spotRect(r: Box): { left: number; top: number; width: number; height: number } {
  return {
    left: r.left - SPOT_PAD,
    top: r.top - SPOT_PAD,
    width: r.width + SPOT_PAD * 2,
    height: r.height + SPOT_PAD * 2,
  };
}

/** The bubble beside a target: below it, else above it. `h` is its height. */
export function bubbleNearTarget(r: Box, h: number, vp: Viewport): Point {
  const w = bubbleWidth(vp);
  const x = Math.max(EDGE, Math.min(r.left, vp.width - w - EDGE));
  const below = r.bottom + 22;
  if (below + h < vp.height - EDGE) return { x, y: below };
  const above = r.top - h - 22;
  if (above >= TOP_CLEAR) return { x, y: above };
  // A target as tall as the screen leaves no room either side. Rest at the
  // bottom, above the tab bar on a phone, rather than on the header, which
  // holds STOP: covering part of a big target is better than covering STOP.
  const floor = isPhone(vp) ? TAB_BAR + EDGE : EDGE;
  return { x, y: Math.max(TOP_CLEAR, vp.height - h - floor) };
}

/**
 * The bubble beside the orb: to its left if it fits, else to its right, and on
 * a screen too narrow for either, stacked above it.
 */
export function bubbleNearOrb(orb: Point, h: number, vp: Viewport): Point {
  const size = orbSize(vp);
  const w = bubbleWidth(vp);
  const left = orb.x - w - 14;
  const right = orb.x + size + 14;
  if (left >= EDGE || right + w <= vp.width - EDGE) {
    const x = left >= EDGE ? left : right;
    // Bottom-aligned with the orb, so on a phone it never sits on the tab bar.
    const y = Math.max(EDGE, Math.min(orb.y + size - h, vp.height - h - EDGE));
    return { x, y };
  }
  const x = Math.max(EDGE, vp.width - w - EDGE);
  return { x, y: Math.max(EDGE, orb.y - h - 12) };
}
