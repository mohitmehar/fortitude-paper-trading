'use client';

/**
 * S01-S05 and the phone step, as one conversation led by Kisa
 * (`docs/design/kisa/onboarding.html`). Each step's form sits under the
 * conversation; what he has already done stays above it as history.
 *
 * Kisa's lines here are fixed, code-written sentences. Everything the api owns
 * - the notice, the terms, the decide reassurance, his starting balance, the
 * default risk per trade, every refusal - is rendered from what the api
 * returned, never written here. No model is involved at any step (rule 3).
 *
 * Sign-in codes go by email only: there is no SMS provider and the api refuses
 * the phone channel, so mobile is shown as "coming later" and cannot be picked.
 *
 * A signed-in trader who has not finished resumes at the api's `next_step`.
 * The starting amount and the phone step come after the gate is done, so a
 * trader who leaves before them lands on home next time; both are optional
 * and both live in Settings too.
 */

import { useRouter } from 'next/navigation';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type ReactNode,
} from 'react';

import { MoneyText, cn } from '@fortitude/ui';

import {
  DECIDE_LABELS,
  acceptTerms,
  answerDecide,
  getDecideCopy,
  getMe,
  getNotice,
  getPaperAccount,
  getPushConfig,
  getRealMoney,
  getTerms,
  markNoticeViewed,
  openInvite,
  recordPushPermission,
  redeemInvite,
  requestAccess,
  sendCode,
  setStartingAmount,
  verifyCode,
  type DecideCopy,
  type NextStep,
  type Notice,
  type PaperAccount,
  type PushConfig,
  type Terms,
} from '@/lib/api/onboarding';
import { formatPaise } from '@/lib/money';
import { turnOnAlerts } from '@/lib/push';

import { DECIDE_INFO, decideIcon } from './decide-info';
import { inviteToken } from './invite-token';
import { Kisa } from './kisa';
import {
  JOURNEYS,
  PURPOSES,
  afterRequest,
  indianMobile,
  parseAge,
  progressOn,
  signInRefusal,
  termsTitle,
  waitlistNote,
  type Journey,
  type StepName,
} from './steps';
import {
  BADGE_PLAIN,
  BADGE_WARN,
  BTN_GHOST,
  BTN_GO,
  BTN_GO_LG,
  CARD,
  CARD_LIFT,
  CHIP,
  INPUT,
  LABEL,
  LINKISH,
} from './styles';

type Step =
  | { kind: 'loading' }
  | { kind: 'wait' }
  | { kind: 'doors' }
  | { kind: 'inviteLink' }
  | { kind: 'request' }
  | { kind: 'requestAge'; email: string }
  | { kind: 'requestPurpose'; email: string; age: number }
  | { kind: 'requestContact'; email: string; note: string }
  | { kind: 'requested' }
  | { kind: 'invite'; invite: string; masked: string | null }
  | { kind: 'signin' }
  | { kind: 'code'; email: string; needsEmail: boolean }
  | { kind: 'notice'; notice: Notice }
  | { kind: 'terms'; terms: Terms }
  | { kind: 'decide'; copy: DecideCopy }
  | { kind: 'money'; account: PaperAccount }
  | { kind: 'phone'; config: PushConfig | null }
  | { kind: 'finish' };

interface Line {
  id: number;
  from: 'kisa' | 'you' | 'card';
  body: ReactNode;
}

/** The name each step has on the progress bar; `wait` holds still. */
const STEP_NAME: Record<Step['kind'], StepName | null> = {
  loading: 'Hello',
  wait: null,
  doors: 'Hello',
  inviteLink: 'Your invite',
  request: 'Your email',
  requestAge: 'Your age',
  requestPurpose: 'What brings you here',
  requestContact: 'Your name and mobile',
  requested: 'On the waitlist',
  invite: 'Your invite',
  signin: 'Sign in',
  code: 'Your code',
  notice: 'Where you are',
  terms: 'Terms and risk',
  decide: 'How you decide',
  money: 'Paper money',
  phone: 'Your phone',
  finish: 'Your phone',
};

// Assumption: the starting amounts offered. The api opens every account on its
// configured default (Rs 25,000) and accepts Rs 10,000-10,00,000 in Rs 1,000
// steps; these four sit inside that and include the default.
const AMOUNTS_RUPEES = [10_000, 25_000, 50_000, 1_00_000] as const;

/** A code typed into the ask box is refused, never sent anywhere. */
const CODE_LIKE = /\d{3}[\s-]*\d{3}/;
const REAL_MONEY_Q = /real money|deposit|withdraw|bank|kyc|pan card|aadhaar/i;

const inr = (paise: number) => formatPaise(paise, { whole: true });

/** Kisa types before she speaks, unless motion is reduced or a robot is watching. */
function quick(): boolean {
  if (typeof window === 'undefined') return true;
  return navigator.webdriver || window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, quick() ? 0 : ms));

