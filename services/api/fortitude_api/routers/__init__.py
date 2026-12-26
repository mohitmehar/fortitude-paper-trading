"""One module per group of routes (handover 4.1).

auth, access, admin, me, consents (F4) - venue (F7) - push, alerts (F9) -
cards, limits (F12) - approvals (F13) - stop, positions (F15).

No router may call Delta or reach ``signer.sock``; the api's only line to the
signer is ``signer-keys.sock``, for handing over a pasted key.
"""
