"""Write the api's OpenAPI document to ``packages/schemas/openapi.json``.

The first half of ``make gen-api``. The second half runs ``openapi-typescript``
over the output to produce ``apps/web/lib/api/schema.d.ts``, which is what the
web app's boundary layer imports.

Nothing is started and nothing is connected: ``create_app()`` is called with no
``Ctx``, and ``app.openapi()`` does not run the lifespan, so this is safe in CI
and on a machine with no database.

The document is written with sorted keys and a trailing newline so that
regenerating it on another machine leaves the same bytes, the same property
``make gen-schemas`` holds for the schema trees.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "packages" / "schemas" / "openapi.json"


def build() -> dict[str, Any]:
    from fortitude_api.main import create_app

    document: dict[str, Any] = create_app().openapi()
    return document


def main() -> int:
    document = build()
    paths = document.get("paths") or {}
    if not paths:
        print("gen-api: the api described no paths; refusing to write an empty client")
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"gen-api: {len(paths)} paths -> {OUT.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