export function OnboardingChat({ invite, next }: { invite?: string; next?: string }) {
  const router = useRouter();
  const [step, setStep] = useState<Step>({ kind: 'loading' });
  const [shownStep, setShownStep] = useState(1);
  // Which road he is on decides which steps the counter counts, so it never skips one he did not see.
  const [journey, setJourney] = useState<Journey>('invite');
  const [lines, setLines] = useState<Line[]>([]);
  const [typing, setTyping] = useState(false);
  const [heroDone, setHeroDone] = useState(false);
  // Beta passcode (ADR 0011): the api's notice says whether the shared passcode replaces the emailed code.
  const [passcode, setPasscode] = useState(false);
  const [signedIn, setSignedIn] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [decided, setDecided] = useState<string | null>(null);
  const seq = useRef(0);
  const end = useRef<HTMLDivElement>(null);

  const home = next && next.startsWith('/') && !next.startsWith('//') ? next : '/home';

  const push = useCallback((from: Line['from'], body: ReactNode) => {
    seq.current += 1;
    const id = seq.current;
    setLines((l) => [...l, { id, from, body }]);
  }, []);

  const you = useCallback((text: string) => push('you', text), [push]);

  /** Kisa says each line in turn, typing first. */
  const kisa = useCallback(
    async (...said: ReactNode[]) => {
      for (const line of said) {
        setTyping(true);
        const length = typeof line === 'string' ? line.length : 60;
        await sleep(450 + Math.min(length * 9, 700));
        setTyping(false);
        push('kisa', line);
        await sleep(180);
      }
    },
    [push],
  );

  /** Say the step's lines, then show its form. */
  const enter = useCallback(
    async (to: Step, ...said: ReactNode[]) => {
      setStep({ kind: 'wait' });
      await kisa(...said);
      setStep(to);
    },
    [kisa],
  );

  // The bar holds still while Kisa is typing between steps.
  const place = progressOn(journey, STEP_NAME[step.kind], shownStep);
  if (step.kind !== 'wait' && place.at !== shownStep) setShownStep(place.at);

  /** Move to whatever the api says comes next for a signed-in trader. */
  const advance = useCallback(
    async (to: NextStep) => {
      setError(null);
      if (to === 'notice') {
        const r = await getNotice();
        if (!r.ok) return setError(r.message);
        await enter(
          { kind: 'notice', notice: r.value },
          'Before anything else, here is where you are.',
        );
      } else if (to === 'terms') {
        const r = await getTerms();
        if (!r.ok) return setError(r.message);
        await enter(
          { kind: 'terms', terms: r.value },
          'One card to agree to. You only do this once.',
        );
      } else if (to === 'decide') {
        const r = await getDecideCopy();
        if (!r.ok) return setError(r.message);
        await enter(
          { kind: 'decide', copy: r.value },
          'How do you usually decide on a trade?',
          r.value.reassurance,
        );
      } else {
        const r = await getPaperAccount();
        if (!r.ok) return setError(r.message);
        await enter(
          { kind: 'money', account: r.value },
          'How much virtual money do you want to start with?',
          `${inr(r.value.startingPaise)} is the usual start. Pick another amount if you like.`,
        );
      }
    },
    [enter],
  );

  // Where to start: a signed-in trader resumes; an invite opens; else the two doors.
  useEffect(() => {
    let live = true;
    void (async () => {
      const [me, notice] = await Promise.all([getMe(), getNotice()]);
      if (!live) return;
      if (notice.ok) setPasscode(notice.value.betaPasscode);
      if (me.ok) {
        if (me.value.nextStep === 'done') {
          router.replace(home);
          return;
        }
        setHeroDone(true);
        setSignedIn(true);
        setJourney('resume');
        // Nothing done yet means this is his first time in, however he got here.
        await kisa(
          me.value.nextStep === 'notice'
            ? 'Let’s get you set up.'
            : 'Welcome back. Let’s pick up where you left off.',
        );
        await advance(me.value.nextStep);
        return;
      }
      if (invite) {
        const opened = await openInvite(invite);
        if (!live) return;
        if (opened.ok) {
          setHeroDone(true);
          await enter(
            { kind: 'invite', invite, masked: opened.value.email },
            opened.value.email
              ? `Your invite is here. I’ll send your first code to ${opened.value.email}.`
              : 'Your invite is here. I’ll send your first code by email.',
          );
          return;
        }
        setError(opened.message);
      }
      setStep({ kind: 'doors' });
    })();
    return () => {
      live = false;
    };
  }, [advance, enter, home, invite, kisa, router]);

  useEffect(() => {
    if (!heroDone) return;
    end.current?.scrollIntoView?.({ block: 'end', behavior: quick() ? 'auto' : 'smooth' });
    // `error` too: a refusal below the fold looks like a button that does nothing.
  }, [lines, step, typing, heroDone, error]);

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } finally {
      setBusy(false);
    }
  };

  const door = (said: string, then: () => Promise<void>) => {
    setHeroDone(true);
    you(said);
    void then();
  };

  // --- what this step needs from him ----------------------------------------

  let dock: ReactNode = null;

  switch (step.kind) {
    case 'loading':
    case 'wait':
    case 'doors':
      break;

    case 'inviteLink':
      dock = (
        <InviteLinkForm
          busy={busy}
          onRequest={() => {
            setJourney('waitlist');
            you('Join the waitlist');
            void enter(
              { kind: 'request' },
              'Good to have you. We’re letting people in a few at a time, so I’ll add you to the waitlist.',
              'What’s your email? Your activation code will come to it.',
            );
          }}
          onSubmit={(token) =>
            run(async () => {
              const r = await openInvite(token);
              if (!r.ok) return setError(r.message);
              you('Here’s my invite');
              await enter(
                { kind: 'invite', invite: token, masked: r.value.email },
                r.value.email
                  ? `That works. I’ll send your first code to ${r.value.email}.`
                  : 'That works. I’ll send your first code by email.',
              );
            })
          }
        />
      );
      break;

    case 'request':
      dock = (
        <WaitlistEmailForm
          busy={busy}
          onSubmit={(email) =>
            run(async () => {
              you(email);
              await enter({ kind: 'requestAge', email }, 'Thanks. How old are you?');
            })
          }
        />
      );
      break;

    case 'requestAge':
      dock = (
        <WaitlistAgeForm
          busy={busy}
          onSubmit={(age) =>
            run(async () => {
              you(String(age));
              await enter(
                { kind: 'requestPurpose', email: step.email, age },
                'And what brings you here?',
              );
            })
          }
        />
      );
      break;

    case 'requestPurpose':
      dock = (
        <div className="flex flex-col gap-2.5" role="group" aria-label="What brings you here">
          {PURPOSES.map((purpose) => (
            <button
              key={purpose.label}
              type="button"
              disabled={busy}
              className={cn(CARD, 'hover:bg-hover flex flex-col gap-0.5 text-left')}
              onClick={() =>
                run(async () => {
                  you(purpose.label);
                  await enter(
                    {
                      kind: 'requestContact',
                      email: step.email,
                      note: waitlistNote(step.age, purpose.label),
                    },
                    'Last one. What’s your name and mobile number?',
                  );
                })
              }
            >
              <span className="font-semibold">{purpose.label}</span>
              <span className="text-fg-2 text-sm">{purpose.hint}</span>
            </button>
          ))}
        </div>
      );
      break;

    case 'requestContact':
      dock = (
        <WaitlistContactForm
          busy={busy}
          email={step.email}
          onChangeEmail={() =>
            run(async () => {
              you('Change my email');
              await enter({ kind: 'request' }, 'No problem. What’s the right email?');
            })
          }
          onSubmit={({ name, mobile }) =>
            run(async () => {
              const r = await requestAccess({ name, mobile, email: step.email, note: step.note });
              if (!r.ok) return setError(r.message);
              you(name);
              const then = afterRequest(r.value, passcode);
              if (then.next === 'signin') {
                // The open beta (ADR 0011): approved already, and only with the passcode on.
                setPasscode(true);
                setJourney('signin');
              }
              await enter({ kind: then.next }, ...then.lines);
            })
          }
        />
      );
      break;

    case 'requested':
      dock = (
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={CHIP}
            disabled={busy}
            onClick={() =>
              run(async () => {
                const r = await getNotice();
                if (!r.ok) return setError(r.message);
                you('What is this exactly?');
                await kisa(r.value.notice);
              })
            }
          >
            What is this exactly?
          </button>
        </div>
      );
      break;

    case 'invite':
      dock = (
        <div className={cn(CARD, 'flex flex-col gap-3')}>
          <button
            type="button"
            className={BTN_GO_LG}
            disabled={busy}
            onClick={() =>
              run(async () => {
                const r = await redeemInvite(step.invite);
                if (!r.ok) return setError(r.message);
                you('Send my code');
                await enter(
                  { kind: 'code', email: '', needsEmail: true },
                  r.value.message,
                  'Type your email and the 6-digit code. It works once.',
                );
              })
            }
          >
            Send my code
          </button>
          <NoKyc />
        </div>
      );
      break;

    case 'signin':
      dock = (
        <SignInForm
          busy={busy}
          passcode={passcode}
          onSubmit={(email) =>
            run(async () => {
              if (passcode) {
                you(email);
                await enter(
                  { kind: 'code', email, needsEmail: false },
                  'Type the activation code you were given.',
                );
                return;
              }
              const r = await sendCode(email);
              if (!r.ok) return setError(r.message);
              you(email);
              await enter(
                { kind: 'code', email, needsEmail: false },
                r.value.message,
                'It’s 6 digits and works once. Type it in the boxes.',
              );
            })
          }
        />
      );
      break;

    case 'code':
      dock = (
        <CodeForm
          key={`${step.email}-${step.needsEmail}`}
          busy={busy}
          passcode={passcode}
          email={step.email}
          needsEmail={step.needsEmail}
          onResend={
            step.email
              ? () =>
                  run(async () => {
                    const r = await sendCode(step.email);
                    if (!r.ok) return setError(r.message);
                    you('Didn’t get it?');
                    await kisa(r.value.message);
                  })
              : undefined
          }
          onSubmit={(email, code) =>
            run(async () => {
              const r = await verifyCode(email, code);
              if (!r.ok) {
                setError(signInRefusal(r, passcode));
                return;
              }
              you('Code entered');
              setSignedIn(true);
              if (r.value === 'done') {
                await kisa('You’re in.');
                router.replace(home);
                return;
              }
              await kisa('You’re in. Nice to meet you.');
              await advance(r.value);
            })
          }
        />
      );
      break;

    case 'notice':
      dock = (
        <div
          className={cn(CARD_LIFT, 'flex flex-col gap-4')}
          aria-label="Where you are"
          role="region"
        >
          <div className="flex items-center justify-between gap-3">
            <h3 className="font-display text-lg font-bold">Where you are</h3>
            <span className={BADGE_WARN}>Beta</span>
          </div>
          <p className="font-display text-xl font-semibold leading-snug tracking-[-0.01em]">
            {step.notice.notice}
          </p>
          <ul className="flex flex-col gap-3">
            <Fact mark="₹">{step.notice.realMoney}</Fact>
            <Fact mark="!">
              Some parts are still being built. I’ll say “coming later” when something isn’t ready.
            </Fact>
          </ul>
          <button
            type="button"
            className={BTN_GO_LG}
            disabled={busy}
            onClick={() =>
              run(async () => {
                const r = await markNoticeViewed();
                if (!r.ok) return setError(r.message);
                you('Got it');
                await advance('terms');
              })
            }
          >
            Got it
          </button>
        </div>
      );
      break;

    case 'terms':
      dock = (
        <TermsForm
          terms={step.terms}
          busy={busy}
          onAccept={() =>
            run(async () => {
              const r = await acceptTerms(step.terms.version);
              if (!r.ok) return setError(r.message);
              you('I agree to the terms');
              await advance(r.value);
            })
          }
        />
      );
      break;

    case 'decide':
      dock = (
        <DecideForm
          answers={step.copy.answers}
          busy={busy}
          onPick={(answer) =>
            run(async () => {
              const r = await answerDecide(answer);
              if (!r.ok) return setError(r.message);
              setDecided(answer);
              you(DECIDE_LABELS[answer] ?? answer);
              const reply = DECIDE_INFO[answer]?.reply;
              if (reply) await kisa(reply);
              await advance('done');
            })
          }
        />
      );
      break;

    case 'money':
      dock = (
        <MoneyForm
          account={step.account}
          busy={busy}
          onStart={(rupees) =>
            run(async () => {
              let account = step.account;
              if (rupees * 100 !== account.startingPaise) {
                const r = await setStartingAmount(rupees);
                if (!r.ok) return setError(r.message);
                account = r.value;
              }
              you(inr(account.startingPaise));
              await kisa('Your paper account is ready.');
              push('card', <AccountReady account={account} decided={decided} />);
              await sleep(600);
              const config = await getPushConfig();
              await enter(
                { kind: 'phone', config: config.ok ? config.value : null },
                'Last thing, and it’s optional.',
                'Put me on your phone and I can tell you when a trade fills, a stop is hit or a limit pauses you.',
              );
            })
          }
        />
      );
      break;

    case 'phone':
      dock = (
        <PhoneForm
          config={step.config}
          busy={busy}
          onAllow={() =>
            run(async () => {
              you('Allow alerts');
              if (step.config === null) {
                await kisa(
                  'I couldn’t check this device just now. You can set alerts up later in Settings.',
                );
              } else {
                const outcome = await turnOnAlerts(step.config);
                if (outcome.kind === 'on') {
                  await kisa(
                    'Alerts on. I’ll only message you about your own trades: fills, stops and limits.',
                  );
                } else if (outcome.kind === 'denied') {
                  await kisa('No alerts, then. You can turn them on later in Settings.');
                } else {
                  await kisa(outcome.message);
                }
              }
              await enter(
                { kind: 'finish' },
                'When you’re ready, I’ll draft your first trade. You check it, and only your slide places it.',
              );
            })
          }
          onSkip={() =>
            run(async () => {
              await recordPushPermission('dismissed');
              you('Skip for now');
              await kisa('No problem. You can set it up later in Settings.');
              await enter(
                { kind: 'finish' },
                'When you’re ready, I’ll draft your first trade. You check it, and only your slide places it.',
              );
            })
          }
        />
      );
      break;

    case 'finish':
      dock = (
        <div className="flex flex-col gap-2.5">
          <button
            type="button"
            className={BTN_GO_LG}
            onClick={() => router.replace('/trade/ticket')}
          >
            Place my first paper trade
          </button>
          <button type="button" className={BTN_GHOST} onClick={() => router.replace(home)}>
            Go to my home first
          </button>
          {decided && DECIDE_INFO[decided] ? (
            <p className="text-fg-3 text-center text-xs">{DECIDE_INFO[decided].home}</p>
          ) : null}
        </div>
      );
      break;
  }

  const names = JOURNEYS[journey];
  const progress = Math.max(1, Math.min(shownStep, names.length));

  return (
    <div className="bg-bg min-h-dvh">
      <header className="bg-bg/85 border-line sticky top-0 z-30 flex items-center gap-4 border-b px-4 py-3 backdrop-blur sm:px-6">
        <span className="font-display flex items-center gap-2 text-[17px] font-bold">
          <Kisa size={28} />
          Fortitude
          <span className="bg-kisa-soft text-kisa-deep rounded-full px-2 py-0.5 text-[11px] font-semibold">
            Paper
          </span>
        </span>
        <div
          className="ml-auto flex max-w-[280px] flex-1 gap-1"
          role="progressbar"
          aria-label="Setup progress"
          aria-valuemin={1}
          aria-valuemax={names.length}
          aria-valuenow={progress}
          aria-valuetext={names[progress - 1]}
        >
          {names.map((n, i) => (
            <i
              key={n}
              className={cn(
                'h-1.5 flex-1 rounded-full transition-colors',
                i < progress ? 'bg-kisa' : 'bg-paper-2',
              )}
            />
          ))}
        </div>
        <span
          className="text-fg-3 min-w-[34px] text-right text-xs font-semibold"
          title={names[progress - 1]}
        >
          {step.kind === 'requested' ? 'Done' : `${progress}/${names.length}`}
        </span>
      </header>

      <main className="mx-auto w-full max-w-[640px] px-5 pb-44 pt-2">
        <Hero
          done={heroDone}
          doors={step.kind === 'doors'}
          passcode={passcode}
          onInvite={() =>
            door('I have an invite code', () =>
              enter(
                { kind: 'inviteLink' },
                'Lovely. Your invite came by email as a link. Open it on this device, or paste it here.',
              ),
            )
          }
          onRequest={() => {
            setJourney('waitlist');
            door('Join the waitlist', () =>
              enter(
                { kind: 'request' },
                'Good to have you. We’re letting people in a few at a time, so I’ll add you to the waitlist.',
                'What’s your email? Your activation code will come to it.',
              ),
            );
          }}
          onSignIn={() => {
            setJourney('signin');
            door('Sign in', () =>
              enter(
                { kind: 'signin' },
                passcode
                  ? 'Your email, and the activation code you were given.'
                  : 'Your email, and I’ll send you a 6-digit code. No password to remember.',
              ),
            );
          }}
        />

        <div className="mt-4 flex flex-col gap-3" aria-live="polite">
          {lines.map((line) =>
            line.from === 'kisa' ? (
              <FromKisa key={line.id}>{line.body}</FromKisa>
            ) : line.from === 'you' ? (
              <div
                key={line.id}
                className="bg-fg animate-rise max-w-[78%] self-end rounded-[20px] rounded-br-md px-4 py-3 text-[15px] text-white"
              >
                {line.body}
              </div>
            ) : (
              <div key={line.id} className="animate-rise">
                {line.body}
              </div>
            ),
          )}
          {typing ? (
            <div className="flex items-end gap-2.5">
              <Kisa size={34} className="shrink-0" />
              <div
                className="bg-raised border-line flex gap-1 rounded-[20px] rounded-bl-md border px-4 py-3.5"
                aria-label="Kisa is typing"
                role="status"
              >
                {[0, 1, 2].map((d) => (
                  <i
                    key={d}
                    className="bg-fg-3 size-1.5 animate-pulse rounded-full"
                    style={{ animationDelay: `${d * 150}ms` }}
                  />
                ))}
              </div>
            </div>
          ) : null}
        </div>

        {dock ? <div className="animate-rise mt-5">{dock}</div> : null}
        {error ? (
          <p role="alert" className="text-down mt-3 text-sm font-medium">
            {error}
          </p>
        ) : null}
        <div ref={end} className="scroll-mb-28" />
      </main>

      {/* Not while a code is being asked for: whatever is typed there would be echoed into the chat. */}
      {heroDone && step.kind !== 'code' ? (
        <AskKisa signedIn={signedIn} onYou={you} kisa={kisa} />
      ) : null}
    </div>
  );
}

