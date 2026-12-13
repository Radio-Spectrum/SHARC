"""One page of the scenario tree, drawn from the parameter catalog.

Each catalog field becomes a property row (name | editor | unit) inside a collapsible section,
with the same look as the rest of the workbench (`properties.SectionBody`). The editor matches
the engine type: checkbox for booleans, drop-down with the engine's own choices for enums, and
a numeric text box (arrow keys, wheel, Esc, inline red error) for numbers. Rows appear only when
the engine reads them for the current choices; advanced rows wait behind "Show advanced".
Sweep placeholders such as `{freq}` are accepted in numeric boxes.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QScrollArea,
    QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from core.params.catalog import ParamSpec, specs_of
from core.params.model import ScenarioModel, ValueError_
from ui.components.properties import SectionBody

NOT_SET = "(not set)"


def _shown(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return f"{value:.1f}"
    return str(value)


def _tooltip(spec: ParamSpec) -> str:
    parts = [f"<b>{spec.label}</b>"]
    if spec.help:
        parts.append(spec.help)
    rng = []
    if spec.minimum is not None:
        rng.append(f"min {spec.minimum:g}")
    if spec.maximum is not None:
        rng.append(f"max {spec.maximum:g}")
    meta = f"YAML: <code>{spec.key}</code> · default {_shown(spec.default) or NOT_SET}"
    if rng:
        meta += " · " + ", ".join(rng)
    parts.append(f"<span style='color:gray'>{meta}</span>")
    return "<br>".join(parts)


class _Row:
    def __init__(self, spec: ParamSpec, editor: QWidget, widgets: List[QWidget]):
        self.spec = spec
        self.editor = editor
        self.widgets = widgets


def _show_choice(combo, value):
    """Select `value`; a value outside the engine's list (an old project, a default the engine itself
    rejects) is added so the box never shows a different choice than the one that will be written."""
    text = NOT_SET if value is None else str(value)
    if combo.findText(text) < 0:
        combo.addItem(text)
    combo.setCurrentText(text)


class ParamPage(QWidget):
    """Editor of every catalog field of one tree node."""
    error = Signal(str)          # readable reason a value was refused (status bar / Messages)

    def __init__(self, model: ScenarioModel, node: str, parent: Optional[QWidget] = None,
                 commit: Optional[Callable[[str, Any], Any]] = None):
        super().__init__(parent)
        self.model = model
        # who stores a typed value: the app's ParamBinding (legacy variables) or the model alone
        self._store = commit or (lambda k, v: model.set(k, v, pin=True))
        self.node = node
        self._rows: Dict[str, _Row] = {}
        self._sections: List[tuple] = []    # (box, [keys])
        self._updating = False
        self._needle = ""
        self._guided: set = set()           # rows of the current Getting Started step

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # The Properties dock already shows the node name; the page adds only its place in the
        # workflow and the advanced switch.
        head = QHBoxLayout()
        head.setContentsMargins(6, 2, 6, 2)
        crumb = QLabel(" › ".join(node.split("/")))
        crumb.setObjectName("PageSubtitle")
        head.addWidget(crumb, 1)
        self.chk_advanced = QCheckBox("Show advanced")
        self.chk_advanced.setToolTip("Show parameters that are rarely changed (they keep the engine default).")
        self.chk_advanced.toggled.connect(lambda *_: self.refresh_visibility())
        head.addWidget(self.chk_advanced)
        outer.addLayout(head)

        body = QWidget()
        self._lay = QVBoxLayout(body)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(body)
        self._scroll = scroll
        outer.addWidget(scroll, 1)

        specs = specs_of(node)
        self.antenna_panel = None
        if node.endswith("/Antenna") and specs:
            from ui.params.antenna_panel import AntennaPanel
            first = specs[0].path
            prefix = first[: first.index("antenna") + 1]
            self.antenna_panel = AntennaPanel(model, prefix, " › ".join(node.split("/")))
            self._lay.addWidget(self.antenna_panel)
        self._build(specs)
        self._lay.addStretch(1)
        model.subscribe(self._on_model_changed)
        self.refresh_visibility()

    # ------------------------------------------------------------------ build
    def _build(self, specs: List[ParamSpec]) -> None:
        groups: Dict[str, List[ParamSpec]] = {}
        for s in specs:
            groups.setdefault(s.group, []).append(s)
        for group, items in groups.items():
            box = QGroupBox()
            box.setFlat(True)
            box.setObjectName("Section")
            box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
            sec = SectionBody(box, group or "General")
            for spec in items:
                editor = self._editor(spec)
                sec.add_row(spec.label, editor, spec.unit)
                widgets = sec.row_index[-1][1]
                widgets[0].setToolTip(_tooltip(spec))
                editor.setToolTip(_tooltip(spec))
                self._rows[spec.key] = _Row(spec, editor, widgets)
            box.setLayout(sec.outer)
            box._section_body = sec
            self._lay.addWidget(box)
            self._sections.append((box, [s.key for s in items]))

    def _editor(self, spec: ParamSpec) -> QWidget:
        value = self.model.get(spec.key)
        if spec.kind == "bool":
            w = QCheckBox()
            w.setChecked(bool(value))
            w.toggled.connect(lambda v, k=spec.key: self._commit(k, v))
            return w
        if spec.kind == "enum":
            w = QComboBox()
            if spec.optional:
                w.addItem(NOT_SET)
            w.addItems([str(c) for c in spec.choices])
            _show_choice(w, value)
            w.currentTextChanged.connect(
                lambda t, k=spec.key, s=spec: self._commit(k, None if t == NOT_SET else self._choice(s, t)))
            return w
        w = QLineEdit(_shown(value))
        if spec.optional:
            w.setPlaceholderText(NOT_SET)
        w.editingFinished.connect(lambda k=spec.key, w=w: self._commit(k, w.text()))
        if spec.kind == "path" or spec.path[-1].endswith(("file_name", "_file", "_dir", "gpkg")):
            return self._with_browse(spec, w)
        return w

    def _with_browse(self, spec: ParamSpec, line: QLineEdit) -> QWidget:
        """Path field: text box plus a Browse button (folder for *_dir, file otherwise)."""
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(line, 1)
        btn = QToolButton()
        btn.setText("…")
        btn.setToolTip("Browse")
        is_dir = spec.path[-1].endswith("_dir")

        def browse():
            if is_dir:
                chosen = QFileDialog.getExistingDirectory(self, spec.label, line.text())
            else:
                chosen = QFileDialog.getOpenFileName(self, spec.label, line.text())[0]
            if chosen:
                line.setText(chosen)
                self._commit(spec.key, chosen)
        btn.clicked.connect(browse)
        lay.addWidget(btn)
        box.line = line
        return box

    @staticmethod
    def _choice(spec: ParamSpec, text: str):
        for c in spec.choices:
            if str(c) == text:
                return c
        return text

    # ------------------------------------------------------------------ model <-> view
    def _commit(self, key: str, raw) -> None:
        if self._updating:
            return
        row = self._rows[key]
        try:
            self._store(key, raw)
        except ValueError_ as exc:
            # field_behavior resets fieldState on commit; mark the error after it runs
            QTimer.singleShot(0, lambda r=row, m=str(exc): self._mark(r, "error", m))
            self.error.emit(str(exc))
            return
        self._mark(row, "ok", "")

    def _mark(self, row: _Row, state: str, message: str) -> None:
        ed = getattr(row.editor, "line", row.editor)
        ed.setProperty("fieldState", state)
        ed.setToolTip(f"<b style='color:#e06c75'>{message}</b><br>{_tooltip(row.spec)}" if message
                      else _tooltip(row.spec))
        ed.style().unpolish(ed)
        ed.style().polish(ed)

    def _on_model_changed(self, key: Optional[str], value) -> None:
        if key is None:                      # bulk change (scenario reloaded)
            for k in self._rows:
                self._show_value(k, self.model.get(k))
        elif key in self._rows:
            self._show_value(key, value)
        self.refresh_visibility()

    def _show_value(self, key: str, value) -> None:
        row = self._rows[key]
        self._updating = True
        try:
            ed = getattr(row.editor, "line", row.editor)
            if isinstance(ed, QCheckBox):
                ed.setChecked(bool(value))
            elif isinstance(ed, QComboBox):
                _show_choice(ed, value)
            elif isinstance(ed, QLineEdit) and ed.text() != _shown(value):
                ed.setText(_shown(value))
        finally:
            self._updating = False
        lbl = row.widgets[0]
        edited = self.model.is_edited(key)
        if lbl.property("edited") != edited:
            lbl.setProperty("edited", edited)
            lbl.style().unpolish(lbl)
            lbl.style().polish(lbl)

    def filter(self, text: str) -> None:
        """Search box: rows whose name, YAML key or unit contain `text` (advanced ones included)."""
        self._needle = (text or "").strip().lower()
        self.refresh_visibility()

    def refresh_visibility(self) -> None:
        advanced = self.chk_advanced.isChecked() or bool(self._needle)
        for box, keys in self._sections:
            any_shown = False
            for key in keys:
                row = self._rows[key]
                spec = row.spec
                match = not self._needle or self._needle in f"{spec.label} {spec.key} {spec.unit}".lower()
                show = match and self.model.visible(key) and (advanced or not spec.advanced
                                                              or self.model.is_edited(key)
                                                              or key in self._guided)
                for w in row.widgets:
                    w.setVisible(show)
                any_shown = any_shown or show
            box.setVisible(any_shown)

    def highlight(self, keys) -> None:
        """Getting Started: mark the rows of the current step (shown even when advanced) and scroll to the first."""
        self._guided = {k for k in keys or () if k in self._rows}
        for key, row in self._rows.items():
            lbl = row.widgets[0]
            on = key in self._guided
            if bool(lbl.property("guided")) != on:
                lbl.setProperty("guided", on)
                lbl.style().unpolish(lbl)
                lbl.style().polish(lbl)
        self.refresh_visibility()
        shown = [self._rows[k] for k in keys or () if k in self._guided and not self._rows[k].widgets[0].isHidden()]
        if not shown:
            return
        for box, ks in self._sections:
            body = getattr(box, "_section_body", None)
            if body is not None and not body.content.isVisible() and any(r.spec.key in ks for r in shown):
                body.toggle()

        def reveal(first=shown[0].widgets[0], last=shown[-1].widgets[0]):
            self._scroll.ensureWidgetVisible(last, 0, 12)       # as much of the band as fits ...
            self._scroll.ensureWidgetVisible(first, 0, 12)      # ... always starting with its first row
        QTimer.singleShot(0, reveal)

    def visible_keys(self) -> List[str]:
        return [k for k, r in self._rows.items() if not r.widgets[0].isHidden()]
