'use client';

import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useId, useMemo, useRef, useState } from 'react';

import { cn } from '@fortitude/ui';

import { searchCommands, type CommandTarget } from '@/lib/command-match';

/**
 * The command bar: a search button in the top bar that opens a real search
 * box with a list of places under it. `/` opens it from anywhere that is not
 * already a text field, and Ctrl+K (Cmd+K on a Mac) opens it from anywhere at
 * all; Escape or a click outside closes it.
 *
 * Typing lists the screens and charts the words could mean, best first, found
 * by code in `lib/command-match.ts` with no model call. Up and Down move along
 * the list, Enter opens the highlighted one, and a tap opens any of them. An
 * empty box lists the places most used; words that match nothing say so in a
 * sentence. It only navigates; nothing typed here can place or change an
 * order.
 *
 * The panel is positioned against the nearest positioned ancestor (the top
 * bar), so it drops below the bar on every width without leaving the screen.
 */
const OPEN_EVENT = 'fortitude:command-bar';

/** Open the command bar from elsewhere (the "you" menu on a small phone). */
export function openCommandBar(): void {
  window.dispatchEvent(new Event(OPEN_EVENT));
}

function isTextField(t: EventTarget | null): boolean {
  return (
    t instanceof HTMLElement &&
    (t.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName))
  );
}

export function CommandBar({ toggleClassName }: { toggleClassName?: string } = {}) {
  const input = useRef<HTMLInputElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const router = useRouter();
  const pathname = usePathname();
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const results = useMemo(() => searchCommands(query), [query]);
  const typed = query.trim();
  // A new screen closes it (state adjusted while rendering, not in an effect).
  const [shownFor, setShownFor] = useState(pathname);
  if (shownFor !== pathname) {
    setShownFor(pathname);
    setOpen(false);
  }

  function close() {
    setOpen(false);
    setQuery('');
    setActive(0);
  }

  function go(target: CommandTarget | undefined) {
    if (target === undefined) return;
    close();
    router.push(target.href);
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        return;
      }
      // Ctrl+K / Cmd+K opens it from anywhere, even inside a text field.
      if (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey) {
        e.preventDefault();
        setOpen(true);
        input.current?.focus();
        input.current?.select();
        return;
      }
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return;
      if (isTextField(e.target)) return;
      e.preventDefault();
      setOpen(true);
      // Focus now as well as after the render: the input is in the DOM while
      // closed, so a fast typist's next key lands in it.
      input.current?.focus();
    };
    const onOpen = () => setOpen(true);
    window.addEventListener('keydown', onKey);
    window.addEventListener(OPEN_EVENT, onOpen);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener(OPEN_EVENT, onOpen);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    input.current?.focus();
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (panel.current?.contains(t) || toggle.current?.contains(t)) return;
      setOpen(false);
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [open]);

  const activeIndex = Math.min(active, Math.max(results.length - 1, 0));
  const optionId = (i: number) => `${listId}-opt-${i}`;

  return (
    <>
      <button
        ref={toggle}
        type="button"
        aria-label="Search: go to an instrument or a screen"
        aria-expanded={open}
        aria-controls="command-panel"
        aria-keyshortcuts="/ Control+K Meta+K"
        onClick={() => setOpen((o) => !o)}
        className={cn(
          'border-line-strong bg-raised text-fg-2 hover:text-fg inline-flex size-11 shrink-0 items-center justify-center rounded-full border',
          toggleClassName,
        )}
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          width="17"
          height="17"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
        >
          <circle cx="11" cy="11" r="7" />
          <path d="m20 20-3.5-3.5" />
        </svg>
      </button>

      <div
        ref={panel}
        id="command-panel"
        hidden={!open}
        className="absolute inset-x-4 top-full z-40 mx-auto mt-1 max-w-[480px]"
      >
        <form
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            go(results[activeIndex]);
          }}
          className="border-line-strong bg-raised shadow-lift focus-within:border-link focus-within:ring-info-bg relative flex items-center gap-3 rounded-full border py-1.5 pl-[18px] pr-2 focus-within:ring-4"
        >
          <label htmlFor="command-bar" className="sr-only">
            Go to an instrument or a screen
          </label>
          <input
            ref={input}
            id="command-bar"
            type="search"
            role="combobox"
            aria-expanded={open}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={results.length > 0 ? optionId(activeIndex) : undefined}
            autoComplete="off"
            placeholder="Go to gold, positions, stop…"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={(e) => {
              if (results.length === 0) return;
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setActive((activeIndex + 1) % results.length);
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setActive((activeIndex - 1 + results.length) % results.length);
              }
            }}
            className="text-fg placeholder:text-fg-3 min-h-11 min-w-0 flex-1 bg-transparent text-base outline-none focus-visible:outline-none"
          />
          <kbd
            aria-hidden="true"
            className="num border-line-faint text-fg-3 pointer-events-none rounded-md border px-1.5 py-0.5 text-xs"
          >
            /
          </kbd>
        </form>

        <div className="border-line-strong bg-raised shadow-lift mt-2 overflow-hidden rounded-2xl border">
          {results.length > 0 ? (
            <>
              <p className="text-fg-3 px-4 pb-1 pt-2.5 text-xs font-semibold uppercase tracking-[0.08em]">
                {typed === '' ? 'Places you might want' : 'Go to'}
              </p>
              <ul id={listId} role="listbox" aria-label="Places" className="pb-1.5">
                {results.map((r, i) => (
                  <li
                    key={`${r.href}|${r.label}`}
                    id={optionId(i)}
                    role="option"
                    aria-selected={i === activeIndex}
                    onMouseEnter={() => setActive(i)}
                    onClick={() => go(r)}
                    className={cn(
                      'text-fg flex min-h-11 cursor-pointer items-center px-4 text-sm',
                      i === activeIndex ? 'bg-hover font-medium' : null,
                    )}
                  >
                    {r.label}
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p
              id={listId}
              role="status"
              aria-live="polite"
              className="text-fg-2 px-4 py-3 text-[13px]"
            >
              Nothing matches &ldquo;{typed}&rdquo;. Try an instrument or a screen, like gold,
              positions, news or limits.
            </p>
          )}
        </div>
      </div>
    </>
  );
}
