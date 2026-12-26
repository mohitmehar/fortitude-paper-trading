import { describe, expect, it } from 'vitest';

import {
  ORB,
  ORB_PHONE,
  TAB_BAR_ORB_SLOT,
  bubbleNearOrb,
  bubbleNearTarget,
  bubbleWidth,
  dockPoint,
  orbBeside,
  orbSize,
  type Box,
} from '../components/kisa/placement';

/** Kisa's placement rules: the bubble never covers what she points at. */

const box = (left: number, top: number, width: number, height: number): Box => ({
  left,
  top,
  width,
  height,
  right: left + width,
  bottom: top + height,
});

const overlaps = (a: Box, b: Box) =>
  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

const desktop = { width: 1440, height: 900 };
const phone = { width: 390, height: 844 };
/** The phone tab bar as the shell draws it: 57px tall, plus a 34px home-indicator inset. */
const tabBar = box(0, phone.height - 91, phone.width, 91);

describe('docked', () => {
  it('sits in the bottom-right corner on a wide screen', () => {
    const d = dockPoint(desktop);
    expect(d.x + ORB).toBeLessThan(desktop.width);
    expect(d.y + ORB).toBeLessThan(desktop.height);
  });

  it('is smaller on a phone and sits inside the tab bar row, clear of the page', () => {
    expect(orbSize(phone)).toBe(ORB_PHONE);
    const p = dockPoint(phone, tabBar);
    const orb = box(p.x, p.y, ORB_PHONE, ORB_PHONE);
    // Inside the bar, never above its top edge: that is page, and a sticky
    // action button or a money figure may be there.
    expect(orb.top).toBeGreaterThanOrEqual(tabBar.top);
    expect(orb.bottom).toBeLessThanOrEqual(tabBar.bottom);
    expect(orb.right).toBeLessThanOrEqual(phone.width);
  });

  it('keeps the orb in the right-hand slot of the bar, so five tabs share the rest', () => {
    for (const w of [360, 390]) {
      const vp = { width: w, height: 740 };
      const p = dockPoint(vp, box(0, vp.height - 91, w, 91));
      expect(p.x).toBeGreaterThanOrEqual(w - TAB_BAR_ORB_SLOT);
      expect((w - TAB_BAR_ORB_SLOT) / 5).toBeGreaterThanOrEqual(56);
    }
  });

  it('sits in the bar row when the bar cannot be measured', () => {
    const p = dockPoint(phone);
    expect(p.y).toBeGreaterThan(phone.height - 64);
    expect(p.y + ORB_PHONE).toBeLessThanOrEqual(phone.height);
  });

  it('puts the bubble beside or above the orb, never on it, and on screen', () => {
    for (const [vp, o] of [
      [desktop, dockPoint(desktop)],
      [phone, dockPoint(phone, tabBar)],
    ] as const) {
      const size = orbSize(vp);
      const b = bubbleNearOrb(o, 120, vp);
      const orb = box(o.x, o.y, size, size);
      expect(overlaps(box(b.x, b.y, bubbleWidth(vp), 120), orb)).toBe(false);
      expect(b.x).toBeGreaterThanOrEqual(12);
      expect(b.x + bubbleWidth(vp)).toBeLessThanOrEqual(vp.width - 12);
    }
  });
});

describe('pointing', () => {
  it('never covers the target with the orb or the bubble', () => {
    const cases = [
      { vp: desktop, r: box(200, 300, 400, 120) },
      { vp: phone, r: box(16, 200, 358, 140) }, // full width: no room either side
      { vp: phone, r: box(16, 700, 358, 100) }, // near the bottom: bubble goes above
    ];
    for (const { vp, r } of cases) {
      const o = orbBeside(r, vp);
      const size = orbSize(vp);
      expect(overlaps(box(o.x, o.y, size, size), r)).toBe(false);
      const b = bubbleNearTarget(r, 110, vp);
      expect(overlaps(box(b.x, b.y, bubbleWidth(vp), 110), r)).toBe(false);
      expect(b.y).toBeGreaterThanOrEqual(12);
    }
  });

  it('keeps clear of the header (and STOP) when the target is as tall as the screen', () => {
    for (const vp of [desktop, phone]) {
      const tall = box(16, 70, vp.width - 32, vp.height * 1.5);
      const b = bubbleNearTarget(tall, 190, vp);
      expect(b.y).toBeGreaterThanOrEqual(64);
      expect(b.y + 190).toBeLessThanOrEqual(vp.height);
    }
  });
});
