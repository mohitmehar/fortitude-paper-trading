/**
 * Whether a trader may switch the event agent on.
 *
 * Off since 25 Dec 2026, on the owner's decision: the agent service runs with no
 * risk gate connected, so it proposes nothing (`no_risk_gate` in
 * `fortitude_agent.driver`). A signature would buy the trader silence. While
 * this is false every screen says "Coming soon" and none offers the switch.
 * Turn it back on in the same change that connects the gate.
 */
export const AGENT_OPEN: boolean = false;
