import { AdminView } from '@/components/admin/admin-view';
import { ApiState } from '@/components/api-state';
import { isNotTeam, TeamOnly } from '@/components/admin/team-only';
import { ScreenTitle } from '@/components/screen-title';
import { getAdminScreen } from '@/lib/api/server';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Admin · Fortitude' };
/**
 * A blocking route: the whole screen is this read, so there is no useful shell
 * to prerender ahead of it. `cacheComponents` offers streaming, caching or
 * blocking; caching a figure a trader acts on is the one option that is never
 * right here.
 */
export const instant = false;

/**
 * S33 (Z1): health, approvals, AI cost and the global kill switch.
 *
 * **Five calls.** `/v1/admin/health`, `/v1/admin/access-requests`,
 * `/v1/admin/users`, `/v1/admin/kill` and `/v1/admin/ai-cost`. Module 4 read
 * the pending requests and the approved traders off one response;
 * `docs/schema-requests/module-4.md` section 10 found they are separate routes
 * and that the screen was the thing to change.
 *
 * Every one of them is admins only, refused on the server, and writes an
 * `access_log` row per view. There is no auth in the app yet (Module 3 owns
 * it), so a read with no session comes back 401 and this page says so rather
 * than looking like a protected screen that happens to be empty.
 */
export default async function AdminPage() {
  let screen: Awaited<ReturnType<typeof getAdminScreen>>;
  try {
    screen = await getAdminScreen();
  } catch (error) {
    unstable_rethrow(error);
    if (isNotTeam(error)) return <TeamOnly />;
    return (
      <>
        <ScreenTitle title="Admin" />
        <ApiState error={error} />
      </>
    );
  }

  return (
    <>
      <AdminView
        health={screen.health}
        access={screen.access}
        users={screen.users}
        kill={screen.kill}
        cost={screen.cost}
      />
    </>
  );
}
