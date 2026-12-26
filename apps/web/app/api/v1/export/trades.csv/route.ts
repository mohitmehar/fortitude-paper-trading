import { proxyFile } from '@/lib/server/upstream';

/**
 * GET /api/v1/export/trades.csv: his closed trades as a file (C4).
 *
 * Its own handler because the catch-all proxy reads answers as JSON, and a
 * CSV through it arrived as `{}`. The bytes and the file name are the api's.
 */
export function GET(request: Request): Promise<Response> {
  return proxyFile(request, '/v1/export/trades.csv', new URL(request.url).searchParams);
}
