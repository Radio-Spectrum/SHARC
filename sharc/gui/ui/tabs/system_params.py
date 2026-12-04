"""Generic parameter page for every system without a dedicated tab (HAPS, MSS_*, FSS_*, FS, RNS...).

Fields come from the engine dataclasses (`core/system_schema.py`). One sub-page is built lazily per
system; only values the user changed are recorded and merged into the YAML (`edited()`), so untouched
parameters keep the engine's own defaults.
"""
from __future__ import annotations

from typing import Dict, List

from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QStackedWidget, QVBoxLayout, QWidget,
)

from core.system_schema import FieldSpec, has_generic_tab, schema
from ui.components.properties import restructure_page


class SystemParamsTab(QWidget):
    def __init__(self, app, parent_frame=None):
        super().__init__(parent_frame)
        self.app = app
        self._pages: Dict[str, QWidget] = {}
        self._specs: Dict[str, List[FieldSpec]] = {}
        self._values: Dict[str, Dict[str, object]] = {}
        self._editors: Dict[str, Dict[str, QWidget]] = {}
        lay = QVBoxLayout(self)
        self._title = QLabel("")
        self._title.setObjectName("PageTitle")
        lay.addWidget(self._title)
        self._stack = QStackedWidget()
        lay.addWidget(self._stack, 1)
        self._empty = QLabel("This system has a dedicated tab (Space Station / Earth Station).")
        self._stack.addWidget(self._empty)
        var = getattr(app, "var_system", None)
        if var is not None:
            var.value_changed.connect(lambda *_: self.show_system())
        self.show_system()

    # ------------------------------------------------------------ build
    def _system_now(self) -> str:
        var = getattr(self.app, "var_system", None)
        return str(var.get()) if var is not None else ""

    def show_system(self, system: str = ""):
        system = system or self._system_now()
        if not has_generic_tab(system):
            self._title.setText("")
            self._stack.setCurrentWidget(self._empty)
            return
        if system not in self._pages:
            self._pages[system] = self._build_page(system)
            self._stack.addWidget(self._pages[system])
        self._title.setText(f"{system.replace('_', ' ')} parameters")
        self._stack.setCurrentWidget(self._pages[system])

    def _build_page(self, system: str) -> QWidget:
        specs = schema(system)
        self._specs[system] = specs
        self._values[system] = {}
        self._editors[system] = {}
        page = QWidget()
        lay = QVBoxLayout(page)
        groups: Dict[str, QFormLayout] = {}
        for spec in specs:
            group = " / ".join(spec.path[:-1]) or "General"
            if group not in groups:
                box = QGroupBox(group.replace("_", " ").title())
                form = QFormLayout(box)
                lay.addWidget(box)
                groups[group] = form
            ed = self._editor(system, spec)
            self._editors[system][spec.key] = ed
            groups[group].addRow(spec.path[-1], ed)
        lay.addStretch()
        try:
            restructure_page(page)
        except Exception as exc:  # the conversion must never block the page
            print(f"[system_params] restructure_page({system}) failed: {exc}")
        return page

    def _editor(self, system: str, spec: FieldSpec) -> QWidget:
        store = self._values[system]
        if spec.kind is bool:
            w = QCheckBox()
            w.setChecked(bool(spec.default))
            w.toggled.connect(lambda v, k=spec.key, d=spec.default: self._record(store, k, v, d))
            return w
        w = QLineEdit(str(spec.default))
        w.textChanged.connect(lambda t, k=spec.key, d=spec.default: self._record(store, k, t, d))
        return w

    @staticmethod
    def _record(store, key, value, default):
        if str(value) == str(default):
            store.pop(key, None)
        else:
            store[key] = value

    # ------------------------------------------------------------ yaml / projects
    def edited(self, system: str) -> Dict[str, object]:
        """Values changed from the engine default, keyed by dotted path."""
        return dict(self._values.get(system, {}))

    def specs(self, system: str) -> List[FieldSpec]:
        return self._specs.get(system) or schema(system)

    def set_values(self, system: str, values: Dict[str, object]) -> None:
        """Load saved values (project files); builds the page if needed."""
        if not has_generic_tab(system):
            return
        if system not in self._pages:
            self._pages[system] = self._build_page(system)
            self._stack.addWidget(self._pages[system])
        for key, value in values.items():
            ed = self._editors[system].get(key)
            if isinstance(ed, QCheckBox):
                ed.setChecked(bool(value))
            elif isinstance(ed, QLineEdit):
                ed.setText(str(value))
