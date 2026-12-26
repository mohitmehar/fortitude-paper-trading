'use client';

import { useEffect, useState } from 'react';

/**
 * The height of the shell's tab bar while it is fixed to the bottom of a
 * phone screen (safe area included, since it is measured), or null when it is
 * not fixed. Anything that sits on top of it on a phone, the chart's bottom
 * sheet and the trade screens' action bar, sits exactly on top of it, whatever
 * its height.
 */
export function useFixedTabBarHeight(): number | null {
  const [height, setHeight] = useState<number | null>(null);
  useEffect(() => {
    const nav = document.querySelector<HTMLElement>('nav[aria-label="Main"]');
    if (nav === null) return;
    const measure = () => {
      const fixed = getComputedStyle(nav).position === 'fixed';
      setHeight(fixed ? Math.ceil(window.innerHeight - nav.getBoundingClientRect().top) : null);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(nav);
    window.addEventListener('resize', measure);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, []);
  return height;
}
