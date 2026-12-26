import type { ReactNode } from 'react';

import { AUTOMATE_SECTIONS, SectionTabs } from '@/components/nav/section-tabs';

/** Overview, Rules, Strategies and Agent, one tap apart (components/nav/section-tabs.tsx). */
export default function Layout({ children }: { children: ReactNode }) {
  return (
    <>
      <SectionTabs label="Automate sections" sections={AUTOMATE_SECTIONS} />
      {children}
    </>
  );
}
