'use client';

import { useState, useSyncExternalStore, type ReactNode } from 'react';

import { KisaFace } from './kisa';

function subscribe(onChange: () => void): () => void {
  window.addEventListener('storage', onChange);
  return () => window.removeEventListener('storage', onChange);
}

/**
 * A standing explanation from Kisa, as the design's `.nudge`: her face, one
 * bold line, the reasons, and one button that puts it away for good on this
 * browser. Fixed words passed in by the screen; it carries no figure and
 * changes nothing.
 *
 * Shown on the server render and hidden once the browser says he already put
 * it away, so the first paint never depends on storage.
 */
export function KisaTip({
  id,
  title,
  reasons,
  ack,
  className = '',
}: {
  id: string;
  title: ReactNode;
  reasons: readonly string[];
  ack: string;
  className?: string;
}) {
  const key = `kisa-tip:${id}`;
  const [dismissed, setDismissed] = useState(false);
  // Storage is read as an external store: the server render (and a browser that
  // blocks storage) shows the tip; a browser where he put it away hides it.
  const stored = useSyncExternalStore(
    subscribe,
    () => {
      try {
        return window.localStorage.getItem(key) !== null;
      } catch {
        return false;
      }
    },
    () => false,
  );
  if (dismissed || stored) return null;
  return (
    <section
      id={`tip-${id}`}
      aria-label="A note from Kisa"
      className={`rounded-kisa border-nudge-line bg-raised flex items-start gap-3 border bg-[linear-gradient(180deg,#fff,#f4fbf7)] px-4 py-3.5 text-sm shadow-[0_6px_20px_rgba(31,191,106,0.08)] ${className}`}
    >
      <KisaFace size={28} className="mt-0.5 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="text-fg">{title}</p>
        <ul className="text-fg-2 mt-1.5 list-disc pl-5 text-[13px]">
          {reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
        <button
          type="button"
          onClick={() => {
            setDismissed(true);
            try {
              window.localStorage.setItem(key, new Date().toISOString());
            } catch {
              // Storage blocked: it is hidden for this visit only.
            }
          }}
          className="bg-fg mt-2.5 min-h-11 rounded-full px-4 text-[13px] font-semibold text-white"
        >
          {ack}
        </button>
      </div>
    </section>
  );
}
