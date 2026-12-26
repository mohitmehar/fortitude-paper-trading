import { defineConfig, globalIgnores } from 'eslint/config';
import nextVitals from 'eslint-config-next/core-web-vitals';
import nextTs from 'eslint-config-next/typescript';

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    '.next/**',
    // Side-by-side build folders (FORTITUDE_NEXT_DIST): never source.
    '.next-*/**',
    'out/**',
    'build/**',
    'next-env.d.ts',
    // Written by `make gen-api` from the api's OpenAPI document.
    'lib/api/schema.d.ts',
  ]),
]);

export default eslintConfig;
