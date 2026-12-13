"""The parameter catalog: one `ParamSpec` per engine parameter, ready for the GUI.

It joins three sources:
  * the engine tree (`engine_schema`): path, kind, default and allowed choices;
  * the reviewed text (`catalog_text.json`, keyed by engine class and field): label, unit,
    help, range and whether the field is advanced;
  * the layout (`layout`): tree node, group and visibility conditions.
A field with no text yet still appears, with a readable name derived from its key, so the GUI
always covers 100% of the engine.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from core.params import layout
from core.params.engine_schema import EngineField, engine_fields

_TEXT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog_text.json")
_ACRONYMS = {"imt", "bs", "ue", "ul", "dl", "sinr", "es", "ss", "haps", "mss", "d2d", "ntn", "rb", "acs",
             "aclr", "itu", "fs", "fss", "eess", "eirp", "pfd", "los", "gpkg", "id", "lat", "long", "alt"}


_UNITS = {"lambda": "λ", "deg": "°", "degrees": "°", "percent": "%"}


@dataclass(frozen=True)
class ParamSpec:
    path: Tuple[str, ...]
    kind: str                      # bool | int | float | str | enum | list | path
    default: Any
    label: str
    unit: str = ""
    help: str = ""
    choices: Tuple[Any, ...] = ()
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    optional: bool = False
    advanced: bool = False
    node: str = "Other"
    group: str = ""
    reviewed: bool = False         # text checked against the engine by a person

    @property
    def key(self) -> str:
        return ".".join(self.path)

    def visible(self, value_of) -> bool:
        return layout.is_visible(self.path, value_of)


def readable(name: str) -> str:
    words = name.replace(".", " ").replace("_", " ").split()
    words = [w.upper() if w.lower() in _ACRONYMS else w for w in words]
    if words and not words[0].isupper():
        words[0] = words[0].capitalize()
    return " ".join(words)


@lru_cache(maxsize=1)
def _texts() -> Dict[str, Dict[str, dict]]:
    try:
        with open(_TEXT_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _num(v) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _spec(f: EngineField) -> ParamSpec:
    text = _texts().get(f.owner, {}).get(f.path[-1], {})
    node, depth = layout.node_of(f.key)
    return ParamSpec(
        path=f.path, kind=f.kind, default=f.default,
        label=(text.get("label") or readable(f.path[-1])).strip(),
        unit=_UNITS.get((text.get("unit") or "").strip(), (text.get("unit") or "").strip()),
        help=(text.get("help") or "").strip(),
        choices=f.choices,
        minimum=_num(text.get("min")), maximum=_num(text.get("max")),
        optional=f.optional, advanced=bool(text.get("advanced", False)),
        node=node, group=layout.group_of(f.path, depth),
        reviewed=bool(text.get("verified", False)),
    )


@lru_cache(maxsize=1)
def catalog() -> Tuple[ParamSpec, ...]:
    return tuple(_spec(f) for f in engine_fields())


def by_key() -> Dict[str, ParamSpec]:
    return {s.key: s for s in catalog()}


def nodes() -> List[str]:
    """Tree nodes in workflow order (parents implied by the "/" path)."""
    found = {s.node for s in catalog()}
    rank = {n: i for i, n in enumerate(layout.NODE_ORDER)}
    return sorted(found, key=lambda n: (rank.get(n.split("/")[0], 99), n))


def specs_of(node: str) -> List[ParamSpec]:
    return [s for s in catalog() if s.node == node]
