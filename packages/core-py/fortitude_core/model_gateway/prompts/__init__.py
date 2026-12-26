"""Versioned prompt files and the loader that hashes them.

Each prompt is a ``.md`` file whose version is recorded on every ``ai_calls``
row, so a read-back can always be traced to the exact text that produced it.

R4b: builders here take a ``FactsBundle`` and the current input only. The
``prompts-no-model-output`` contract forbids this package from importing the
``ai_calls`` or ``agent_actions`` repositories, so stored model output cannot
become tomorrow's context.

Lands in F10.
"""
