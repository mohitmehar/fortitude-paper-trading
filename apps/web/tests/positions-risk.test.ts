import { describe, expect, it } from 'vitest';

import { decodePositionList, decodePositionsRisk } from '../lib/api/decode/trade';

/**
 * S25's rupee figures at the stop come from the server (`loss_at_stop_paise`,
 * `distance_to_stop_paise`, `at_risk_if_all_stops_hit_paise`), never from
 * arithmetic in the browser. These pin how they are read.
 */
const row = {
  symbol: 'XAUTUSD',
  display_name: 'Gold',
  side: 'long',
  contracts: 3,
  average_entry: '4012.5',
  mark: '4013.0',
  mark_age_seconds: 2,
  unrealised_paise: -120,
  realised_paise: 0,
  leverage: 3,
  margin_paise: 150000,
  liquidation_price: '3300.1',
  margin_mode: 'isolated',
  stop_price: '3990.0',
  target_price: null,
  protected: true,
  opened_at: '2026-11-14T08:00:00Z',
  loss_at_stop_paise: 50000,
  distance_to_stop_paise: 4000,
};

describe('the loss at the stop, per position', () => {
  it('reads both figures as integer-paise strings', () => {
    const p = decodePositionList({ positions: [row] })?.[0];
    expect(p?.lossAtStopPaise).toBe('50000');
    expect(p?.distanceToStopPaise).toBe('4000');
  });

  it('keeps the sign: a negative loss is a stop that locks in a gain', () => {
    const p = decodePositionList({
      positions: [{ ...row, loss_at_stop_paise: -12000, distance_to_stop_paise: -500 }],
    })?.[0];
    expect(p?.lossAtStopPaise).toBe('-12000');
    expect(p?.distanceToStopPaise).toBe('-500');
  });

  it('is null when the server could not work it out, and when an older server omits it', () => {
    const nulls = decodePositionList({
      positions: [{ ...row, loss_at_stop_paise: null, distance_to_stop_paise: null }],
    })?.[0];
    expect(nulls?.lossAtStopPaise).toBeNull();
    expect(nulls?.distanceToStopPaise).toBeNull();
    const older: Record<string, unknown> = { ...row };
    delete older.loss_at_stop_paise;
    delete older.distance_to_stop_paise;
    const omitted = decodePositionList({ positions: [older] })?.[0];
    expect(omitted?.lossAtStopPaise).toBeNull();
  });

  it('refuses a float in either field', () => {
    expect(decodePositionList({ positions: [{ ...row, loss_at_stop_paise: 1.5 }] })).toBeNull();
    expect(
      decodePositionList({ positions: [{ ...row, distance_to_stop_paise: '40' }] }),
    ).toBeNull();
  });
});

describe('if every stop hit, for the account', () => {
  it('reads the server total', () => {
    expect(
      decodePositionsRisk({ positions: [row], at_risk_if_all_stops_hit_paise: 112000 }),
    ).toEqual({
      atRiskIfAllStopsHitPaise: '112000',
    });
  });

  it('is null when any loss is unknown, or the field is missing', () => {
    expect(decodePositionsRisk({ positions: [], at_risk_if_all_stops_hit_paise: null })).toEqual({
      atRiskIfAllStopsHitPaise: null,
    });
    expect(decodePositionsRisk({ positions: [] })).toEqual({ atRiskIfAllStopsHitPaise: null });
  });

  it('refuses a float or a negative total', () => {
    expect(decodePositionsRisk({ positions: [], at_risk_if_all_stops_hit_paise: 1.5 })).toBeNull();
    expect(decodePositionsRisk({ positions: [], at_risk_if_all_stops_hit_paise: -1 })).toBeNull();
  });
});
