"""Reads and writes for ``ai_calls``.

Every model call is recorded here: task, prompt version, model, tokens, cost
and outcome. ``output`` is kept for audit only.

**Nothing that builds a prompt may import this module** (R4b). The
``prompts-no-model-output`` contract in ``.importlinter`` enforces it; this
file exists from F1 so that contract is live before there is anything to get
wrong.

Lands in F10.
"""
