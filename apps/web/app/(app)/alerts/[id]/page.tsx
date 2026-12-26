import { notFound, redirect } from 'next/navigation';

import { ApiState } from '@/components/api-state';
import { ScreenTitle } from '@/components/screen-title';
import { getAlert } from '@/lib/api/server';
import { ApiError } from '@/lib/api/transport';

export const metadata = { title: 'Alerts · Fortitude' };

export const instant = false;

/** Only a path on this app: never another origin, never a protocol-relative URL. */
const SAFE = /^\/(?![/\\])[A-Za-z0-9/_\-.?=&%]*$/;

/**
 * S30: tapping an alert. `GET /v1/alerts/{id}` marks it read (and audits that)
 * and says where it opens; this page then goes there. An alert that opens
 * nothing goes back to the list. It approves nothing (rule 15) - the card it
 * lands on is where any slide happens.
 *
 * The rows link here with `prefetch={false}`, because opening one is a write.
 */
export default async function OpenAlert({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let open: string | undefined;
  try {
    open = (await getAlert(id)).open;
  } catch (error) {
    if (error instanceof ApiError && (error.status === 404 || error.status === 422)) notFound();
    return (
      <>
        <ScreenTitle title="Alerts" />
        <ApiState error={error} />
      </>
    );
  }
  redirect(open !== undefined && SAFE.test(open) ? open : '/alerts');
}
