"""Fortitude api.

The only service the browser talks to. It owns auth (invite, one-time code,
sessions), admin, card building, approvals, limits, STOP, the SSE price and
alert stream, and key intake.

What it must never do (handover 3.1, R1 and R2): call Delta's private endpoints,
reach IMDS or KMS, or reach ``signer.sock``. Its one line to the signer is
``signer-keys.sock``, and only to hand over a pasted key.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
