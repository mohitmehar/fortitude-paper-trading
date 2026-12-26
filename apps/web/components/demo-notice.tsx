import { Callout } from '@fortitude/ui';

/**
 * The two honest states of a screen that has no api behind it yet.
 *
 * `DemoBadge` sits above invented figures, which are only ever drawn under
 * `FORTITUDE_FIXTURES=1`. `NotConnected` is what the same screen shows
 * otherwise: no figures at all, and a sentence that says why.
 */
export function DemoBadge({ className }: { className?: string }) {
  return (
    <Callout tone="warning" className={className}>
      Demo screen. Every figure here is made up to show the layout. It is not your account.
    </Callout>
  );
}

export function NotConnected({ what, className }: { what: string; className?: string }) {
  return (
    <Callout tone="info" className={className}>
      {what} is a demo and is not connected to your account yet, so it shows no figures.
    </Callout>
  );
}
