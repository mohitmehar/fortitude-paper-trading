import type { NextConfig } from 'next';

import { securityHeaders } from './lib/security-headers';

const nextConfig: NextConfig = {
  // CSP, no framing, nosniff and a referrer policy on every response
  // (security review 26 Nov, R7). See lib/security-headers.ts.
  async headers() {
    return [
      {
        source: '/:path*',
        headers: securityHeaders({
          nodeEnv: process.env.NODE_ENV,
          vercelEnv: process.env.VERCEL_ENV,
        }),
      },
    ];
  },

  // Two dev servers can share this directory (the end-to-end run starts a live
  // one and a stand-in one); each needs its own build folder.
  distDir: process.env.FORTITUDE_NEXT_DIST ?? '.next',

  // The shared workspace packages ship raw TypeScript rather than a build
  // output, so Next compiles them as part of the app. This is what keeps the
  // monorepo free of a separate build step.
  transpilePackages: ['@fortitude/core', '@fortitude/schemas', '@fortitude/ui'],

  cacheComponents: true,
  partialPrefetching: true,

  // Playwright drives the dev server over 127.0.0.1, which Next blocks from
  // reaching its own HMR endpoint unless the host is named. Dev only; it has no
  // effect on a production build.
  allowedDevOrigins: ['127.0.0.1', 'localhost'],

  turbopack: {
    rules: {
      '*.css': {
        loaders: ['@tailwindcss/turbopack'],
        as: '*.css',
      },
    },
  },
};

export default nextConfig;
