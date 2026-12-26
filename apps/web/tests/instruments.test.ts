import { describe, expect, it } from 'vitest';

import { INSTRUMENTS, resolveInstrumentId, shortInstrumentName } from '../lib/instruments';

describe('instrument names', () => {
  it('gives every instrument a short name with no fund note in it', () => {
    for (const i of INSTRUMENTS) expect(i.plainName).not.toMatch(/[()]|tracks/i);
  });

  it('keeps what a fund-backed instrument follows as a separate note', () => {
    const silver = INSTRUMENTS.find((i) => i.id === 'silver');
    expect(silver?.plainName).toBe('Silver');
    expect(silver?.trackingNote).toBe('Follows the SLV silver fund');
    expect(INSTRUMENTS.find((i) => i.id === 'gold')?.trackingNote).toBeUndefined();
  });

  it('takes the fund note off a name the api sends', () => {
    expect(shortInstrumentName('Silver (tracks the SLV silver fund)')).toBe('Silver');
    expect(shortInstrumentName('Oil (tracks the USO oil fund)')).toBe('Oil');
    expect(shortInstrumentName('Gold')).toBe('Gold');
  });
});

describe('resolveInstrumentId', () => {
  it('accepts ids, symbols and the obvious aliases', () => {
    expect(resolveInstrumentId('crude')).toBe('crude');
    expect(resolveInstrumentId('oil')).toBe('crude');
    expect(resolveInstrumentId('OIL')).toBe('crude');
    expect(resolveInstrumentId('NVDAX')).toBe('nvdax');
    expect(resolveInstrumentId('nvidia')).toBe('nvdax');
    expect(resolveInstrumentId('xau')).toBe('gold');
    expect(resolveInstrumentId('banana')).toBeNull();
  });
});
