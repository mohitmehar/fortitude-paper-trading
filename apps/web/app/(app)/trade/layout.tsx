import { Suspense, type ReactNode } from 'react';

import { TradeSections } from '@/components/nav/section-tabs';

/** Ticket and Chart, one tap apart (components/nav/section-tabs.tsx); none on the review card. */
export default function Layout({ children }: { children: ReactNode }) {
  return (
    <>
      <Suspense fallback={null}>
        <TradeSections />
      </Suspense>
      {children}
    </>
  );
}
