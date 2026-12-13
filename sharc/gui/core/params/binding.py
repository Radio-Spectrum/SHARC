"""Keeps the parameter model, the legacy GUI variables and the YAML in step.

While the legacy tabs still build the base YAML (`yaml_builder._build_from_tabs`):

* `sync()` reloads the model from that YAML (pinned keys keep the user's value), so the tree
  always shows what will run, including programmatic changes (project load, templates, sweeps).
* `commit(key, raw)` is what the tree calls: when a legacy variable feeds the key
  (`legacy_vars.json`), the value goes into that variable, so the old pages, projects and the
  preview see it and coupled leaves follow; otherwise the key is pinned in the model.
* `apply(doc)` writes the pinned values over the YAML document.
Qt is used only to coalesce refreshes; the logic is plain Python.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from core.params.model import ScenarioModel, ValueError_, parse

_MAP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "legacy_vars.json")


def _legacy_map() -> Dict[str, str]:
    try:
        with open(_MAP_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _legacy_text(value: Any) -> Any:
    """Engine value -> what the legacy SharcVar holds (it is parsed again by the builder)."""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float) and value.is_integer():
        return f"{value:.1f}"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return "" if value is None else value


class ParamBinding:
    def __init__(self, app, model: Optional[ScenarioModel] = None):
        self.app = app
        self.model = model or ScenarioModel()
        self._map = _legacy_map()
        self._syncing = False
        self._pending = False
        self._connect_legacy_vars()
        self.sync()

    # ------------------------------------------------------------------ legacy variables
    def _var(self, ref: str):
        owner, name = ref.split(".", 1)
        if owner == "app":
            return getattr(getattr(self.app, "state_model", None), name, None)
        state = getattr(getattr(self.app, owner, None), "state", None)
        getter = getattr(state, "get", None)
        try:
            return getter(name) if getter else None
        except Exception:  # noqa: BLE001 - missing var
            return None

    def _connect_legacy_vars(self) -> None:
        from core.state import SharcVar
        seen = set()
        holders = [getattr(self.app, "state_model", None)]
        holders += [getattr(getattr(self.app, t, None), "state", None)
                    for t in ("tab_imt", "tab_victim", "tab_database", "tab_terrain", "tab_station")]
        for holder in holders:
            if holder is None:
                continue
            items = list(vars(holder).items()) + list((getattr(holder, "vars", None) or {}).items())
            for _name, var in items:
                if isinstance(var, SharcVar) and id(var) not in seen:
                    seen.add(id(var))
                    var.value_changed.connect(self._legacy_changed)

    def _legacy_changed(self, *_):
        if self._syncing or self._pending:
            return
        self._pending = True
        try:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self.sync)
        except Exception:  # noqa: BLE001 - no event loop (scripts): sync now
            self.sync()

    # ------------------------------------------------------------------ public
    def sync(self) -> None:
        """Model <- legacy YAML (pinned keys kept)."""
        self._pending = False
        if self._syncing:
            return
        self._syncing = True
        try:
            from core.yaml_builder import _build_from_tabs
            doc = _build_from_tabs(self.app)
        except Exception as exc:  # noqa: BLE001 - a half-filled form must not break the tree
            print(f"[params] sync skipped: {exc}")
            return
        finally:
            self._syncing = False
        self.model.load_yaml(doc, keep_pinned=True, reset_missing=True)

    def commit(self, key: str, raw: Any) -> Any:
        """Value typed in the tree. Raises ValueError_ when the engine would reject it."""
        spec = self.model.specs[key]
        value = parse(spec, raw)
        ref = self._map.get(key)
        var = self._var(ref) if ref else None
        if var is not None:
            self._syncing = True
            try:
                var.set(_legacy_text(value))
            finally:
                self._syncing = False
            self.sync()
            if _same(self.model.get(key), value):
                self.model.unpin(key)
                return value
        return self.model.set(key, value, pin=True)

    def reset(self, key: str) -> None:
        """Back to the engine default (and unpinned)."""
        try:
            self.commit(key, self.model.specs[key].default)
        except ValueError_:          # default None on a required field: nothing to type
            self.model._force(key, self.model.specs[key].default)
        self.model.unpin(key)

    def apply(self, doc: Dict[str, Any]) -> None:
        """Pinned values over a YAML document built from the legacy tabs."""
        self.model.apply_pinned(doc)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b)))
    return a == b
