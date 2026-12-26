import { execFileSync } from 'node:child_process';

import { REPO } from './env';

/** Stand in for the worker: see `strategy.py`. */
export function strategy(...args: ['list'] | ['signal', string, 'entry' | 'exit']): void {
  execFileSync('uv', ['run', 'python', 'apps/web/e2e/support/strategy.py', ...args], {
    cwd: REPO,
    stdio: 'pipe',
  });
}
