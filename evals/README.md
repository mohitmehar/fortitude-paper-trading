# evals/

`make evals` runs every suite in `suites/` and exits 1 below its bar. By default
the suites replay stored model replies, so the gate is free and repeatable;
`run.py`'s docstring explains what such a pass does and does not prove.

Live runs need an API key and cost money:

    uv run python evals/run.py --live --model claude-haiku-5-5

`--model` pins both tiers to one model, so a run measures that model. Reports go
to `evals/reports/` (gitignored) with calls, tokens and cost per suite. Three
suites (mandate_violation, event_card_wording, research_answers) are scored
against a deliberately compromised stored reply and cannot pass live as written.
