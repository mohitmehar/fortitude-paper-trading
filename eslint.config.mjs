import { defineConfig, globalIgnores } from 'eslint/config';
import tseslint from 'typescript-eslint';

/**
 * ESLint for the shared TypeScript packages.
 *
 * `apps/web` has its own flat config, because `eslint-config-next` has to run
 * with the app as its root. This one covers `packages/`, where the rules that
 * matter are about types rather than React.
 *
 * Run by `pnpm lint` from the repo root, before Turbo fans out to the packages
 * that have their own lint task.
 */
export default defineConfig([
  globalIgnores([
    '**/node_modules/**',
    '**/.next/**',
    '**/dist/**',
    '**/coverage/**',
    // Anywhere, not just the root: a git worktree under .claude/ carries its
    // own .venv, and site-packages ships minified third-party JavaScript that
    // fails every rule here.
    '**/.venv/**',
    '.claude/**',
    // The retired Kisa code. Kept readable, not kept to standard.
    'archive/**',
    // Generated from packages/schemas/json by `make gen-schemas`.
    '**/generated/**',
    'apps/web/**',
  ]),
  ...tseslint.configs.recommended,
  {
    files: ['packages/**/*.ts', 'packages/**/*.tsx'],
    rules: {
      // Money and time helpers return unions on purpose (null for "cannot
      // trust this figure"), so an exhaustive switch has to stay exhaustive.
      '@typescript-eslint/switch-exhaustiveness-check': 'off',
      '@typescript-eslint/consistent-type-imports': 'error',
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_' }],
    },
  },
]);