// --- pieces -----------------------------------------------------------------

// Two columns from 420px. Held in constants so the class sorter, whose order for this variant depends on which
// files it saw first, leaves them alone.
const TWO_UP_3 = 'grid grid-cols-1 gap-3 min-[420px]:grid-cols-2';
const TWO_UP_2_5 = 'grid grid-cols-1 gap-2.5 min-[420px]:grid-cols-2';

function Hero({
  done,
  doors,
  passcode,
  onInvite,
  onRequest,
  onSignIn,
}: {
  done: boolean;
  doors: boolean;
  passcode: boolean;
  onInvite: () => void;
  onRequest: () => void;
  onSignIn: () => void;
}) {
  return (
    <section className={cn('text-center transition-all', done ? 'pb-1.5 pt-5' : 'pb-7 pt-14')}>
      <div
        className={cn(
          'relative mx-auto grid place-items-center rounded-full transition-all',
          'bg-[radial-gradient(circle,var(--color-kisa-soft)_0%,transparent_70%)]',
          done ? 'mb-2.5 size-[72px]' : 'mb-5 size-[148px]',
        )}
      >
        <span
          aria-hidden="true"
          className="border-kisa motion-safe:animate-ping-soft absolute inset-[14%] rounded-full border-2 opacity-0"
        />
        <Kisa
          size={done ? 72 : 148}
          label="Kisa, a four-leaf clover, smiling"
          className="motion-safe:animate-bob"
        />
      </div>
      <h1
        className={cn(
          'font-display font-bold tracking-[-0.02em]',
          done ? 'text-[26px]' : 'text-[clamp(34px,8vw,48px)]',
        )}
      >
        Hi, I’m Kisa
      </h1>
      {done ? null : (
        <>
          <p className="text-fg-2 mx-auto mt-3 max-w-[420px] text-[17px]">
            I’ll help you practise trading gold, silver, oil and US stocks with virtual rupees.
            Fortitude is in beta and we’re letting people in a few at a time. Setup takes about five
            minutes.
          </p>
          <p className="text-fg-3 mx-auto mt-2 max-w-[420px] text-sm">
            Paper trading only: no real money, and nothing here is advice.
          </p>
          {doors ? (
            <>
              <div className="mt-7 flex flex-wrap justify-center gap-2.5">
                <button
                  type="button"
                  className={cn(BTN_GO_LG, 'min-w-[220px]')}
                  onClick={onRequest}
                >
                  Join the waitlist
                </button>
                {/* With the beta passcode on nobody is emailed an invite link, so a code means sign in. */}
                <button
                  type="button"
                  className={cn(BTN_GHOST, 'min-h-14 min-w-[220px] text-base')}
                  onClick={passcode ? onSignIn : onInvite}
                >
                  {passcode ? 'I have an activation code' : 'I have an invite code'}
                </button>
              </div>
              <p className="text-fg-3 mt-3.5 text-sm">
                Been here before?{' '}
                <button type="button" className={LINKISH} onClick={onSignIn}>
                  Sign in
                </button>{' '}
                with your email.
              </p>
            </>
          ) : (
            <p className="text-fg-3 mt-7 text-sm">One moment…</p>
          )}
        </>
      )}
    </section>
  );
}

