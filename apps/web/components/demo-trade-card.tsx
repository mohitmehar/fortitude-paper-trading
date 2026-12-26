'use client';

import { useState } from 'react';

import { TradeCard, type TradeCardData } from '@fortitude/ui';

/**
 * A demo card's slide places nothing and says so, rather than going quiet or
 * claiming a placement. The real card, with a real slide, is the engine's.
 */
export function DemoTradeCard({
  card,
  defaultOpen,
}: {
  card: TradeCardData;
  defaultOpen?: boolean;
}) {
  const [note, setNote] = useState<string | undefined>();
  return (
    <TradeCard
      card={card}
      defaultOpen={defaultOpen}
      refusal={note}
      onApprove={() => setNote('Demo card: nothing was placed.')}
    />
  );
}
