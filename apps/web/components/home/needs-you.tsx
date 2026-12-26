'use client';

import Link from 'next/link';
import { useState } from 'react';

import { KisaFace } from '@/components/kisa';

/**
 * The one thing that needs him: the newest approval still waiting, from
 * `/v1/alerts`. The words are the alert's own title and line. "Show me" opens
 * the screen the alert names; nothing here approves anything, because home is
 * reachable from a push and a push may never approve (rule 15).
 *
 * "Later" hides it for this visit only; the alert stays in Alerts.
 */
export function NeedsYou({
  title,
  body,
  href,
}: {
  title: string;
  body: string;
  href: string | undefined;
}) {
  const [hidden, setHidden] = useState(false);
  if (hidden) return null;
  return (
    <section
      aria-label="Needs you"
      className="bg-warn-bg border-warn-line animate-rise mt-6 flex gap-3 rounded-[20px] border p-4"
    >
      <KisaFace size={28} mood="oh" className="shrink-0" />
      <div className="min-w-0">
        <p className="text-[15px]">
          <b>{title}</b> {body}
        </p>
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <Link
            href={href ?? '/activity?filter=needs_action'}
            className="bg-fg inline-flex min-h-11 items-center rounded-full px-4 text-sm font-semibold text-white"
          >
            Show me
          </Link>
          <button
            type="button"
            onClick={() => setHidden(true)}
            className="text-fg-2 hover:bg-hover inline-flex min-h-11 items-center rounded-full px-4 text-sm font-semibold"
          >
            Later
          </button>
        </div>
      </div>
    </section>
  );
}
