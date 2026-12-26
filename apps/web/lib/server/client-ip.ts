/**
 * The real visitor's address, passed to the api (ADR 0010). **Server only.**
 *
 * Every browser request reaches the api through this server, so the api's
 * socket peer is always us. Without this the per-address limiters (access
 * requests, code sends and checks) would be one bucket for every visitor.
 * The api believes the forwarded address only beside `FORTITUDE_PROXY_TOKEN`,
 * a secret both hosts hold; with the variable unset we send neither header.
 */

const IP_HEADER = 'x-fortitude-client-ip';
const TOKEN_HEADER = 'x-fortitude-proxy-token';

function firstHop(value: string | null): string | null {
  const hop = value?.split(',')[0]?.trim();
  return hop ? hop : null;
}

/** Adds the header pair to `headers` when there is a secret and an address. */
export function addClientIp(request: Request, headers: Record<string, string>): void {
  const token = process.env.FORTITUDE_PROXY_TOKEN;
  if (!token) return;
  const ip =
    firstHop(request.headers.get('x-vercel-forwarded-for')) ??
    firstHop(request.headers.get('x-real-ip')) ??
    firstHop(request.headers.get('x-forwarded-for'));
  if (ip === null) return;
  headers[IP_HEADER] = ip;
  headers[TOKEN_HEADER] = token;
}
