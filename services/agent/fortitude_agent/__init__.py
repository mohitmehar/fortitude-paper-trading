"""The agent runner.

Every 15 minutes, and on a large move, it reads prices, the trader's positions
and a short news feed, and either proposes one trade card or does nothing.

Three things it structurally cannot do, which is the point of it being its own
service (handover R3, R4):

- It has no route to either signer socket and no Delta credentials.
- Its output is a *proposal* (``agent_proposal.v1``, which has no size, leverage
  or money fields). Code sizes the trade; the risk engine checks it.
- Its prompts are built from ``facts.py`` - code-computed numbers and records -
  never from anything the model wrote earlier.

The runner arrives in the agent block (A1-A5), after F16. F1 only proves the
process starts.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
