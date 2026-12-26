'use client';

import { useRef, useState, type PointerEvent } from 'react';

import { cn } from './cn';

const KNOB = 46;
const TRACK_PAD = 5;
/** Fraction of the travel that counts as "slid". */
const THRESHOLD = 0.9;

export interface SlideToConfirmProps {
  label: string;
  /** Native `disabled`: set while any AI-filled value is unconfirmed. */
  disabled?: boolean;
  /** Why it is disabled, read out and shown beneath the control. */
  disabledReason?: string;
  onConfirm: () => void;
}

/**
 * Slide to approve. One real `<button>`, 56px tall, with a 46px knob: the
 * design's ink track, white knob and a shine running through the words.
 *
 * Dragging the knob past 90% confirms. A keyboard or screen-reader user presses
 * the button (Enter or Space), which is a click with `detail === 0`; a pointer
 * click is ignored so a stray tap never approves a trade.
 */
export function SlideToConfirm({
  label,
  disabled = false,
  disabledReason,
  onConfirm,
}: SlideToConfirmProps) {
  const trackRef = useRef<HTMLButtonElement>(null);
  const start = useRef<number | null>(null);
  const [offset, setOffset] = useState(0);
  const [dragging, setDragging] = useState(false);

  const travel = () => {
    const width = trackRef.current?.clientWidth ?? 0;
    return Math.max(0, width - KNOB - TRACK_PAD * 2);
  };

  const onPointerDown = (e: PointerEvent<HTMLButtonElement>) => {
    if (disabled) return;
    start.current = e.clientX - offset;
    setDragging(true);
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: PointerEvent<HTMLButtonElement>) => {
    if (start.current === null) return;
    setOffset(Math.min(travel(), Math.max(0, e.clientX - start.current)));
  };
  const onPointerUp = () => {
    if (start.current === null) return;
    start.current = null;
    setDragging(false);
    const max = travel();
    if (max > 0 && offset >= max * THRESHOLD) onConfirm();
    setOffset(0);
  };

  return (
    <div>
      <button
        ref={trackRef}
        type="button"
        disabled={disabled}
        aria-describedby={disabled && disabledReason ? 'slide-reason' : undefined}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={() => {
          start.current = null;
          setDragging(false);
          setOffset(0);
        }}
        onClick={(e) => {
          if (e.detail === 0) onConfirm();
        }}
        className={cn(
          'rounded-slide relative flex h-14 w-full touch-none items-center justify-center overflow-hidden',
          'bg-fg select-none text-[15px] font-semibold text-white',
          'disabled:cursor-not-allowed disabled:opacity-45',
        )}
      >
        <span
          aria-hidden="true"
          style={{
            transform: `translateX(${offset}px)`,
            left: TRACK_PAD,
            transition: dragging ? undefined : 'transform 0.3s ease',
          }}
          className="text-fg absolute top-[5px] flex h-[46px] w-[46px] items-center justify-center rounded-full bg-white shadow-[0_4px_14px_rgba(0,0,0,0.25)]"
        >
          <svg
            viewBox="0 0 16 16"
            width="18"
            height="18"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
          >
            <path d="M3 8h10M9 4l4 4-4 4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
        <span
          className={cn(
            'px-14',
            !disabled &&
              'animate-shine bg-[linear-gradient(90deg,rgba(255,255,255,0.45),#fff_50%,rgba(255,255,255,0.45))] bg-[length:200%_100%] bg-clip-text text-transparent',
          )}
        >
          {label}
        </span>
      </button>
      {disabled && disabledReason ? (
        <p id="slide-reason" className="text-amber mt-2 text-center text-xs">
          {disabledReason}
        </p>
      ) : null}
    </div>
  );
}
