import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { AmberValue } from './amber-value';
import { SlideToConfirm } from './slide-to-confirm';
import { StopButton, StopLink } from './stop-button';

const noop = () => {};

describe('StopLink and StopButton', () => {
  it('is a real link with an accessible name', () => {
    const html = renderToStaticMarkup(<StopLink href="/stop" />);
    expect(html).toContain('<a ');
    expect(html).toContain('href="/stop"');
    expect(html).toContain('aria-label="STOP: pause everything"');
    expect(html).toContain('min-h-11');
  });
  it('is a real button on the STOP screen', () => {
    const html = renderToStaticMarkup(<StopButton />);
    expect(html).toContain('<button');
    expect(html).toContain('bg-stop');
  });
});

describe('SlideToConfirm', () => {
  it('is a real button, 56px tall', () => {
    const html = renderToStaticMarkup(<SlideToConfirm label="Slide to place" onConfirm={noop} />);
    expect(html).toMatch(/^<div><button/);
    expect(html).toContain('h-14');
    expect(html).not.toContain('disabled=""');
  });
  it('is natively disabled, with the reason, when told to be', () => {
    const html = renderToStaticMarkup(
      <SlideToConfirm label="x" disabled disabledReason="Confirm first." onConfirm={noop} />,
    );
    expect(html).toContain('disabled=""');
    expect(html).toContain('Confirm first.');
  });
});

describe('AmberValue', () => {
  it('is a tappable amber button until confirmed', () => {
    const html = renderToStaticMarkup(
      <AmberValue label="Why" confirmed={false} onConfirm={noop}>
        Gold fell 2%
      </AmberValue>,
    );
    expect(html).toContain('<button');
    expect(html).toContain('text-amber');
    expect(html).toContain('Tap to confirm');
  });
  it('reads as plain text once confirmed', () => {
    const html = renderToStaticMarkup(
      <AmberValue label="Why" confirmed onConfirm={noop}>
        Gold fell 2%
      </AmberValue>,
    );
    expect(html).not.toContain('<button');
    expect(html).not.toContain('amber');
  });
});
