import type { ReactNode } from 'react';

import { POSITIONS_SECTIONS, SectionTabs } from '@/components/nav/section-tabs';

/** Open trades and their history, one tap apart (components/nav/section-tabs.tsx). */
export default function Layout({ children }: { children: ReactNode }) {
  return (
    <>
      <SectionTabs label="Positions sections" sections={POSITIONS_SECTIONS} />
      {children}
    </>
  );
}
