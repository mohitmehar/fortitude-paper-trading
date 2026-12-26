import { proxyFile } from '@/lib/server/upstream';

/**
 * GET /api/v1/admin/bakeoff.csv?from=&to=: the bake-off table as a file (Z3).
 * Admins only; the api refuses anyone else and logs each view.
 */
export function GET(request: Request): Promise<Response> {
  return proxyFile(request, '/v1/admin/bakeoff.csv', new URL(request.url).searchParams);
}
