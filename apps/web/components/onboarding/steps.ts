/**
 * The pure parts of the access chat: which steps this trader will actually
 * walk (so the counter never skips), the words for the terms, and the words
 * for a refused sign-in. Kept out of the component so each is tested alone.
 */

export type StepName =
  | 'Hello'
  | 'Your invite'
  | 'Sign in'
  | 'Your code'
  | 'Where you are'
  | 'Terms and risk'
  | 'How you decide'
  | 'Paper money'
  | 'Your phone'
  | 'Your email'
  | 'Your age'
  | 'What brings you here'
  | 'Your name and mobile'
  | 'On the waitlist';

/** Which road he is on. It decides which steps the counter counts. */
export type Journey = 'waitlist' | 'invite' | 'signin' | 'resume';

const SETUP: StepName[] = [
  'Where you are',
  'Terms and risk',
  'How you decide',
  'Paper money',
  'Your phone',
];

/** Only the steps he will really see, in order. */
export const JOURNEYS: Record<Journey, StepName[]> = {
  // Ends when he has joined: setup is another day, once he is let in.
  waitlist: [
    'Hello',
    'Your email',
    'Your age',
    'What brings you here',
    'Your name and mobile',
    'On the waitlist',
  ],
  invite: ['Hello', 'Your invite', 'Your code', ...SETUP],
  signin: ['Hello', 'Sign in', 'Your code', ...SETUP],
  // Already signed in: he starts at the first setup step the api names.
  resume: SETUP,
};

/**
 * Where he is on his own road, as a 1-based position and the road's length.
 * A step that is not on his road leaves the bar where it was (`previous`).
 */
export function progressOn(
  journey: Journey,
  name: StepName | null,
  previous: number,
): { at: number; of: number } {
  const names = JOURNEYS[journey];
  const index = name === null ? -1 : names.indexOf(name);
  return { at: index === -1 ? Math.min(previous, names.length) : index + 1, of: names.length };
}

const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

/**
 * The terms' id (`terms-2026-11-v1`) as a title a person can read:
 * "Terms of November 2026", with "(update 2)" for a later version.
 * The id is only ever shown through this; an id of another shape reads "Terms".
 */
export function termsTitle(version: string): string {
  const m = /^terms-(\d{4})-(\d{2})-v(\d+)$/.exec(version);
  if (m === null) return 'Terms';
  const month = MONTHS[Number.parseInt(m[2], 10) - 1];
  if (month === undefined) return 'Terms';
  const update = Number.parseInt(m[3], 10);
  return `Terms of ${month} ${m[1]}${update > 1 ? ` (update ${update})` : ''}`;
}

/** What he sees when the beta passcode is refused. It does not say which part was wrong. */
export const PASSCODE_REFUSED =
  'That did not work. Check your email and the activation code. If you joined the waitlist recently, it may not be your turn yet.';

/**
 * The api answers a wrong code, an unknown email and an unapproved account with
 * the same 400 on purpose, and its sentence talks about an emailed code. When
 * the beta passcode is what he typed, say "activation code" instead. Every other
 * refusal (too many tries, a server error) keeps the api's own sentence.
 */
export function signInRefusal(r: { status: number; message: string }, passcode: boolean): string {
  if (passcode && r.status === 400 && /did not work/i.test(r.message)) return PASSCODE_REFUSED;
  return r.message;
}

/** Kisa's second line once the open beta has let him in. */
export const OPEN_BETA_NEXT = 'Type your email, then the activation code.';

/**
 * Where a request leads, and what Kisa says on the way. In the open beta (the
 * api answers `approved`) he is in already, so it goes straight to sign-in
 * with the shared beta code; otherwise he is on the waitlist. The
 * first line is always the api's own sentence.
 */
export function afterRequest(
  answer: { message: string; approved: boolean },
  passcode: boolean,
): { next: 'signin' | 'requested'; lines: string[] } {
  if (answer.approved) return { next: 'signin', lines: [answer.message, OPEN_BETA_NEXT] };
  return {
    next: 'requested',
    lines: [
      answer.message,
      passcode
        ? 'You’re on the waitlist. When it’s your turn we’ll send you an activation code. Come back here and sign in with this email and that code.'
        : 'You’re on the waitlist. When it’s your turn, your invite comes by email.',
    ],
  };
}

/** What brings him here: the three answers the waitlist chat offers. */
export const PURPOSES = [
  { label: 'Active trader', hint: 'I trade regularly.' },
  { label: 'Passive trader', hint: 'I trade or invest now and then.' },
  { label: 'Passerby', hint: 'Just looking around.' },
] as const;

/**
 * The ten digits of an Indian mobile number, or null while what he typed is not one.
 * Autofill adds the country code or a leading 0, so those are taken off here.
 */
export function indianMobile(text: string): string | null {
  const digits = text.replace(/\D/g, '').replace(/^(?:(?:00)?91|0)(?=\d{10}$)/, '');
  return /^[6-9]\d{9}$/.test(digits) ? digits : null;
}

/** An age in whole years, or null while what he typed cannot be one (Assumption: 10 to 100). */
export function parseAge(text: string): number | null {
  if (!/^\d{1,3}$/.test(text)) return null;
  const age = Number.parseInt(text, 10);
  return age >= 10 && age <= 100 ? age : null;
}

/**
 * His age and purpose as the request's one-line note. The api already stores
 * the note and the admin waitlist already shows it, so neither has to change.
 */
export function waitlistNote(age: number, purpose: string): string {
  return `Age ${age} · ${purpose}`;
}