function FromKisa({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-end gap-2.5">
      <Kisa size={34} className="shrink-0" />
      <div className="bg-raised border-line animate-rise max-w-[calc(100%-64px)] rounded-[20px] rounded-bl-md border px-4 py-3 text-[15px] leading-normal">
        {children}
      </div>
    </div>
  );
}

function Fact({ mark, children }: { mark: string; children: ReactNode }) {
  return (
    <li className="text-fg-2 grid grid-cols-[28px_1fr] gap-2.5 text-[15px] leading-snug">
      <span
        aria-hidden="true"
        className="bg-kisa-soft text-kisa-deep grid size-7 place-items-center rounded-[9px] text-[13px] font-bold"
      >
        {mark}
      </span>
      <span>{children}</span>
    </li>
  );
}

function NoKyc() {
  return (
    <div className="flex flex-wrap gap-1.5">
      <span className={BADGE_PLAIN}>No KYC</span>
      <span className={BADGE_PLAIN}>No documents</span>
      <span className={BADGE_PLAIN}>No bank details</span>
    </div>
  );
}

function Field({ label, id, children }: { label: string; id: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-fg-2 text-sm font-semibold">
        {label}
      </label>
      {children}
    </div>
  );
}

const validEmail = (v: string) => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v.trim());

function InviteLinkForm({
  busy,
  onSubmit,
  onRequest,
}: {
  busy: boolean;
  onSubmit: (token: string) => void;
  onRequest: () => void;
}) {
  const [text, setText] = useState('');
  const [bad, setBad] = useState(false);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const token = inviteToken(text);
    if (token === null) return setBad(true);
    onSubmit(token);
  };
  return (
    <form onSubmit={submit} className={cn(CARD, 'flex flex-col gap-4')} noValidate>
      <Field label="Your invite link" id="invite-link">
        <input
          id="invite-link"
          className={INPUT}
          spellCheck={false}
          autoComplete="off"
          placeholder="Paste the link from your invite email"
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setBad(false);
          }}
        />
      </Field>
      {bad ? (
        <p className="text-down text-sm font-medium">
          That doesn’t look like an invite link. Copy the whole link from the email.
        </p>
      ) : null}
      <button type="submit" className={BTN_GO_LG} disabled={busy || !text.trim()}>
        Use my invite
      </button>
      <p className="text-fg-3 text-center text-xs">Each invite works once.</p>
      <p className="text-center text-sm">
        No invite?{' '}
        <button type="button" className={LINKISH} onClick={onRequest}>
          Join the waitlist
        </button>
      </p>
    </form>
  );
}

