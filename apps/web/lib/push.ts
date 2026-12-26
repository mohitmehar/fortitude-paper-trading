/**
 * Turning alerts on in this browser (S09, the phone step of onboarding).
 *
 * The order is the one the api's routes expect: ask the browser, tell the api
 * what he answered (`/v1/push/permission`), and only on a yes register the
 * service worker, subscribe with the api's VAPID key and hand the subscription
 * to `/v1/push/subscriptions`, which sends "Alerts are on." to prove it works.
 *
 * Nothing here can place or change a trade: a push only ever opens a screen.
 */

import { recordPushPermission, subscribePush, type PushConfig } from '@/lib/api/onboarding';

export type AlertsOutcome =
  | { kind: 'on' }
  | { kind: 'denied' }
  | { kind: 'unsupported'; message: string }
  | { kind: 'failed'; message: string };

/** What this browser itself can do, before the api is asked anything. */
export function browserCanPush(): boolean {
  return (
    typeof window !== 'undefined' &&
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    'Notification' in window
  );
}

/** True when opened from the home screen, which iPhones need for alerts. */
export function runningInstalled(): boolean {
  if (typeof window === 'undefined') return false;
  const standalone = (navigator as Navigator & { standalone?: boolean }).standalone === true;
  return standalone || window.matchMedia('(display-mode: standalone)').matches;
}

function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const padded = (base64url + '='.repeat((4 - (base64url.length % 4)) % 4))
    .replace(/-/g, '+')
    .replace(/_/g, '/');
  const raw = atob(padded);
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
  return out;
}

const NOT_READY =
  'Alerts aren’t switched on for this app yet. You can turn them on later in Settings.';

export async function turnOnAlerts(config: PushConfig): Promise<AlertsOutcome> {
  if (!config.ready || !config.vapidPublicKey) return { kind: 'unsupported', message: NOT_READY };
  if (!config.pushPossible) {
    return { kind: 'unsupported', message: config.message ?? NOT_READY };
  }
  if (config.needsInstall && !runningInstalled()) {
    return { kind: 'unsupported', message: config.message ?? NOT_READY };
  }
  if (!browserCanPush()) {
    return {
      kind: 'unsupported',
      message: 'This browser can’t show alerts. Try Chrome or Safari.',
    };
  }

  const answer = await Notification.requestPermission();
  const state = answer === 'granted' ? 'granted' : answer === 'denied' ? 'denied' : 'dismissed';
  await recordPushPermission(state);
  if (state !== 'granted') return { kind: 'denied' };

  try {
    const registration = await navigator.serviceWorker.register('/sw.js');
    const subscription =
      (await registration.pushManager.getSubscription()) ??
      (await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: keyBytes(config.vapidPublicKey),
      }));
    const json = subscription.toJSON();
    const p256dh = json.keys?.p256dh;
    const auth = json.keys?.auth;
    if (!json.endpoint || !p256dh || !auth) {
      return { kind: 'failed', message: 'This browser didn’t give us a way to reach it.' };
    }
    const saved = await subscribePush({ endpoint: json.endpoint, keys: { p256dh, auth } });
    return saved.ok ? { kind: 'on' } : { kind: 'failed', message: saved.message };
  } catch {
    return {
      kind: 'failed',
      message: 'Alerts could not be turned on here. Try again in Settings.',
    };
  }
}
