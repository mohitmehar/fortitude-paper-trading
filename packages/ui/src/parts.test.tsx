import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { Callout } from './callout';
import { LabelledRow } from './labelled-row';
import { Pill } from './pill';

describe('Pill', () => {
  it('carries its words and the protected tint', () => {
    const html = renderToStaticMarkup(<Pill tone="protected">Protected</Pill>);
    expect(html).toContain('Protected');
    expect(html).toContain('bg-protected-bg');
    expect(html).toContain('rounded-full');
  });
});

describe('Callout', () => {
  it('is a note, with a clock for warnings', () => {
    const html = renderToStaticMarkup(
      <Callout tone="warning" icon="clock">
        Could be more
      </Callout>,
    );
    expect(html).toContain('role="note"');
    expect(html).toContain('<svg');
    expect(html).toContain('bg-warn-bg');
  });
  it('has no icon by default', () => {
    expect(renderToStaticMarkup(<Callout>Hi</Callout>)).not.toContain('<svg');
  });
});

describe('LabelledRow', () => {
  it('is a dt/dd pair with a 120px key column', () => {
    const html = renderToStaticMarkup(
      <dl>
        <LabelledRow label="Size" mono>
          30
        </LabelledRow>
      </dl>,
    );
    expect(html).toContain('<dt');
    expect(html).toContain('grid-cols-[120px_1fr]');
    expect(html).toContain('num');
  });
});
