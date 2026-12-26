"""The only package allowed to talk to ``signer.sock``.

Everything that reaches Delta goes through ``signer_client`` and therefore
through this package, which is what makes R1 checkable rather than hoped for:
the ``only-engine-execution-talks-to-signer`` contract forbids the api, the
agent, the worker, core, paper, risk, backtest and the evaluator from importing
it.

Lands in F13.
"""
