import Link from 'next/link';

/** An event id that is not one of his, inside the app's frame rather than Next's bare 404. */
export default function EventNotFound() {
  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-2 text-sm font-semibold">
        <Link href="/agent" className="text-fg-2 hover:text-fg">
          ← Event agent
        </Link>
      </nav>
      <h1 className="mt-3.5 text-[28px] font-bold">There is no event card here</h1>
      <p className="text-fg-2 mt-2 max-w-prose text-[15px]">
        The link may be old. Every card the agent wrote for you is in what it did.
      </p>
      <Link
        href="/agent/activity"
        className="rounded-control border-line-strong hover:bg-hover mt-5 inline-flex min-h-11 items-center border px-5 text-sm font-semibold"
      >
        What the agent did
      </Link>
    </>
  );
}
