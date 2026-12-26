import type { ReactNode } from 'react';

/** The h1 and one-line lead every screen starts with. */
export function ScreenTitle({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="mb-5">
      <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">{title}</h1>
      {children ? <p className="text-fg-2 mt-1.5 text-[15px]">{children}</p> : null}
    </div>
  );
}