function WaitlistEmailForm({
  busy,
  onSubmit,
}: {
  busy: boolean;
  onSubmit: (email: string) => void;
}) {
  const [email, setEmail] = useState('');
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (validEmail(email)) onSubmit(email.trim());
  };
  return (
    <form onSubmit={submit} className={cn(CARD, 'flex flex-col gap-4')} noValidate>
      <Field label="Your email" id="req-email">
        <input
          id="req-email"
          className={INPUT}
          type="email"
          inputMode="email"
          autoComplete="email"
          placeholder="you@example.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </Field>
      <button type="submit" className={BTN_GO_LG} disabled={busy || !validEmail(email)}>
        Continue
      </button>
      <p className="text-fg-3 text-center text-xs">
        We use your answers to decide who to let in next, and to send you your code.
      </p>
    </form>
  );
}

function WaitlistAgeForm({ busy, onSubmit }: { busy: boolean; onSubmit: (age: number) => void }) {
  const [text, setText] = useState('');
  const age = parseAge(text);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (age !== null) onSubmit(age);
  };
  return (
    <form onSubmit={submit} className={cn(CARD, 'flex flex-col gap-4')} noValidate>
      <Field label="Your age" id="req-age">
        <input
          id="req-age"
          className={INPUT}
          inputMode="numeric"
          autoComplete="off"
          placeholder="In years"
          value={text}
          onChange={(e) => setText(e.target.value.replace(/\D/g, '').slice(0, 3))}
        />
      </Field>
      <button type="submit" className={BTN_GO_LG} disabled={busy || age === null}>
        Continue
      </button>
    </form>
  );
}

