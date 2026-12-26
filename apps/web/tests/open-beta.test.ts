import { describe, expect, it } from 'vitest';

import {
  OPEN_BETA_NEXT,
  afterRequest,
  parseAge,
  indianMobile,
  waitlistNote,
} from '../components/onboarding/steps';
import { decodeAccessAnswer } from '../lib/api/onboarding';

/**
 * The open beta (ADR 0011) on `/access`: when the api answers a request with
 * `approved: true`, he is in already, so Kisa says so and the chat goes
 * straight to sign-in instead of "You're on the waitlist".
 */

const IN = 'You’re in. Sign in with the beta code you were given.';

describe('the answer to a request', () => {
  it('reads approved only from a literal true', () => {
    expect(decodeAccessAnswer({ message: IN, approved: true })).toEqual({
      message: IN,
      approved: true,
    });
    // An api from before the switch sends no `approved`: on the list, as before.
    expect(decodeAccessAnswer({ message: 'We have your request.' })?.approved).toBe(false);
    expect(decodeAccessAnswer({ message: 'x', approved: 'true' })?.approved).toBe(false);
    expect(decodeAccessAnswer({ approved: true })).toBeNull();
  });
});

describe('where a request leads', () => {
  it('goes straight to sign-in when the open beta let him in', () => {
    const then = afterRequest({ message: IN, approved: true }, true);
    expect(then.next).toBe('signin');
    expect(then.lines).toEqual([IN, OPEN_BETA_NEXT]);
    expect(then.lines.join(' ')).not.toMatch(/on the waitlist/i);
  });

  it('still signs in even if the notice had not said the passcode is on', () => {
    expect(afterRequest({ message: IN, approved: true }, false).next).toBe('signin');
  });

  it('puts him on the list when a person has to approve', () => {
    const withPasscode = afterRequest({ message: 'We have your request.', approved: false }, true);
    expect(withPasscode.next).toBe('requested');
    expect(withPasscode.lines[1]).toMatch(/on the waitlist.*sign in with this email and that code/);
    const byEmail = afterRequest({ message: 'We have your request.', approved: false }, false);
    expect(byEmail.lines[1]).toMatch(/on the waitlist.*invite comes by email/);
  });
});

describe('what the waitlist chat asks', () => {
  it('takes a mobile number the way a phone fills it in', () => {
    for (const typed of [
      '98765 43210',
      '098765 43210',
      '91 98765 43210',
      '+91 98765-43210',
      '0091 98765 43210',
    ]) {
      expect(indianMobile(typed)).toBe('9876543210');
    }
    // A number that itself starts 91 keeps its first digits.
    expect(indianMobile('91234 56789')).toBe('9123456789');
    for (const typed of ['', '98765', '12345 67890', '98765 432101']) {
      expect(indianMobile(typed)).toBeNull();
    }
  });

  it('takes a whole age and nothing else', () => {
    expect(parseAge('29')).toBe(29);
    for (const bad of ['', '0', '9', '101', '999', '2.5', 'abc']) expect(parseAge(bad)).toBeNull();
  });

  it('sends age and purpose as the one-line note the admin reads', () => {
    expect(waitlistNote(29, 'Active trader')).toBe('Age 29 · Active trader');
  });
});
