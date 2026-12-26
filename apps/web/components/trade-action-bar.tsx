'use client';

import { useEffect, useState, type ReactNode, type RefObject } from 'react';

import { useFixedTabBarHeight } from '@/lib/use-tab-bar-height';

/**
 * True while the element is on screen. Used to hide the phone action bar once
 * the real control it points at is in view, so the same button is never drawn
 * twice at once.
 */
export function useInView(target: RefObject<Element | null>): boolean {
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const element = target.current;
    if (element === null || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting), {
      threshold: 0.6,
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [target]);
  return inView;
}

/** The same, for an element found by id once it is on the page. */
export function useInViewById(id: string, rebind: unknown): boolean {
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const element = document.getElementById(id);
    if (element === null || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting), {
      threshold: 0.3,
    });
    observer.observe(element);
    // Leaving resets it, so an element that has gone is never still "in view".
    return () => {
      observer.disconnect();
      setInView(false);
    };
  }, [id, rebind]);
  return inView;
}

/**
 * A bar pinned above the phone tab bar that carries the rupee risk and the one
 * primary action of the screen, so neither is two screens down (Review on the
 * ticket, the way to the slide on the card). Phones only: on a wider screen the
 * whole screen is in view and the bar is not drawn. It only reflects figures the
 * screen already shows; it computes nothing.
 */
export function TradeActionBar({
  hidden = false,
  label,
  figure,
  action,
}: {
  hidden?: boolean;
  /** What the figure is, e.g. "Most you can lose". */
  label: ReactNode;
  /** The rupee figure itself. */
  figure: ReactNode;
  /** The one primary action. */
  action: ReactNode;
}) {
  const tabBar = useFixedTabBarHeight();
  // Only on a phone, where the tab bar is fixed to the bottom.
  if (tabBar === null || hidden) return null;
  return (
    <div
      data-testid="trade-action-bar"
      role="region"
      aria-label="Your next step"
      style={{ bottom: tabBar }}
      className="border-line-strong bg-raised shadow-lift fixed inset-x-0 z-20 flex items-center gap-3 border-t px-4 py-2.5"
    >
      <div className="min-w-0 flex-1">
        <p className="text-fg-3 truncate text-[11px] font-semibold uppercase tracking-[0.06em]">
          {label}
        </p>
        <p className="money text-[20px] leading-tight">{figure}</p>
      </div>
      {action}
    </div>
  );
}
