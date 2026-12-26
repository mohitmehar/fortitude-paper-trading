'use client';

import { usePathname } from 'next/navigation';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';

import { cn } from '@fortitude/ui';

import { screenInstrument } from '@/lib/chat-trade';

import { ChatTrade } from './chat-trade';
import { KisaFace } from './face';
import {
  bubbleNearOrb,
  bubbleNearTarget,
  dockPoint,
  orbBeside,
  spotRect,
  type Point,
  type Viewport,
} from './placement';

/**
 * Kisa, the companion: a React port of docs/design/kisa/kisa.js.
 *
 * One orb docked in the corner. `point()` flies it to an element, dims the
 * page around that element and speaks in a bubble that never covers it;
 * `tour()` is a sequence of those. Nothing here runs on its own: a screen
 * calls these, and passes every word Kisa says. Kisa explains and points; she
 * has no way to place, change or approve anything, and the copy a screen
 * passes must not claim she does.
 *
 * Motion honours `prefers-reduced-motion`: the orb jumps instead of flying,
 * the scroll is instant, and the global CSS turns the bob and ping off.
 */

/** A CSS selector, an element, or a ref to one. */
export type KisaTarget = string | HTMLElement | RefObject<HTMLElement | null> | null | undefined;

export interface KisaSayOptions {
  /** The primary button. Without `onYes` it just closes the bubble. */
  yes?: string;
  /** The secondary button. Without `onNo` it sends Kisa back to her corner. */
  no?: string;
  /** "2 of 4", shown small beside the buttons. */
  step?: string;
  onYes?: () => void;
  onNo?: () => void;
  mood?: 'smile' | 'oh';
}

export interface KisaPointOptions extends KisaSayOptions {
  /** Fly there and speak, but don't dim the page. */
  noSpot?: boolean;
}

export interface KisaTourStep {
  /** What to point at. Leave empty for a step said from wherever Kisa is. */
  el?: KisaTarget;
  text: ReactNode;
  /** The primary button's label; "Next", or "Done" on the last step. */
  yes?: string;
  noSpot?: boolean;
  /** Runs when he presses the primary button on this step. */
  then?: () => void;
}

export interface KisaApi {
  say: (text: ReactNode, opts?: KisaSayOptions) => void;
  point: (target: KisaTarget, text: ReactNode, opts?: KisaPointOptions) => void;
  /** Back to the corner: spotlight off, bubble closed, any tour ended. */
  dock: () => void;
  /** Close the bubble; Kisa stays where she is. */
  quiet: () => void;
  /**
   * A guided sequence. Steps whose element is not on the page are skipped, so
   * a tour written for a full screen still works on an empty one.
   */
  tour: (steps: readonly KisaTourStep[]) => void;
  /** Used by `useFirstVisitTour`: the screen's tour, for the orb and the chip. */
  registerTour: (key: string, steps: () => readonly KisaTourStep[]) => () => void;
  /** The tour the current screen registered, if any. */
  screenTour: { key: string; steps: () => readonly KisaTourStep[] } | null;
  /** Open the chat (the orb's sheet on a phone, a side panel on a desktop). */
  openChat: () => void;
}

const noop = () => undefined;

/** Outside a provider every call is a no-op, so a screen never crashes for want of Kisa. */
const NOOP_API: KisaApi = {
  say: noop,
  point: noop,
  dock: noop,
  quiet: noop,
  tour: noop,
  registerTour: () => noop,
  screenTour: null,
  openChat: noop,
};

const KisaContext = createContext<KisaApi>(NOOP_API);

export function useKisa(): KisaApi {
  return useContext(KisaContext);
}

function resolve(target: KisaTarget): HTMLElement | null {
  if (!target) return null;
  if (typeof target === 'string') {
    try {
      return document.querySelector<HTMLElement>(target);
    } catch {
      return null;
    }
  }
  if (target instanceof HTMLElement) return target;
  return target.current ?? null;
}

/** Present, laid out and not hidden: something worth pointing at. */
function visible(el: HTMLElement | null): el is HTMLElement {
  if (!el || !el.isConnected) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 || r.height > 0;
}