function WaitlistContactForm({
  busy,
  email,
  onChangeEmail,
  onSubmit,
}: {
  busy: boolean;
  email: string;
  onChangeEmail: () => void;
  onSubmit: (body: { name: string; mobile: string }) => void;
}) {
  const [name, setName] = useState('');
  const [mobile, setMobile] = useState('');
  const [asked, setAsked] = useState(false);
  const nameOk = name.trim().length >= 2;
  const number = indianMobile(mobile);
  // The button stays live: a greyed-out one never says what is missing.
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setAsked(true);
    if (nameOk && number) onSubmit({ name: name.trim(), mobile: number });
  };
  return (
    <form onSubmit={submit} className={cn(CARD, 'flex flex-col gap-4')} noValidate>
      <Field label="Your name" id="req-name">
        <input
          id="req-name"
          className={INPUT}
          autoComplete="name"
          value={name}
          aria-invalid={asked && !nameOk}
          aria-describedby={asked && !nameOk ? 'req-name-bad' : undefined}
          onChange={(e) => setName(e.target.value)}
        />
        {asked && !nameOk ? (
          <p id="req-name-bad" role="alert" className="text-down text-sm font-medium">
            Enter your name.
          </p>
        ) : null}
      </Field>
      <Field label="Mobile number" id="req-mobile">
        <div className="flex items-center gap-2">
          <span className="border-line-faint bg-bg text-fg-2 rounded-[16px] border-[1.5px] px-3 py-3 font-semibold">
            +91
          </span>
          <input
            id="req-mobile"
            className={INPUT}
            type="tel"
            inputMode="numeric"
            autoComplete="tel-national"
            placeholder="98765 43210"
            value={mobile}
            aria-invalid={asked && !number}
            aria-describedby={asked && !number ? 'req-mobile-bad' : undefined}
            // Long enough for a pasted "0091 98765 43210"; `indianMobile` tidies it.
            onChange={(e) => setMobile(e.target.value.replace(/[^\d\s]/g, '').slice(0, 18))}
          />
        </div>
        {asked && !number ? (
          <p id="req-mobile-bad" role="alert" className="text-down text-sm font-medium">
            Enter a 10-digit Indian mobile number, like 98765 43210.
          </p>
        ) : null}
      </Field>
      <button type="submit" className={BTN_GO_LG} disabled={busy}>
        Join the waitlist
      </button>
      <p className="text-fg-3 text-center text-xs">
        Joining as {email}.{' '}
        <button type="button" className={LINKISH} disabled={busy} onClick={onChangeEmail}>
          Change
        </button>
      </p>
    </form>
  );
}

function SignInForm({
  busy,
  passcode,
  onSubmit,
}: {
  busy: boolean;
  passcode: boolean;
  onSubmit: (email: string) => void;
}) {
  const [email, setEmail] = useState('');
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (validEmail(email)) onSubmit(email.trim());
  };
  return (
    <form onSubmit={submit} className={cn(CARD, 'flex flex-col gap-4')} noValidate>
      <div
        className="flex flex-wrap items-center gap-2"
        role="radiogroup"
        aria-label="Send my code by"
      >
        <button type="button" role="radio" aria-checked="true" className={CHIP}>
          Email
        </button>
        <button
          type="button"
          role="radio"
          aria-checked="false"
          aria-disabled="true"
          disabled
          className={CHIP}
        >
          Mobile <span className={BADGE_WARN}>Coming later</span>
        </button>
      </div>
      <Field label="Your email" id="email">
        <input
          id="email"
          name="email"
          className={INPUT}
          type="email"
          inputMode="email"
          autoComplete="email"
          placeholder="you@example.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </Field>
      <button type="submit" className={BTN_GO_LG} disabled={busy || !validEmail(email)}>
        {passcode ? 'Continue' : 'Send my code'}
      </button>
      <NoKyc />
      {passcode ? null : (
        <p className="text-fg-3 text-xs">The code goes only to the address you give.</p>
      )}
    </form>
  );
}

function CodeForm({
  busy,
  passcode,
  email: given,
  needsEmail,
  onSubmit,
  onResend,
}: {
  busy: boolean;
  passcode: boolean;
  email: string;
  needsEmail: boolean;
  onSubmit: (email: string, code: string) => void;
  onResend?: () => void;
}) {
  // The code-entry logic is main's, unchanged: one field, Continue sends it.
  // Only the look follows the design.
  const [email, setEmail] = useState(given);
  const [code, setCode] = useState('');
  // The passcode is a secret: dots by default, with a show toggle for a mistyped one.
  const [shown, setShown] = useState(false);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const typed = passcode ? code.trim() : code;
    if (email.trim() && (passcode ? typed.length >= 6 : typed.length === 6)) {
      onSubmit(email.trim(), typed);
    }
  };
  return (
    <div className={cn(CARD, 'flex flex-col gap-4')}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        {needsEmail ? (
          <Field label="Your email" id="code-email">
            <input
              id="code-email"
              name="email"
              className={INPUT}
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
        ) : null}
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between gap-3">
            <label htmlFor="code" className="text-fg-2 text-sm font-semibold">
              {passcode ? 'Activation code' : 'Your code'}
            </label>
            {given && !passcode ? (
              <span className="text-fg-3 truncate text-xs">Sent to {given}</span>
            ) : null}
          </div>
          <div className="relative">
            <input
              id="code"
              name={passcode ? 'beta-passcode' : 'code'}
              {...(passcode
                ? {
                    type: shown ? 'text' : 'password',
                    inputMode: 'text' as const,
                    autoComplete: 'off',
                    autoCapitalize: 'none',
                    autoCorrect: 'off',
                    spellCheck: false,
                    maxLength: 64,
                    'data-1p-ignore': true,
                    'data-lpignore': 'true',
                    onChange: (e: ChangeEvent<HTMLInputElement>) =>
                      setCode(e.target.value.slice(0, 64)),
                  }
                : {
                    inputMode: 'numeric' as const,
                    autoComplete: 'one-time-code',
                    pattern: '[0-9]{6}',
                    maxLength: 6,
                    onChange: (e: ChangeEvent<HTMLInputElement>) =>
                      setCode(e.target.value.replace(/\D/g, '').slice(0, 6)),
                  })}
              required
              value={code}
              className={cn(
                INPUT,
                passcode
                  ? 'min-h-[66px] pl-[72px] pr-[72px] text-center text-lg'
                  : 'font-display min-h-[66px] text-center text-[28px] font-bold tracking-[0.34em]',
              )}
            />
            {passcode ? (
              <button
                type="button"
                aria-pressed={shown}
                onClick={() => setShown((v) => !v)}
                className="text-fg-2 absolute right-3 top-1/2 min-h-11 -translate-y-1/2 rounded-full px-3 text-sm font-semibold"
              >
                {shown ? 'Hide' : 'Show'}
              </button>
            ) : null}
          </div>
        </div>
        <button type="submit" className={BTN_GO_LG} disabled={busy}>
          Continue
        </button>
        {passcode ? null : (
          <p className="text-fg-3 text-center text-xs">No password to remember or lose.</p>
        )}
      </form>
      {onResend ? (
        <button
          type="button"
          onClick={onResend}
          disabled={busy}
          className={cn(LINKISH, passcode ? 'text-fg-3 text-xs' : 'text-sm')}
        >
          {passcode ? 'Staff sign-in: email me a code instead' : 'Didn’t get it? Send a new code'}
        </button>
      ) : null}
      <p className="text-fg-3 text-xs">
        Type the code only here. Anyone who asks for it in a chat isn’t us.
      </p>
    </div>
  );
}

