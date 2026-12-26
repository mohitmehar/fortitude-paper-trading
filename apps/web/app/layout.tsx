import type { Metadata, Viewport } from 'next';
import type { ReactNode } from 'react';
import './globals.css';

export const metadata: Metadata = {
  title: 'Fortitude',
  // User-facing copy: never names the price source (CLAUDE.md rule 9).
  description:
    'Practise trading gold, silver, oil and US-stock perps with virtual rupees, sized from the rupees you are willing to lose.',
  icons: {
    icon: [
      { url: '/icons/icon.svg', type: 'image/svg+xml' },
      { url: '/icons/icon-192.png', sizes: '192x192', type: 'image/png' },
    ],
    apple: [{ url: '/icons/apple-touch-icon.png', sizes: '180x180' }],
  },
};

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  themeColor: '#f7f5f0',
};

// Typed explicitly rather than with Next's generated `LayoutProps`, which only
// exists after a build has produced .next/types - so `pnpm typecheck` would
// fail on a clean checkout, including in CI.
export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="anonymous" />
        {/* Inter Tight for headings and the big figures, Inter for the body. */}
        {/* eslint-disable-next-line @next/next/no-page-custom-font */}
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=Inter+Tight:wght@500;600;700;800&family=Inter:wght@400;500;600;700&display=swap"
        />
      </head>
      {/* `tabular-nums` everywhere: a column of rupee figures that shifts as
          digits change is hard to read and easy to misread. */}
      <body className="min-h-dvh tabular-nums antialiased">{children}</body>
    </html>
  );
}
