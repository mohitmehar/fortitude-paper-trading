'use client';

import { useState } from 'react';

import type { BakeoffMode } from '../../lib/wire/admin';

/**
 * Hours to fix, per mode (S34, Z3).
 *
 * The one figure on the readout that does not come from the event table: the
 * admin types it, and it is stored in `bakeoff_fix_hours`
 * (`PUT /v1/admin/bakeoff/fix-hours {mode, hours}`). Without it the cost signal
 * is only half judged, which is why the row says "not entered" rather than
 * quietly passing.
 */

export function FixHours({ mode, hours }: { mode: BakeoffMode; hours: number | null }) {
  const [value, setValue] = useState(hours === null ? '' : String(hours));
  const [saved, setSaved] = useState(false);
  const id = `fix-hours-${mode}`;

  return (
    <span className="flex flex-wrap items-center gap-2">
      <label htmlFor={id} className="text-fg-3 text-[13px]">
        Hours to fix
      </label>
      <input
        id={id}
        name={id}
        type="text"
        inputMode="decimal"
        value={value}
        placeholder="not entered"
        onChange={(event) => {
          setValue(event.target.value.replace(/[^0-9.]/g, ''));
          setSaved(false);
        }}
        onBlur={() => setSaved(value.trim().length > 0)}
        className="rounded-control border-line-faint bg-high num text-fg min-h-11 w-24 border px-2 text-sm"
      />
      {saved ? (
        <span role="status" className="text-fg-3 text-xs">
          Demo screen: not stored.
        </span>
      ) : null}
    </span>
  );
}