function reducedMotion(): boolean {
  return (
    typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

interface Bubble {
  id: number;
  text: ReactNode;
  opts: KisaPointOptions;
}

interface Geometry {
  orb: Point;
  spot: { left: number; top: number; width: number; height: number } | null;
  bubble: Point | null;
}

const DEFAULT_HINT =
  'I’m Kisa. I explain what’s on your screen and point at the parts that matter. I never place a trade for you.';

export interface KisaProviderProps {
  children: ReactNode;
  /** Draw the orb in the corner. Off where a screen has its own Kisa (onboarding). */
  orb?: boolean;
}

export function KisaProvider({ children, orb = true }: KisaProviderProps) {
  const pathname = usePathname();
  const target = useRef<HTMLElement | null>(null);
  const spotOn = useRef(false);
  const timers = useRef<number[]>([]);
  const bubbleEl = useRef<HTMLDivElement>(null);
  const yesEl = useRef<HTMLButtonElement>(null);
  const seq = useRef(0);

  const [geo, setGeo] = useState<Geometry | null>(null);
  const [bubble, setBubble] = useState<Bubble | null>(null);
  const [shown, setShown] = useState(false);
  const [screenTour, setScreenTour] = useState<KisaApi['screenTour']>(null);
  // The chat stays mounted once opened, so its conversation survives closing it
  // and moving between screens; only his own words were ever sent up.
  const [chat, setChat] = useState<{ open: boolean; started: boolean; screen?: string }>({
    open: false,
    started: false,
  });
  const chatClose = useRef<HTMLButtonElement>(null);

  const later = useCallback((fn: () => void, ms: number) => {
    timers.current.push(window.setTimeout(fn, reducedMotion() ? 0 : ms));
  }, []);
  const clearTimers = useCallback(() => {
    for (const t of timers.current) window.clearTimeout(t);
    timers.current = [];
  }, []);

  /** Measure and place orb, spotlight and bubble from the current refs. */
  const layout = useCallback(() => {
    const vp: Viewport = { width: window.innerWidth, height: window.innerHeight };
    const el = visible(target.current) ? target.current : null;
    const h = bubbleEl.current?.offsetHeight ?? 0;
    if (el) {
      const r = el.getBoundingClientRect();
      setGeo({
        orb: orbBeside(r, vp),
        spot: spotOn.current ? spotRect(r) : null,
        bubble: bubbleNearTarget(r, h, vp),
      });
    } else {
      // On a phone the orb rests inside the tab bar, which keeps room for it.
      const bar = document.querySelector<HTMLElement>('[data-kisa-dock]');
      const at = dockPoint(vp, bar ? bar.getBoundingClientRect() : null);
      setGeo({ orb: at, spot: null, bubble: bubbleNearOrb(at, h, vp) });
    }
  }, []);

  const quiet = useCallback(() => {
    setShown(false);
    const mine = seq.current;
    later(() => {
      if (seq.current === mine) setBubble(null);
    }, 300);
  }, [later]);

  const say = useCallback(
    (text: ReactNode, opts: KisaSayOptions = {}) => {
      seq.current += 1;
      const id = seq.current;
      setShown(false);
      setBubble({ id, text, opts });
      later(() => {
        if (seq.current === id) setShown(true);
      }, 60);
    },
    [later],
  );

  const dock = useCallback(() => {
    clearTimers();
    target.current = null;
    spotOn.current = false;
    quiet();
    layout();
  }, [clearTimers, quiet, layout]);

  const point = useCallback(
    (to: KisaTarget, text: ReactNode, opts: KisaPointOptions = {}) => {
      const el = resolve(to);
      clearTimers();
      if (!visible(el)) {
        target.current = null;
        spotOn.current = false;
        layout();
        say(text, opts);
        return;
      }
      target.current = el;
      spotOn.current = false;
      setShown(false);
      el.scrollIntoView({ behavior: reducedMotion() ? 'auto' : 'smooth', block: 'center' });
      later(() => {
        spotOn.current = !opts.noSpot;
        layout();
        later(() => {
          layout();
          say(text, opts);
        }, 260);
      }, 180);
    },
    [clearTimers, later, layout, say],
  );

  const tour = useCallback(
    (steps: readonly KisaTourStep[]) => {
      // Only the steps that can be shown now: a missing element is skipped,
      // not pointed at the corner with words about something absent.
      const live = steps.filter(
        (s) => s.el === undefined || s.el === null || visible(resolve(s.el)),
      );
      const go = (i: number) => {
        const s = live[i];
        if (!s) return dock();
        const last = i === live.length - 1;
        point(s.el, s.text, {
          yes: s.yes ?? (last ? 'Done' : 'Next'),
          no: last ? undefined : 'Skip',
          step: live.length > 1 ? `${i + 1} of ${live.length}` : undefined,
          noSpot: s.noSpot,
          onYes: () => {
            s.then?.();
            if (last) dock();
            else go(i + 1);
          },
          onNo: dock,
        });
      };
      go(0);
    },
    [dock, point],
  );

  const registerTour = useCallback((key: string, steps: () => readonly KisaTourStep[]) => {
    setScreenTour({ key, steps });
    return () => setScreenTour((cur) => (cur?.key === key ? null : cur));
  }, []);

  // First placement, and follow the viewport and the target as the page moves.
  useEffect(() => {
    layout();
    let raf = 0;
    const follow = () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        layout();
      });
    };
    window.addEventListener('resize', follow);
    window.addEventListener('scroll', follow, { passive: true });
    return () => {
      window.removeEventListener('resize', follow);
      window.removeEventListener('scroll', follow);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [layout]);

  // The bubble's height is only known once it is drawn; place it then.
  useLayoutEffect(() => {
    if (bubble) layout();
  }, [bubble, shown, layout]);

  // A tour step takes the keyboard to its primary button.
  useEffect(() => {
    if (shown && bubble?.opts.step) yesEl.current?.focus({ preventScroll: true });
  }, [shown, bubble]);

  // A new screen: back to the corner, quietly, and the chat closes (a card's
  // "Review and slide" is a new screen).
  useEffect(() => {
    const t = window.setTimeout(() => {
      dock();
      setChat((c) => (c.open ? { ...c, open: false } : c));
    }, 0);
    return () => window.clearTimeout(t);
  }, [pathname, dock]);

  const openChat = useCallback(() => {
    dock();
    setChat({
      open: true,
      started: true,
      screen: screenInstrument(window.location.pathname, window.location.search),
    });
  }, [dock]);
  const closeChat = useCallback(() => setChat((c) => ({ ...c, open: false })), []);

  useEffect(() => {
    if (chat.open) chatClose.current?.focus({ preventScroll: true });
  }, [chat.open]);

  // Escape sends her home.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (chat.open) closeChat();
      else if (target.current || bubble) dock();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [bubble, dock, chat.open, closeChat]);

  useEffect(() => clearTimers, [clearTimers]);

  const api = useMemo<KisaApi>(
    () => ({ say, point, dock, quiet, tour, registerTour, screenTour, openChat }),
    [say, point, dock, quiet, tour, registerTour, screenTour, openChat],
  );

  const onOrb = () => {
    if (shown) return quiet();
    if (chat.open) return closeChat();
    // Everywhere but Chat trade itself, the orb opens the same chat.
    if (!pathname.startsWith('/trade/chat')) return openChat();
    if (screenTour) {
      say('Want a quick look around this screen?', {
        yes: 'Show me around',
        no: 'Not now',
        onYes: () => tour(screenTour.steps()),
      });
      return;
    }
    say(DEFAULT_HINT, { yes: 'Got it' });
  };

  const o = bubble?.opts;
  return (
    <KisaContext.Provider value={api}>
      {children}

      {/* Spotlight: a soft hole around the target. Never takes a click. */}
      <div
        aria-hidden="true"
        className={cn(
          'kisa-spot pointer-events-none fixed z-[80] rounded-[20px] transition-all duration-[320ms] ease-[var(--ease-kisa)]',
          geo?.spot ? 'opacity-100' : 'opacity-0',
        )}
        style={geo?.spot ?? { left: 0, top: 0, width: 0, height: 0 }}
      />

      {orb && geo ? (
        <button
          type="button"
          aria-label="Kisa, your guide"
          aria-expanded={pathname.startsWith('/trade/chat') ? undefined : chat.open}
          aria-haspopup={pathname.startsWith('/trade/chat') ? undefined : 'dialog'}
          onClick={onOrb}
          data-kisa-orb=""
          className={cn(
            'border-line-strong ease-kisa fixed z-[90] grid place-items-center rounded-full border bg-white transition-[left,top,transform] duration-[420ms] hover:scale-105',
            // Phones: smaller, so it fits inside the tab bar (placement.ts).
            'max-[47.5rem]:size-11 max-[47.5rem]:shadow-[0_4px_14px_rgba(31,191,106,0.3),0_0_0_4px_rgba(31,191,106,0.1)] size-16 shadow-[0_10px_30px_rgba(31,191,106,0.3),0_0_0_6px_rgba(31,191,106,0.1)]',
          )}
          style={{ left: geo.orb.x, top: geo.orb.y }}
        >
          <KisaFace size={50} mood={o?.mood} className="animate-bob max-[47.5rem]:size-[34px]" />
          <span
            aria-hidden="true"
            className="border-kisa animate-ping-soft pointer-events-none absolute -inset-1.5 rounded-full border-2 opacity-0"
          />
        </button>
      ) : null}

      {chat.started ? (
        <>
          {/* Phones: a dimmed page behind the sheet; a tap on it closes the sheet. */}
          <div
            aria-hidden="true"
            onClick={closeChat}
            className={cn(
              'min-[47.5625rem]:hidden fixed inset-0 z-[92] bg-black/30',
              chat.open ? 'block' : 'hidden',
            )}
          />
          <section
            role="dialog"
            aria-modal="false"
            aria-label="Chat with Kisa"
            hidden={!chat.open}
            data-kisa-chat=""
            className={cn(
              'bg-bg shadow-lift fixed z-[93] flex flex-col',
              // Phones: a bottom sheet. Desktop: a panel down the right side.
              'inset-x-0 bottom-0 h-[88dvh] rounded-t-[24px]',
              'min-[47.5625rem]:inset-x-auto min-[47.5625rem]:right-0 min-[47.5625rem]:top-0 min-[47.5625rem]:h-dvh min-[47.5625rem]:w-[440px] min-[47.5625rem]:rounded-none min-[47.5625rem]:border-l min-[47.5625rem]:border-line-strong',
            )}
          >
            <header className="border-line-strong flex items-center gap-2 border-b px-4 py-2">
              <KisaFace size={28} className="shrink-0" />
              <h2 className="flex-1 text-[15px] font-bold">Kisa</h2>
              {screenTour ? (
                <button
                  type="button"
                  onClick={() => {
                    closeChat();
                    tour(screenTour.steps());
                  }}
                  className="border-line-strong hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-3.5 text-[13px] font-semibold"
                >
                  Show me around
                </button>
              ) : null}
              <button
                ref={chatClose}
                type="button"
                onClick={closeChat}
                aria-label="Close the chat"
                className="hover:bg-hover grid size-11 place-items-center rounded-full text-lg"
              >
                <span aria-hidden="true">×</span>
              </button>
            </header>
            <ChatTrade compact screenInstrument={chat.screen} className="min-h-0 flex-1" />
          </section>
        </>
      ) : null}

      {bubble ? (
        <div
          ref={bubbleEl}
          role="status"
          aria-live="polite"
          data-kisa-bubble=""
          className={cn(
            // Always fully opaque: it appears and disappears by visibility and a
            // small lift, never by fading, so page text can never show through
            // it and mix with Kisa's words (a fade is a see-through bubble for
            // 300 ms on every step, and longer on a slow phone).
            'bg-fg shadow-lift fixed z-[91] w-[min(340px,calc(100vw-32px))] rounded-[18px] px-4 py-3.5 text-[14.5px] leading-normal text-white opacity-100',
            'transition-transform duration-200',
            shown ? 'visible translate-y-0' : 'pointer-events-none invisible translate-y-1.5',
          )}
          style={geo?.bubble ? { left: geo.bubble.x, top: geo.bubble.y } : { left: -9999, top: 0 }}
        >
          <p className="text-kisa-soft mb-1 text-[11px] font-bold uppercase tracking-[0.08em]">
            Kisa
          </p>
          <div>{bubble.text}</div>
          {o?.yes || o?.no || o?.step ? (
            <div className="mt-3 flex items-center gap-2">
              {o.yes ? (
                <button
                  ref={yesEl}
                  type="button"
                  onClick={() => (o.onYes ? o.onYes() : quiet())}
                  className="text-fg inline-flex min-h-11 items-center rounded-full bg-white px-4 text-[13px] font-semibold"
                >
                  {o.yes}
                </button>
              ) : null}
              {o.no ? (
                <button
                  type="button"
                  onClick={() => (o.onNo ? o.onNo() : dock())}
                  className="inline-flex min-h-11 items-center rounded-full bg-white/15 px-4 text-[13px] font-semibold text-white"
                >
                  {o.no}
                </button>
              ) : null}
              {o.step ? <span className="ml-auto text-[11px] text-white/60">{o.step}</span> : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </KisaContext.Provider>
  );
}
