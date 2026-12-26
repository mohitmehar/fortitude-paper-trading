import { fileURLToPath } from 'node:url';

import { defineConfig } from 'vitest/config';

export default defineConfig({
  // The web app's `@/` import alias (apps/web/tsconfig.json), so a test can
  // import a route handler the way Next does.
  resolve: {
    alias: { '@': fileURLToPath(new URL('./apps/web', import.meta.url)) },
  },
  test: {
    include: [
      'packages/core-ts/src/**/*.test.ts',
      'packages/schemas/ts/src/**/*.test.ts',
      'packages/ui/src/**/*.test.{ts,tsx}',
      // The web app's unit tests. Its Playwright specs live in apps/web/e2e
      // and are run by `pnpm e2e`, not here.
      'apps/web/tests/**/*.test.{ts,tsx}',
    ],
    environment: 'node',
    coverage: {
      include: [
        'packages/core-ts/src/**/*.ts',
        'packages/schemas/ts/src/**/*.ts',
        'apps/web/lib/**/*.ts',
      ],
      exclude: ['**/*.test.ts', '**/index.ts'],
    },
  },
});
