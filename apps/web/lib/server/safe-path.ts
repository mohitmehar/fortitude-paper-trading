/**
 * The api path the same-origin proxy may forward, or `null` to refuse it.
 *
 * Next hands the catch-all its segments already decoded, so `me%2F..%2Fadmin`
 * arrives as one segment holding `me/../admin`, and joining segments with `/`
 * would forward a path the browser never asked for. Anything that could walk
 * the path - a dot segment, an empty segment, a slash or backslash inside a
 * segment, or an encoded dot, slash or backslash in the raw URL - is refused
 * (security review 26 Nov, R7). No real route needs any of them.
 */
const ENCODED_TRAVERSAL = /%2e|%2f|%5c/i;

export function safeApiPath(segments: readonly string[], requestUrl: string): string | null {
  // The URL parser resolves `%2e%2e` as `..`, so a walked path shows up as
  // one that has left /api/v1/; anything still encoded is refused outright.
  const rawPath = new URL(requestUrl).pathname;
  if (!rawPath.startsWith('/api/v1/') || ENCODED_TRAVERSAL.test(rawPath)) return null;
  for (const segment of segments) {
    if (segment === '' || segment === '.' || segment === '..') return null;
    if (segment.includes('/') || segment.includes('\\')) return null;
  }
  return `/v1/${segments.join('/')}`;
}
