'use client';

import { useState } from 'react';

import { sendFeedback } from '../../lib/api/actions';

/**
 * Send feedback (Z4, `docs/design/kisa/settings.html#feedback`).
 *
 * The note goes to `POST /v1/feedback`, which stores it for the team to read
 * and sends it nowhere else: no email, no model. "Sent" is shown only once the
 * server has said so, in its own words; a refusal (too long, too many in an
 * hour) is shown as the server wrote it and the text stays in the box.
 *
 * The design's "attach the screen" is honest here as "tell us which screen you
 * came from": only the path is sent (for example `/positions`), never a picture
 * or anything on the page.
 */

export const FEEDBACK_MAX = 2000;

export interface FeedbackFormProps {
  /** Where this form sits, e.g. "settings" or "feedback". */
  screen: string;
  /** The page he came from, when known (a path like `/positions`). */
  fromPath?: string | null;
}

type Stage = { name: 'writing' } | { name: 'sending' } | { name: 'sent'; message: string };

export function FeedbackForm({ screen, fromPath = null }: FeedbackFormProps) {
  const [text, setText] = useState('');
  const [withPath, setWithPath] = useState(fromPath !== null);
  const [contactOk, setContactOk] = useState(false);
  const [stage, setStage] = useState<Stage>({ name: 'writing' });
  const [error, setError] = useState<string | null>(null);
  const trimmed = text.trim();
  const tooLong = text.length > FEEDBACK_MAX;

  async function send() {
    if (trimmed === '') {
      setError('Write a line first.');
      return;
    }
    if (tooLong) return;
    setError(null);
    setStage({ name: 'sending' });
    const result = await sendFeedback({
      message: trimmed,
      screen,
      path: withPath ? fromPath : null,
      contactOk,
    });
    if (result.ok) {
      setText('');
      setStage({ name: 'sent', message: result.value.message });
    } else {
      setError(result.message);
      setStage({ name: 'writing' });
    }
  }

  if (stage.name === 'sent') {
    return (
      <div role="status" className="flex flex-col items-start gap-2 text-sm">
        <p>
          <b>{stage.message}</b>
        </p>
        <p className="text-fg-2 text-[13px]">
          Your note is with the team. It is not shared with anyone else.
        </p>
        <button
          type="button"
          onClick={() => {
            setStage({ name: 'writing' });
            setWithPath(fromPath !== null);
          }}
          className="border-line-faint hover:bg-hover min-h-11 rounded-full border px-4 text-sm font-semibold"
        >
          Send another
        </button>
      </div>
    );
  }

  const sending = stage.name === 'sending';
  return (
    <div className="flex flex-col gap-3">
      <div>
        <label htmlFor={`fb-text-${screen}`} className="text-fg-2 block text-[13px] font-semibold">
          What worked, what didn&rsquo;t, what confused you
        </label>
        <textarea
          id={`fb-text-${screen}`}
          rows={4}
          value={text}
          disabled={sending}
          onChange={(e) => {
            setText(e.target.value);
            setError(null);
          }}
          placeholder="e.g. I wasn’t sure why my oil stop moved"
          aria-describedby={`fb-count-${screen}`}
          className="rounded-control border-line-faint bg-high text-fg mt-1 w-full resize-y border px-3 py-2 text-sm"
        />
        <div
          id={`fb-count-${screen}`}
          className={tooLong ? 'text-down mt-1 text-xs' : 'text-fg-3 mt-1 text-xs'}
        >
          {tooLong
            ? `That is ${text.length - FEEDBACK_MAX} characters over the ${FEEDBACK_MAX.toLocaleString('en-IN')} a note can hold.`
            : `${text.length.toLocaleString('en-IN')} of ${FEEDBACK_MAX.toLocaleString('en-IN')} characters`}
        </div>
      </div>
      {fromPath === null ? null : (
        <label className="text-fg-2 flex cursor-pointer items-center gap-2 text-[13px]">
          <input
            type="checkbox"
            checked={withPath}
            disabled={sending}
            onChange={(e) => setWithPath(e.target.checked)}
          />
          Tell us which screen I came from (<span className="num">{fromPath}</span>)
        </label>
      )}
      <label className="text-fg-2 flex cursor-pointer items-center gap-2 text-[13px]">
        <input
          type="checkbox"
          checked={contactOk}
          disabled={sending}
          onChange={(e) => setContactOk(e.target.checked)}
        />
        You can email me about this
      </label>
      {error === null ? null : (
        <p role="alert" className="text-down text-[13px]">
          {error}
        </p>
      )}
      <div>
        <button
          type="button"
          disabled={sending || tooLong}
          onClick={() => void send()}
          className="bg-accent hover:bg-accent-deep min-h-11 rounded-full px-5 text-sm font-semibold text-white disabled:opacity-60"
        >
          {sending ? 'Sending…' : 'Send'}
        </button>
      </div>
    </div>
  );
}
