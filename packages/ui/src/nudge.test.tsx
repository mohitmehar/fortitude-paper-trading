import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { KisaFace } from './kisa-face';
import { Nudge } from './nudge';

describe('Nudge', () => {
  it('keeps the three soft actions and hides the new parts unless asked', () => {
    const html = renderToStaticMarkup(<Nudge text="Third trade in an hour." />);
    for (const label of ['Go ahead', 'Wait 30 minutes', 'Cancel']) expect(html).toContain(label);
    expect(html).not.toContain('Fewer tips like this');
    expect(html).not.toContain('Why Kisa says this');
    expect(html).toContain('Standard wording.');
  });
  it('lists the reasons and offers "Fewer tips like this" when given a handler', () => {
    const html = renderToStaticMarkup(
      <Nudge
        text="Third trade in an hour."
        reasons={['Three trades in 60 minutes', 'Two were losses']}
        onFewer={() => undefined}
        source="ai"
      />,
    );
    expect(html).toContain('Why Kisa says this');
    expect(html).toContain('Two were losses');
    expect(html).toContain('Fewer tips like this');
    expect(html).not.toContain('Standard wording.');
  });
});

describe('KisaFace', () => {
  it('is decoration by default and an image when labelled', () => {
    expect(renderToStaticMarkup(<KisaFace />)).toContain('aria-hidden="true"');
    const named = renderToStaticMarkup(<KisaFace label="Kisa" mood="oh" />);
    expect(named).toContain('role="img"');
    expect(named).toContain('aria-label="Kisa"');
  });
});
