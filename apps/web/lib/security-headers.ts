/**
 * Response headers every page and route of the web app carries (security
 * review 26 Nov, R7). Read by `next.config.ts` at build time.
 *
 * - **No framing**: `frame-ancestors 'none'` plus `X-Frame-Options: DENY`, so
 *   no other site can put the STOP button or the order slide under a
 *   transparent overlay.
 * - **A content policy that fits the app as built.** The browser only talks to
 *   this origin (the api is reached through the same-origin proxy), the fonts
 *   come from Google Fonts, and the charts draw on canvas. Scripts stay
 *   `'unsafe-inline'` because Next streams its page data as inline scripts and
 *   nonces would force every page to render per request, which the cached
 *   (partial prerender) pages cannot do. Everything else is closed: no plugins,
 *   no foreign forms, no `<base>` rewrites, no frames.
 * - Dev adds what the dev server needs (eval for fast refresh, its websocket),
 *   and a Vercel preview adds the Vercel toolbar. Production gets neither.
 */
export type HeaderEnv = {
  /** `process.env.NODE_ENV`. */
  nodeEnv?: string;
  /** `process.env.VERCEL_ENV`: production, preview or development. */
  vercelEnv?: string;
};

const VERCEL_TOOLBAR = 'https://vercel.live';

export function contentSecurityPolicy(env: HeaderEnv): string {
  const dev = env.nodeEnv !== 'production';
  const preview = env.vercelEnv === 'preview';
  const extra = (prod: string[], devOnly: string[], previewOnly: string[]) => [
    ...prod,
    ...(dev ? devOnly : []),
    ...(preview ? previewOnly : []),
  ];
  const directives: Record<string, string[]> = {
    'default-src': ["'self'"],
    'script-src': extra(["'self'", "'unsafe-inline'"], ["'unsafe-eval'"], [VERCEL_TOOLBAR]),
    'style-src': extra(
      ["'self'", "'unsafe-inline'", 'https://fonts.googleapis.com'],
      [],
      [VERCEL_TOOLBAR],
    ),
    'font-src': extra(["'self'", 'data:', 'https://fonts.gstatic.com'], [], [VERCEL_TOOLBAR]),
    'img-src': extra(["'self'", 'data:', 'blob:'], [], [VERCEL_TOOLBAR, 'https://vercel.com']),
    'connect-src': extra(["'self'"], ['ws:', 'wss:'], [VERCEL_TOOLBAR, 'wss://ws-us3.pusher.com']),
    'frame-src': preview ? [VERCEL_TOOLBAR] : ["'none'"],
    'worker-src': ["'self'"],
    'manifest-src': ["'self'"],
    'object-src': ["'none'"],
    'base-uri': ["'self'"],
    'form-action': ["'self'"],
    'frame-ancestors': ["'none'"],
  };
  return Object.entries(directives)
    .map(([name, values]) => `${name} ${values.join(' ')}`)
    .join('; ');
}

export function securityHeaders(env: HeaderEnv): { key: string; value: string }[] {
  return [
    { key: 'Content-Security-Policy', value: contentSecurityPolicy(env) },
    { key: 'X-Frame-Options', value: 'DENY' },
    { key: 'X-Content-Type-Options', value: 'nosniff' },
    { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
    { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=(), payment=()' },
  ];
}
