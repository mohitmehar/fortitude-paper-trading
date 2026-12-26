import { describe, expect, it } from 'vitest';

import {
  JOURNEYS,
  PASSCODE_REFUSED,
  progressOn,
  signInRefusal,
  termsTitle,
} from '../components/onboarding/steps';
import { decodeFirstName } from '../lib/api/decode/home';

describe('the access counter', () => {
  it('counts only the steps on his own road, with no jump', () => {
    // Sign in: Hello 1, Sign in 2, Your code 3, then setup 4..8.
    const seen = (['Hello', 'Sign in', 'Your code', 'Where you are'] as const).map(
      (n) => progressOn('signin', n, 1).at,
    );
    expect(seen).toEqual([1, 2, 3, 4]);
    expect(JOURNEYS.signin).toHaveLength(8);
  });

  it('fills the bar when he has joined the waitlist', () => {
    const seen = JOURNEYS.waitlist.map((n) => progressOn('waitlist', n, 1));
    expect(seen.map((p) => p.at)).toEqual([1, 2, 3, 4, 5, 6]);
    expect(seen.at(-1)).toEqual({ at: 6, of: 6 });
  });

  it('starts a signed-in trader at the first setup step, out of the setup steps only', () => {
    expect(progressOn('resume', 'Where you are', 1)).toEqual({ at: 1, of: 5 });
    expect(progressOn('resume', 'Terms and risk', 1)).toEqual({ at: 2, of: 5 });
  });

  it('leaves the bar where it was for a step that is not on his road', () => {
    expect(progressOn('signin', 'Your invite', 2).at).toBe(2);
    expect(progressOn('invite', null, 3).at).toBe(3);
    expect(progressOn('resume', 'Hello', 1).at).toBe(1);
  });
});

describe('the terms title', () => {
  it('reads the id as a month and year, never the raw id', () => {
    expect(termsTitle('terms-2026-11-v1')).toBe('Terms of November 2026');
    expect(termsTitle('terms-2027-02-v2')).toBe('Terms of February 2027 (update 2)');
  });

  it('falls back to a plain word for an id it does not know', () => {
    expect(termsTitle('whatever')).toBe('Terms');
    expect(termsTitle('terms-2026-13-v1')).toBe('Terms');
  });
});

describe('a refused sign-in', () => {
  const API = { status: 400, message: 'That code did not work. Ask for a new code.' };

  it('says activation code, not new code, when the passcode was what he typed', () => {
    expect(signInRefusal(API, true)).toBe(PASSCODE_REFUSED);
    expect(PASSCODE_REFUSED).toMatch(/activation code/i);
    expect(PASSCODE_REFUSED).not.toMatch(/new code/i);
  });

  it('keeps the api sentence for an emailed code and for other refusals', () => {
    expect(signInRefusal(API, false)).toBe(API.message);
    const slow = { status: 429, message: 'Too many tries. Wait a few minutes.' };
    expect(signInRefusal(slow, true)).toBe(slow.message);
  });
});

describe('the name on home', () => {
  it('uses the first word of the name the api sends, and nothing else', () => {
    expect(decodeFirstName({ display_name: 'Asha Rao' })).toBe('Asha');
    expect(decodeFirstName({ name: '  Ravi ' })).toBe('Ravi');
  });

  it('is null when the api sends no name; it never reads the email', () => {
    expect(decodeFirstName({ email: 'asha@example.com' })).toBeNull();
    expect(decodeFirstName({ display_name: '   ' })).toBeNull();
    expect(decodeFirstName(null)).toBeNull();
  });
});
