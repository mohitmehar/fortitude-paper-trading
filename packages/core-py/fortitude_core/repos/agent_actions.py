"""Reads and writes for ``agent_runs`` and ``agent_actions``.

The A5 activity feed: every proposal, every rejection with its reason, and
every action.

**Nothing that builds a prompt may import this module** (R4b), for the same
reason as ``ai_calls``.

Lands in the agent block.
"""
