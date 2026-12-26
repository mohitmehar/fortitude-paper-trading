"""Ask Kisa: questions about the product and his own account, answered from code-computed facts.

How an answer is made, and why each step is there:

1. ``screen``: a request for a tip, a direction or a prediction, or a request to
   place, change or close anything, is declined **by code** with fixed wording,
   before any model call. Nothing he types can turn that off.
2. ``tools``: read-only tools gather **facts** - his account, positions, orders
   and why-logs, limits, instrument facts, stored headlines, the glossary and
   how Fortitude works. Every value is rendered by code (rupees first). The
   tools see a read-only view of the trading port: no method that could place,
   move, close or cancel exists on it.
3. ``compose``: one small-model call through the gateway (structured output,
   no tools, D4's Rs 50 a day). The model returns a verdict, short sentences
   that cite facts by id and name each figure only as a ``{fN}`` placeholder,
   and links from a fixed list. Code checks every sentence - no digit, no
   number word, no link, no advice, no claim to have done anything - and puts
   each fact's own value in its placeholder. A reply that fails is not shown.

His question is untrusted text, fenced as data in the prompt. Headlines are too.
Nothing the model wrote is stored or sent back in a later prompt: every question
is answered on its own (rule 3).
"""

from fortitude_api.kisa.service import ask_kisa

__all__ = ["ask_kisa"]
