import { PageHead } from '@/components/automate/page-head';
import { SignalReview } from '@/components/automate/signal-review';

export const metadata = { title: 'Review trade · Fortitude' };

export const instant = false;

/**
 * The trade a strategy or rule set to "ask me each time" is waiting on. A push
 * opens this page, so the server render asks for nothing and changes nothing
 * (rule 15): the card is built from his browser, and only his slide places it.
 */
export default async function ReviewSignalPage({
  params,
}: {
  params: Promise<{ signalId: string }>;
}) {
  const { signalId } = await params;
  return (
    <>
      <PageHead crumbs={[{ href: '/automate', label: 'Automate' }]} title="Review trade">
        One of your strategies or rules is asking before it trades. Nothing is placed until you
        slide.
      </PageHead>
      <SignalReview signalId={signalId} />
    </>
  );
}
