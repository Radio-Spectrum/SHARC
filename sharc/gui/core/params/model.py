"""Values of every catalog parameter for the scenario being edited (no Qt, testable alone).

The model starts at the engine defaults. Only values the user changed are written to YAML
(`yaml_overrides`), and only while they are visible (a hidden field is not read by the engine
for the current choices, so it must not reach the file). Loading a YAML sets the values found in
it. Listeners are plain callables `fn(key, value)`; after a bulk change (`load_yaml`) they get a
single call with `key=None`.

A *pinned* key was typed by the user in the parameter tree and has no other source of truth: it
survives `load_yaml(..., keep_pinned=True)` and `apply_pinned` writes it over a YAML document.
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.params.catalog import ParamSpec, by_key

Listener = Callable[[str, Any], None]
_SWEEP = re.compile(r"\{\w+\}")


class ValueError_(ValueError):
    """A typed value the engine would reject; the message is shown next to the field."""


def parse(spec: ParamSpec, raw: Any) -> Any:
    """Convert GUI input to the engine type, or raise ValueError_ with a readable reason."""
    if spec.kind == "bool":
        if isinstance(raw, str):
            return raw.strip().lower() in ("true", "1", "yes", "on")
        return bool(raw)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if spec.optional:
            return None
        raise ValueError_(f"{spec.label} needs a value")
    if spec.kind in ("int", "float"):
        if isinstance(raw, str) and _SWEEP.fullmatch(raw.strip()):
            return raw.strip()          # sweep placeholder, filled per run
        try:
            num = float(raw)
        except (TypeError, ValueError):
            raise ValueError_(f"{spec.label}: '{raw}' is not a number") from None
        if math.isnan(num):
            raise ValueError_(f"{spec.label}: not a number")
        if spec.kind == "int":
            if num != int(num):
                raise ValueError_(f"{spec.label} must be a whole number")
            num = int(num)
        if spec.minimum is not None and num < spec.minimum:
            raise ValueError_(f"{spec.label} must be at least {spec.minimum:g}")
        if spec.maximum is not None and num > spec.maximum:
            raise ValueError_(f"{spec.label} must be at most {spec.maximum:g}")
        return num
    if spec.kind == "enum":
        if spec.choices and raw not in spec.choices:
            raise ValueError_(f"{spec.label}: choose one of {', '.join(map(str, spec.choices))}")
        return raw
    if spec.kind == "list" and isinstance(raw, str):
        items = [p.strip() for p in raw.split(",") if p.strip()]
        out: List[Any] = []
        for item in items:
            try:
                out.append(float(item) if any(c in item for c in ".eE") else int(item))
            except ValueError:
                out.append(item)
        return out
    return raw


class ScenarioModel:
    def __init__(self, specs: Optional[Dict[str, ParamSpec]] = None):
        self.specs: Dict[str, ParamSpec] = specs or by_key()
        self._values: Dict[str, Any] = {k: s.default for k, s in self.specs.items()}
        self._edited: set = set()
        self._pinned: set = set()
        self._listeners: List[Listener] = []
        self._batch = 0
        self._batch_changed = False

    # ---------------------------------------------------------------- access
    def get(self, key: str) -> Any:
        return self._values.get(key)

    def is_edited(self, key: str) -> bool:
        return key in self._edited

    def visible(self, key: str) -> bool:
        return self.specs[key].visible(self.get)

    def is_pinned(self, key: str) -> bool:
        return key in self._pinned

    def subscribe(self, fn: Listener) -> None:
        self._listeners.append(fn)

    def unsubscribe(self, fn: Listener) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _notify(self, key: Optional[str], value: Any) -> None:
        if self._batch:
            self._batch_changed = True
            return
        for fn in list(self._listeners):
            fn(key, value)

    def set(self, key: str, raw: Any, pin: bool = False) -> Any:
        """Parse and store; raises ValueError_ (value unchanged) when the engine would reject it."""
        spec = self.specs[key]
        value = parse(spec, raw)
        if pin:
            self._pinned.add(key)
        if value == self._values.get(key) and (key in self._edited) == (value != spec.default):
            return value
        self._values[key] = value
        if value == spec.default:
            self._edited.discard(key)
        else:
            self._edited.add(key)
        self._notify(key, value)
        return value

    def unpin(self, key: str) -> None:
        self._pinned.discard(key)

    def clear_pins(self) -> None:
        self._pinned.clear()

    def reset(self, key: str) -> None:
        self.set(key, self.specs[key].default)

    # ---------------------------------------------------------------- YAML
    def yaml_overrides(self) -> Dict[str, Any]:
        """Nested dict of the edited, visible values (merge it over the base YAML)."""
        out: Dict[str, Any] = {}
        for key in sorted(self._edited):
            if not self.visible(key):
                continue
            node = out
            path = self.specs[key].path
            for part in path[:-1]:
                node = node.setdefault(part, {})
            node[path[-1]] = self._values[key]
        return out

    def load_yaml(self, data: Dict[str, Any], keep_pinned: bool = False,
                  reset_missing: bool = False) -> List[str]:
        """Set every catalog value found in `data`; returns keys that could not be applied.

        keep_pinned: pinned keys keep the user's value. reset_missing: keys absent from `data`
        go back to the engine default (the document is the whole scenario)."""
        rejected: List[str] = []
        self._batch += 1
        try:
            for key, spec in self.specs.items():
                if keep_pinned and key in self._pinned:
                    continue
                node = _lookup(data, spec.path)
                if node is _MISSING:
                    if reset_missing and self._values.get(key) != spec.default:
                        self._force(key, spec.default)
                    continue
                try:
                    self.set(key, node)
                except ValueError_:
                    rejected.append(key)
        finally:
            self._batch -= 1
        if not self._batch and self._batch_changed:
            self._batch_changed = False
            self._notify(None, None)
        return rejected

    def _force(self, key: str, value: Any) -> None:
        self._values[key] = value
        self._edited.discard(key)
        self._notify(key, value)

    def apply_pinned(self, doc: Dict[str, Any]) -> None:
        """Write pinned, visible values into the YAML document `doc` (in place)."""
        for key in sorted(self._pinned):
            if not self.visible(key):
                continue
            node = doc
            path = self.specs[key].path
            for part in path[:-1]:
                nxt = node.get(part)
                if not isinstance(nxt, dict):
                    nxt = node[part] = {}
                node = nxt
            node[path[-1]] = self._values[key]

    def edited_items(self) -> Iterable[tuple]:
        return ((k, self._values[k]) for k in sorted(self._edited))


_MISSING = object()


def _lookup(data: Any, path) -> Any:
    node = data
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node
