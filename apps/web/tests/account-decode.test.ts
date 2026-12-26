import { describe, expect, it } from 'vitest';

import { decodeShellAccount } from '../lib/api/decode/trade';

/** `GET /v1/account` for a fresh ₹25,000 account with nothing open. */
const FRESH = {
  starting_paise: 2_500_000,
  balance_paise: 2_500_000,
  unrealised_paise: 0,
  equity_paise: 2_500_000,
  locked_margin_paise: 0,
  free_paise: 2_500_000,
  open_positions: 0,
};

describe('decodeShellAccount (the header pill reads this)', () => {
  it("keeps the api's own free and equity figures, with nothing taken off", () => {
    // The pill used to show ₹20,000 free here: 20% spare taken off by the app.
    expect(decodeShellAccount(FRESH)).toEqual({
      equityPaise: 2_500_000n,
      lockedPaise: 0n,
      freePaise: 2_500_000n,
      openPositions: 0,
    });
  });

  it('carries an open trade as the api states it', () => {
    const view = decodeShellAccount({
      ...FRESH,
      unrealised_paise: -200,
      equity_paise: 2_499_800,
      locked_margin_paise: 400_000,
      free_paise: 2_099_800,
      open_positions: 1,
    });
    expect(view?.freePaise).toBe(2_099_800n);
    expect(view?.equityPaise).toBe(2_499_800n);
  });

  it('refuses a body it cannot read rather than guessing', () => {
    expect(decodeShellAccount(null)).toBeNull();
    expect(decodeShellAccount([])).toBeNull();
    expect(decodeShellAccount({ ...FRESH, free_paise: '2500000' })).toBeNull();
    expect(decodeShellAccount({ ...FRESH, equity_paise: 2.5 })).toBeNull();
    expect(decodeShellAccount({ ...FRESH, open_positions: undefined })).toBeNull();
  });
});