function TermsForm({
  terms,
  busy,
  onAccept,
}: {
  terms: Terms;
  busy: boolean;
  onAccept: () => void;
}) {
  const [ticked, setTicked] = useState(false);
  return (
    <div className={cn(CARD, 'flex flex-col gap-4')} role="region" aria-label="Terms and risk">
      <div className="flex items-center justify-between gap-3">
        <h3 className="font-display text-lg font-bold">Terms and risk</h3>
        <span className={BADGE_PLAIN}>{termsTitle(terms.version)}</span>
      </div>
      <div
        tabIndex={0}
        aria-label="Terms"
        className="border-line bg-bg text-fg-2 flex max-h-64 flex-col gap-2.5 overflow-y-auto rounded-[16px] border p-4 text-[15px] leading-relaxed"
      >
        {terms.paragraphs.map((p, i) => (
          <p key={i}>{p}</p>
        ))}
      </div>
      <label className="flex min-h-11 cursor-pointer items-center gap-2.5 text-[15px] font-medium">
        <input
          type="checkbox"
          className="accent-fg size-5"
          checked={ticked}
          onChange={(e) => setTicked(e.target.checked)}
        />
        I have read and accept these terms
      </label>
      <button type="button" className={BTN_GO_LG} disabled={busy || !ticked} onClick={onAccept}>
        I agree
      </button>
      <p className="text-fg-3 text-center text-xs">
        Agreed once. We keep a record of the version you agreed to. Re-read it any time in Settings.
      </p>
    </div>
  );
}

function DecideForm({
  answers,
  busy,
  onPick,
}: {
  answers: string[];
  busy: boolean;
  onPick: (answer: string) => void;
}) {
  const [pick, setPick] = useState<string | null>(null);
  const confirm = useRef<HTMLButtonElement>(null);
  // The note under the cards pushes the button down; bring it back above the ask bar.
  useEffect(() => {
    if (pick)
      confirm.current?.scrollIntoView?.({
        block: 'nearest',
        behavior: quick() ? 'auto' : 'smooth',
      });
  }, [pick]);
  const info = pick ? DECIDE_INFO[pick] : undefined;
  const label = pick ? (DECIDE_LABELS[pick] ?? pick) : null;
  return (
    <div className="flex flex-col gap-4">
      <div className={TWO_UP_3} role="radiogroup" aria-label="How you decide">
        {answers.map((answer) => {
          const about = DECIDE_INFO[answer];
          return (
            <button
              key={answer}
              type="button"
              role="radio"
              aria-checked={pick === answer}
              onClick={() => setPick(answer)}
              className={cn(
                'bg-raised text-fg rounded-card shadow-card flex min-h-[148px] flex-col gap-3 border-[1.5px] p-[18px] text-left transition',
                'hover:border-kisa hover:shadow-lift hover:-translate-y-0.5',
                pick === answer ? 'border-fg ring-fg ring-2' : 'border-line',
              )}
            >
              <span
                className={cn(
                  'grid size-[46px] place-items-center rounded-[14px]',
                  about?.tone === 'kisa'
                    ? 'bg-kisa-soft text-kisa-deep'
                    : about?.tone === 'go'
                      ? 'bg-info-bg text-go'
                      : about?.tone === 'amber'
                        ? 'bg-warn-bg text-amber'
                        : 'bg-paper-2 text-fg',
                )}
              >
                {decideIcon(answer)}
              </span>
              <span className="font-display text-[17px] font-bold tracking-[-0.01em]">
                {DECIDE_LABELS[answer] ?? answer}
              </span>
              {about ? (
                <span className="text-fg-2 text-[13px] leading-snug">{about.line}</span>
              ) : null}
              {about?.soon ? (
                <span className={cn(BADGE_WARN, 'self-start')}>Coming later</span>
              ) : null}
            </button>
          );
        })}
      </div>
      {info ? (
        <div className="bg-kisa-soft rounded-[16px] p-4 text-sm">
          <div className={cn(LABEL, 'text-kisa-deep')}>What this changes</div>
          <div className="mt-1.5 grid grid-cols-[88px_1fr] gap-2">
            <span className="text-fg-2 font-semibold">Home</span>
            <span>{info.home}</span>
          </div>
        </div>
      ) : null}
      <button
        type="button"
        ref={confirm}
        className={cn(BTN_GO_LG, 'scroll-mb-28')}
        disabled={busy || pick === null}
        onClick={() => pick && onPick(pick)}
      >
        {label ? `Use ${label.toLowerCase()}` : 'Pick one'}
      </button>
    </div>
  );
}

function MoneyForm({
  account,
  busy,
  onStart,
}: {
  account: PaperAccount;
  busy: boolean;
  onStart: (rupees: number) => void;
}) {
  const [rupees, setRupees] = useState(Math.floor(account.startingPaise / 100));
  const amounts: number[] = [...AMOUNTS_RUPEES];
  const current = Math.floor(account.startingPaise / 100);
  if (!amounts.includes(current)) amounts.push(current);
  amounts.sort((a, b) => a - b);
  // The api scales the default risk in proportion to the account
  // (`ApiConfig.risk_for`); this is that same division, for the preview only.
  const riskPaise = Math.floor((rupees * 100 * account.defaultRiskPaise) / account.startingPaise);
  return (
    <div
      className={cn(CARD_LIFT, 'flex flex-col gap-4')}
      role="region"
      aria-label="Your paper money"
    >
      <div className="flex items-center justify-between gap-3">
        <span className={LABEL}>Your paper money</span>
        <span className={BADGE_PLAIN}>Not real money</span>
      </div>
      <MoneyText paise={rupees * 100} whole size="xl" />
      <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Starting paper money">
        {amounts.map((a) => (
          <button
            key={a}
            type="button"
            role="radio"
            aria-checked={a === rupees}
            className={cn(CHIP, 'px-[18px] text-[15px] font-semibold')}
            onClick={() => setRupees(a)}
          >
            {inr(a * 100)}
          </button>
        ))}
      </div>
      <p className="text-fg-2 text-sm">
        Your limits follow it: most you can lose on one trade starts at{' '}
        <b className="text-down num">{inr(riskPaise)}</b>. You can tighten it any time on Your
        limits.
      </p>
      <button type="button" className={BTN_GO_LG} disabled={busy} onClick={() => onStart(rupees)}>
        Start with {inr(rupees * 100)}
      </button>
    </div>
  );
}

