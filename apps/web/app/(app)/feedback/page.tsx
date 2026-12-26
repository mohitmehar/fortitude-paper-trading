import { KisaFace } from '@/components/kisa';
import { FeedbackForm } from '@/components/feedback/feedback-form';

export const metadata = { title: 'Feedback · Fortitude' };
/** Reads the query string, so it renders per request. */
export const instant = false;

/** A path inside the app, like `/positions` or `/trade/gold`. Never a full URL. */
const APP_PATH = /^\/[A-Za-z0-9/_\-.]{0,199}$/;

/**
 * Feedback (Z4), on the design's Settings section (`docs/design/kisa/settings.html#feedback`),
 * as its own page so the You menu and any screen can link here. `?from=/positions`
 * names the page he came from; he chooses whether to send it.
 *
 * The note goes to `POST /v1/feedback`: stored for the team, sent nowhere else.
 */
export default async function FeedbackPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = await searchParams;
  const from =
    typeof query.from === 'string' && APP_PATH.test(query.from) && !query.from.startsWith('//')
      ? query.from
      : null;
  return (
    <div className="mt-2 max-w-2xl">
      <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">You</p>
      <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">Send feedback</h1>
      <p className="text-fg-2 mt-2 text-[15px]">
        Tell us what worked, what didn&rsquo;t and what confused you. The team reads every note.
      </p>
      <section className="rounded-card border-line-strong bg-raised shadow-card mt-5 border p-5">
        <div className="flex items-start gap-3">
          <span className="hidden sm:block">
            <KisaFace size={36} />
          </span>
          <div className="min-w-0 flex-1">
            <FeedbackForm screen="feedback" fromPath={from} />
          </div>
        </div>
      </section>
      <p className="text-fg-3 mt-3 text-[13px]">
        Your note stays with the Fortitude team. It is never sent to anyone else, and Kisa does not
        read it.
      </p>
    </div>
  );
}
