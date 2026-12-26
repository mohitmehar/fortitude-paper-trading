"""Pydantic models for the six Fortitude contracts.

The JSON Schema files in ``packages/schemas/json`` are the source of truth. The
models under ``generated/`` come out of ``make gen-schemas`` and are committed,
so a schema change that is not regenerated fails CI on the diff rather than at
runtime.

The contracts, and the milestone that fills each one in (handover 6, F5):

``common.v1``, ``trade_card.v1``, ``strategy_spec.v1``, ``rule_readback.v1``,
``mandate.v1``, ``agent_proposal.v1``, ``order_intent.v1``.

Hand-written code never goes under ``generated/``; it goes here.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
