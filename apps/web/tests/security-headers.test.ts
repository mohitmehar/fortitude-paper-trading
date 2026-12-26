import { describe, expect, it } from 'vitest';

import { contentSecurityPolicy, securityHeaders } from '../lib/security-headers';

function directive(csp: string, name: string): string[] {
  const found = csp.split('; ').find((part) => part.startsWith(`${name} `));
  return found ? found.split(' ').slice(1) : [];
}

const PROD = { nodeEnv: 'production', vercelEnv: 'production' };

describe('security headers', () => {
  it('forbids framing twice over', () => {
    const headers = Object.fromEntries(securityHeaders(PROD).map((h) => [h.key, h.value]));
    expect(headers['X-Frame-Options']).toBe('DENY');
    expect(directive(headers['Content-Security-Policy'], 'frame-ancestors')).toEqual(["'none'"]);
    expect(headers['X-Content-Type-Options']).toBe('nosniff');
    expect(headers['Referrer-Policy']).toBe('strict-origin-when-cross-origin');
  });

  it('lets production talk to this origin only, with no eval and no toolbar', () => {
    const csp = contentSecurityPolicy(PROD);
    expect(directive(csp, 'connect-src')).toEqual(["'self'"]);
    expect(directive(csp, 'script-src')).not.toContain("'unsafe-eval'");
    expect(csp).not.toContain('vercel.live');
    expect(directive(csp, 'object-src')).toEqual(["'none'"]);
    expect(directive(csp, 'form-action')).toEqual(["'self'"]);
  });

  it('keeps the Google fonts the layout loads', () => {
    const csp = contentSecurityPolicy(PROD);
    expect(directive(csp, 'style-src')).toContain('https://fonts.googleapis.com');
    expect(directive(csp, 'font-src')).toContain('https://fonts.gstatic.com');
  });

  it('gives the dev server its eval and websocket', () => {
    const csp = contentSecurityPolicy({ nodeEnv: 'development' });
    expect(directive(csp, 'script-src')).toContain("'unsafe-eval'");
    expect(directive(csp, 'connect-src')).toContain('ws:');
  });

  it('allows the Vercel toolbar on previews only', () => {
    const csp = contentSecurityPolicy({ nodeEnv: 'production', vercelEnv: 'preview' });
    expect(directive(csp, 'script-src')).toContain('https://vercel.live');
    expect(directive(csp, 'frame-src')).toEqual(['https://vercel.live']);
  });
});
