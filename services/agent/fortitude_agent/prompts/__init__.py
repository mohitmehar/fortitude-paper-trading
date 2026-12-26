"""Versioned prompt files and the builder that fills them.

A prompt is a pure function of two things: the ``.md`` file and the
``FactsBundle`` (code-computed facts) plus the screened untrusted items for
*this* run. Nothing the model wrote on an earlier run can reach it, which is
what ``test_prompt_is_pure_function_of_facts`` and the import contract
``agent-reads-no-model-output`` prove.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import cache
from importlib import resources

from fortitude_agent.domain import UntrustedItem
from fortitude_agent.facts import FactsBundle
from fortitude_agent.screen import data_block

__all__ = ["BuiltPrompt", "Prompt", "build_prompt", "load_prompt"]


@dataclass(frozen=True, slots=True)
class Prompt:
    name: str
    text: str

    @property
    def version(self) -> str:
        """Name plus a hash of the text, recorded on every ``ai_calls`` row."""
        return f"{self.name}@{hashlib.sha256(self.text.encode()).hexdigest()[:12]}"


@cache
def load_prompt(name: str) -> Prompt:
    text = resources.files(__package__).joinpath(f"{name}.md").read_text(encoding="utf-8")
    return Prompt(name=name, text=text)


@dataclass(frozen=True, slots=True)
class BuiltPrompt:
    system: str
    user: str
    version: str


def build_prompt(
    name: str, facts: FactsBundle, untrusted: tuple[UntrustedItem, ...]
) -> BuiltPrompt:
    prompt = load_prompt(name)
    facts_json = json.dumps(facts.to_prompt_dict(), sort_keys=True, ensure_ascii=True)
    user = f"<facts>{facts_json}</facts>\n{data_block(untrusted)}"
    return BuiltPrompt(system=prompt.text, user=user, version=prompt.version)
