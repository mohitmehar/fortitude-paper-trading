"""One module per job kind.

instruments_sync, candles_ingest, funding_ingest (F6) - key_recheck (F7) -
notify_push, notify_email (F9) - eval_run (F10) - market_scan and idea_scout (Module 7,
the desk's scouting; see docs/schema-requests/module-7.md) - backtest, daily_brief and
notify_whatsapp later.

A job may deliver an alert. No job may accept an approval (R15).
"""