function AccountReady({ account, decided }: { account: PaperAccount; decided: string | null }) {
  return (
    <div
      className={cn(CARD_LIFT, 'flex flex-col gap-4')}
      role="region"
      aria-label="Your paper account"
    >
      <div>
        <div className="flex items-center justify-between gap-3">
          <span className={LABEL}>Your paper money</span>
          <span className={BADGE_PLAIN}>Not real money</span>
        </div>
        <h2 className="mt-3">
          <MoneyText paise={account.startingPaise} whole size="xl" />
          <span className="sr-only"> to practise with</span>
        </h2>
        <p className="text-fg-2 mt-1.5 text-sm" aria-hidden="true">
          to practise with. Live prices, virtual rupees.
        </p>
      </div>
      <div className="border-line grid grid-cols-2 border-t pt-4">
        <div>
          <div className={LABEL}>Per trade</div>
          <MoneyText
            paise={account.defaultRiskPaise}
            whole
            className="font-display text-down text-lg font-bold"
          />
        </div>
        <div className="border-line border-l pl-3.5">
          <div className={LABEL}>You decide by</div>
          <div className="font-display text-lg font-bold">
            {decided ? (DECIDE_LABELS[decided] ?? decided) : '—'}
          </div>
        </div>
      </div>
    </div>
  );
}

function PhoneForm({
  config,
  busy,
  onAllow,
  onSkip,
}: {
  config: PushConfig | null;
  busy: boolean;
  onAllow: () => void;
  onSkip: () => void;
}) {
  const [os, setOs] = useState<'ios' | 'android'>(config?.platform === 'ios' ? 'ios' : 'android');
  const steps =
    os === 'ios'
      ? [
          <>
            Open this page in <b>Safari</b> and tap <b>Share</b>.
          </>,
          <>
            Tap <b>Add to Home Screen</b>.
          </>,
          <>
            Open Fortitude from your home screen, then tap <b>Allow alerts</b>.
          </>,
        ]
      : [
          <>
            In <b>Chrome</b>, tap the <b>⋮</b> menu.
          </>,
          <>
            Tap <b>Install app</b> (or Add to Home screen).
          </>,
          <>
            Open Fortitude from your home screen, then tap <b>Allow alerts</b>.
          </>,
        ];
  return (
    <div className={cn(CARD, 'flex flex-col gap-4')} role="region" aria-label="On your phone">
      <div className="flex items-center justify-between gap-3">
        <h3 className="font-display text-lg font-bold">On your phone</h3>
        <span className={BADGE_PLAIN}>Optional</span>
      </div>
      <div className="flex gap-2" role="radiogroup" aria-label="Your phone">
        {(['ios', 'android'] as const).map((v) => (
          <button
            key={v}
            type="button"
            role="radio"
            aria-checked={os === v}
            className={CHIP}
            onClick={() => setOs(v)}
          >
            {v === 'ios' ? 'iPhone' : 'Android'}
          </button>
        ))}
      </div>
      <ol className="text-fg-2 flex list-decimal flex-col gap-2 pl-5 text-[15px]">
        {steps.map((s, i) => (
          <li key={i}>{s}</li>
        ))}
      </ol>
      <p className="text-fg-3 text-xs">
        {config?.message ??
          (os === 'ios'
            ? 'iPhones need iOS 16.4 or later, and alerts only work once Fortitude is on your home screen.'
            : 'Alerts work in Chrome straight away. Installing keeps me one tap away.')}
      </p>
      <div className={TWO_UP_2_5}>
        <button type="button" className={BTN_GO} disabled={busy} onClick={onAllow}>
          Allow alerts
        </button>
        <button type="button" className={BTN_GHOST} disabled={busy} onClick={onSkip}>
          Skip for now
        </button>
      </div>
    </div>
  );
}

/**
 * The ask box under the conversation. Kisa answers from a few fixed lines; no
 * model is called and nothing typed here is kept or sent, except the "real
 * money" question, whose answer is the api's own sentence.
 */
function AskKisa({
  signedIn,
  onYou,
  kisa,
}: {
  signedIn: boolean;
  onYou: (text: string) => void;
  kisa: (...said: ReactNode[]) => Promise<void>;
}) {
  const [text, setText] = useState('');
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const v = text.trim();
    setText('');
    if (!v) return;
    if (CODE_LIKE.test(v)) {
      onYou('••• •••');
      await kisa(
        <>
          <b>Type codes only in the boxes, never in a chat, including this one.</b> I didn’t keep
          it. Anyone who asks for your code in a chat isn’t us.
        </>,
      );
      return;
    }
    onYou(v);
    if (REAL_MONEY_Q.test(v)) {
      const r = await getRealMoney();
      await kisa(r.ok ? r.value.message : 'Fortitude is paper trading only.');
      return;
    }
    await kisa(
      signedIn
        ? 'Good question. Let’s finish setting up first. I can’t answer questions in words yet; your home screen has the way around.'
        : 'Good question. Let’s get you in first. I can’t answer questions in words yet.',
    );
  };
  return (
    <form
      onSubmit={submit}
      autoComplete="off"
      className="bg-raised border-line shadow-lift fixed inset-x-4 bottom-4 z-20 mx-auto flex max-w-[600px] items-center gap-3 rounded-full border py-2 pl-5 pr-2"
    >
      <input
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Ask me something…"
        aria-label="Ask Kisa"
        className="text-fg placeholder:text-fg-3 focus-visible:outline-none! min-h-11 flex-1 bg-transparent text-base outline-none"
      />
      <button
        type="submit"
        aria-label="Send"
        className="bg-fg grid size-11 shrink-0 place-items-center rounded-full text-lg text-white"
      >
        ↑
      </button>
    </form>
  );
}
