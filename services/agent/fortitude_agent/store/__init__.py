"""The Postgres adapters behind the agent's ports.

This package is the **only** place in the service that imports ``psycopg``, and
nothing that builds a prompt, defines a tool or talks to the model may import
it (``.importlinter``: ``agent-model-path-never-reaches-the-store``; a test in
``tests/test_rule3_guard_structure.py`` walks the imports too). That is rule 3
applied to the new surface: the adapters are real SQL, so they must not become
a seventh tool, and what they read must not find its way into a prompt.

Three habits hold throughout, and the Postgres tests pin them.

* **Fixed SQL only.** Every statement is a module constant or a literal with
  ``%s`` placeholders. Nothing here builds SQL from a value, least of all a
  value that came from a model.
* **Write and read paths are separate modules.** ``calls.py`` writes ``ai_calls``
  and has no ``select``. ``spend.py`` reads ``cost_paise`` from it, and nothing
  else, to keep the daily cap honest. ``cards.py`` and ``runs.py`` write
  ``trade_cards``, ``agent_runs`` and ``agent_actions``; the only thing read back
  from those is a count, a timestamp, a digest or a card's *numbers* (never the
  thesis text, never ``reason_text``, never a call's ``output``). The repositories
  that read stored model output, ``fortitude_core.repos.ai_calls`` and
  ``.agent_actions``, are not imported.
* **Capabilities, not hope.** Several things the agent needs arrive with
  migration 0021 (``capabilities.py`` lists them). Each adapter asks the
  catalogue what exists and does the smaller thing, loudly, when it does not.
  Nothing here applies DDL.

The ports are synchronous, so these use psycopg's blocking connection, one short
transaction per call. At a handful of calls per agent per quarter-hour that is
the simpler choice; a pool is a change inside ``db.py`` alone.
"""
