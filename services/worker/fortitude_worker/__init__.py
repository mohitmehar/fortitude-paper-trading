"""The worker, and the notifier, which is the same code on a different queue.

Background work runs on a Postgres job queue in the RLS-covered ``jobs`` table
rather than on Redis or procrastinate, so the api can only ever INSERT into it
and the rows obey the same row-level security as everything else
(handover 13.1). F8 builds the queue and the scheduler; the jobs themselves
arrive with the features that need them.

Queues: ``default,ingest,backtest,evals`` for the worker, ``notify`` for the
notifier - which, like every other channel, may deliver an alert and never
accept an approval (R15).
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
