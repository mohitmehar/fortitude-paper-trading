import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { CurrentMandate } from '../components/agent/current-mandate';
import { isNotEnglishScript } from '../components/rules/composer';
import { deviceLabel } from '../lib/device';
import { demoCurrent, mandateDefaults } from '../lib/fixtures/agent';
import { prettyStamp } from '../lib/news-view';

const NOW = new Date('2026-11-17T06:00:00Z');

describe('device names', () => {
  it('reads a browser and system out of a user agent', () => {
    expect(
      deviceLabel(
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
      ),
    ).toBe('Chrome on Windows');
    expect(
      deviceLabel(
        'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36',
      ),
    ).toBe('Chrome on Android');
    expect(
      deviceLabel(
        'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605 Version/17 Mobile Safari/604',
      ),
    ).toBe('Safari on iPhone');
  });

  it('keeps a label already made, and never shows the server as a device', () => {
    expect(deviceLabel('Chrome on Windows')).toBe('Chrome on Windows');
    expect(deviceLabel('node')).toBe('A device we could not name');
    expect(deviceLabel('Unknown device')).toBe('A device we could not name');
    expect(deviceLabel(null)).toBe('A device we could not name');
  });
});

describe('the rule box language check', () => {
  it('passes English, numbers and rupee signs, and catches other scripts', () => {
    expect(isNotEnglishScript('Buy gold when it falls 2% in a day. Risk ₹500.')).toBe(false);
    expect(isNotEnglishScript('सोना 2% गिरे तो खरीदो')).toBe(true);
    expect(isNotEnglishScript('Buy gold जब it falls')).toBe(true);
  });
});

describe('source and time lines', () => {
  it('turns a machine date into words', () => {
    expect(prettyStamp('Our prices · 2026-11-19 01:13 IST')).toBe(
      'Our prices · 19 Nov, 1:13 am IST',
    );
    expect(prettyStamp('Our prices · 2026-11-19 13:05 IST')).toBe(
      'Our prices · 19 Nov, 1:05 pm IST',
    );
    expect(prettyStamp('No date here')).toBe('No date here');
  });
});

describe('the signed mandate badge', () => {
  const mandate = mandateDefaults();
  const render = (status: string) =>
    renderToStaticMarkup(
      <CurrentMandate
        mandate={mandate}
        current={{ ...demoCurrent(NOW), status }}
        now={NOW}
        onChange={() => undefined}
      />,
    );

  it('says Signed with days left when the api calls it signed', () => {
    const html = render('signed');
    expect(html).toContain('Signed');
    expect(html).toContain('days left');
    expect(html).not.toContain('Ended');
  });

  it('never says Ended and shows days left together', () => {
    const html = render('expired');
    expect(html).toContain('Ended');
    expect(html).not.toContain('days left');
  });
});
