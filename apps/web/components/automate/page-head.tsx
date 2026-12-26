import Link from 'next/link';
import type { ReactNode } from 'react';

import { Pill } from '@fortitude/ui';

/**
 * The Automate screens' heading: a crumb trail, the h1, a one-line lead, and
 * on the right the paper reminder and whatever the screen adds (its tour chip).
 */
export function PageHead({
  crumbs = [],
  eyebrow,
  title,
  children,
  aside,
  current,
  below,
}: {
  crumbs?: { href: string; label: string }[];
  /** The last crumb, this page; defaults to the title. */
  current?: string;
  /** Under the lead, inside the heading block: status chips. */
  below?: ReactNode;
  eyebrow?: string;
  title: string;
  children?: ReactNode;
  aside?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0 max-w-2xl">
        {crumbs.length === 0 ? null : (
          <nav aria-label="Breadcrumb" className="text-fg-3 mb-1.5 text-[13px]">
            {crumbs.map((crumb) => (
              <span key={crumb.href}>
                <Link href={crumb.href} className="text-fg-2 hover:text-fg">
                  {crumb.label}
                </Link>
                <span aria-hidden="true"> › </span>
              </span>
            ))}
            <span aria-current="page">{current ?? title}</span>
          </nav>
        )}
        {eyebrow === undefined ? null : (
          <p className="text-fg-3 mb-1 text-xs font-semibold uppercase tracking-[0.08em]">
            {eyebrow}
          </p>
        )}
        <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">{title}</h1>
        {children ? <p className="text-fg-2 mt-2 text-[15px]">{children}</p> : null}
        {below === undefined ? null : <div className="mt-2.5 flex flex-wrap gap-2">{below}</div>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone="neutral">Paper · not real money</Pill>
        {aside}
      </div>
    </div>
  );
}
