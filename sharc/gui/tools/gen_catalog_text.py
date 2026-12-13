"""Draft the human text of the parameter catalog (label, unit, help, range) with the hydra router.

One request per engine parameter class: the class source plus its field names go to
`hydra ask -t bulk` (Gemini first, local models as fallback). Classes shared by several
sections (antenna patterns, grids...) are asked once. The reply is merged into
`core/params/catalog_text.json`, keyed by class name and field name. Entries already present
are kept (re-run only fills gaps), so hand corrections survive.

Every draft must be reviewed against the engine before release.

Run:  python sharc/gui/tools/gen_catalog_text.py [--only ClassName] [--limit N]
"""
from __future__ import annotations

import argparse
import dataclasses
import inspect
import json
import os
import re
import subprocess
import sys
import tempfile

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

HYDRA = os.environ.get("HYDRA_CLI", r"D:/my_projects/hydra_sentry/hydra.py")
OUT = os.path.join(_REPO, "sharc", "gui", "core", "params", "catalog_text.json")

PROMPT = """Answer from this message alone: do not run tools, read files or browse.
You write the user interface text for a radio-interference simulator (SHARC, ITU-R studies).
Below is an engine parameter class (Python dataclass). For EACH field listed, return one JSON
object entry. Use only what the source and standard radio engineering say; do not invent behaviour.

Fields: {fields}

Return ONLY a JSON object, no prose, no code fence:
{{"<field>": {{"label": "short engineering name, Title Case, max 32 chars, no units, no underscores",
              "unit": "dB | dBm | dBi | dBW | dBW/MHz | MHz | GHz | Hz | m | km | deg | % | K | s | lambda | \\"\\"",
              "help": "1-2 plain sentences: what it is and how the engine uses it",
              "min": number or null, "max": number or null,
              "advanced": true if rarely changed by a typical user, else false}}}}

Class source:
```python
{source}
```"""


def _owner_classes():
    """{class: [field names]} for every dataclass that owns editable leaves."""
    from sharc.parameters.parameters import Parameters
    from core.params.engine_schema import engine_fields
    params = Parameters()
    owners = {}
    for f in engine_fields():
        obj = params
        for part in f.path[:-1]:
            obj = getattr(obj, part)
        owners.setdefault(type(obj), set()).add(f.path[-1])
    return {cls: sorted(names) for cls, names in owners.items()}


def _ask(prompt: str) -> str:
    # agy is an agent: run it outside the repo so it answers instead of exploring files
    res = subprocess.run([sys.executable, HYDRA, "ask", "-t", "bulk", prompt], cwd=tempfile.gettempdir(),
                         capture_output=True, text=True, encoding="utf-8", timeout=600)
    return res.stdout


def _parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="class name to (re)generate")
    ap.add_argument("--limit", type=int, default=0, help="stop after N requests")
    args = ap.parse_args()
    data = json.load(open(OUT, encoding="utf-8")) if os.path.exists(OUT) else {}
    done = 0
    for cls, names in sorted(_owner_classes().items(), key=lambda kv: kv[0].__name__):
        key = cls.__name__
        if args.only and key != args.only:
            continue
        have = data.get(key, {})
        missing = [n for n in names if n not in have]
        if not missing:
            continue
        try:
            source = inspect.getsource(cls)
        except (OSError, TypeError):
            source = "\n".join(f"{f.name}: {f.type}" for f in dataclasses.fields(cls))
        reply = _parse(_ask(PROMPT.format(fields=", ".join(missing), source=source[:12000])))
        got = {n: v for n, v in reply.items() if n in missing and isinstance(v, dict)}
        data.setdefault(key, {}).update(got)
        print(f"{key}: {len(got)}/{len(missing)}", flush=True)
        with open(OUT, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, ensure_ascii=False, sort_keys=True)
        done += 1
        if args.limit and done >= args.limit:
            break


if __name__ == "__main__":
    main()
