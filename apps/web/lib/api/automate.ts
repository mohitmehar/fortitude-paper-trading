/**
 * Everything the Automate hub reads, from a server component.
 *
 * Five sources, each read on its own: a source that fails leaves its part of
 * the screen saying so, and the rest still renders. Nothing is computed from
 * them here beyond grouping - the hub shows what each source says.
 *
 * - `GET /v1/limits`          every run that is on (strategy, rule, agent),
 *                             its market and whether it is paused
 * - `GET /v1/rules`           his own rules and each one's gate
 * - `GET /v1/strategies`      the tested strategies on offer
 * - `GET /v1/agent/mandate`   whether the event agent is on, and its next event
 * - `GET /v1/positions`       his open trades, for "You, by hand"
 */

import { connection } from 'next/server';

import { AGENT_OPEN } from '../agent-open';
import { agentIsOn, decodeAgentStatus, type AgentStatus } from './decode/automate';
import { getLimits, getMarketplace, getPositions, getRules } from './server';
import { apiGet } from './transport';
import type { PositionRow } from './decode/trade';
import type { MarketplaceResponse } from '../wire/marketplace';
import type { MyRule } from '../wire/rules';
import type { LimitsResponse } from '../wire/trust';
import { unstable_rethrow } from 'next/navigation';

export type Read<T> = { ok: true; value: T } | { ok: false; error: unknown };

async function read<T>(load: () => Promise<T>): Promise<Read<T>> {
  try {
    return { ok: true, value: await load() };
  } catch (error) {
    unstable_rethrow(error);
    return { ok: false, error };
  }
}

export interface AutomateHub {
  limits: Read<LimitsResponse>;
  rules: Read<MyRule[]>;
  marketplace: Read<MarketplaceResponse>;
  agent: Read<AgentStatus>;
  positions: Read<PositionRow[]>;
  /** Whether the event agent is on right now (open to traders, signed, not past expiry). */
  agentOn: boolean;
}

export async function getAutomateHub(): Promise<AutomateHub> {
  const [allLimits, rules, marketplace, agent, positions] = await Promise.all([
    read(getLimits),
    read(getRules),
    read(getMarketplace),
    read(async () => decodeAgentStatus(await apiGet('/v1/agent/mandate'))),
    read(getPositions),
  ]);
  // "Is it on right now" reads the clock, so it must be worked out per request,
  // never baked into a prerender (Next refuses `new Date()` while prerendering).
  await connection();
  const agentOn = AGENT_OPEN && agent.ok && agentIsOn(agent.value, new Date());
  // A mandate signed before the agent was closed does nothing, so it is not "running".
  const limits: Read<LimitsResponse> =
    AGENT_OPEN || !allLimits.ok
      ? allLimits
      : {
          ok: true,
          value: {
            ...allLimits.value,
            runs: allLimits.value.runs.filter((run) => run.kind !== 'agent'),
          },
        };
  return { limits, rules, marketplace, agent, positions, agentOn };
}
