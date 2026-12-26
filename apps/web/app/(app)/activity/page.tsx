import { redirect } from 'next/navigation';

export const instant = false;

/**
 * The alerts centre moved to `/alerts`. Old links - a bookmark, a push sent
 * before the move, the limits screen's "missed" link - still land, with their
 * tab: only the known `filter` is carried, so nothing else rides along.
 */
export default async function ActivityMoved({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { filter } = await searchParams;
  redirect(
    typeof filter === 'string' && /^[a-z_]{1,32}$/.test(filter)
      ? `/alerts?filter=${filter}`
      : '/alerts',
  );
}
