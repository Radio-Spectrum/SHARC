"""Ergonomics for every text parameter box, without changing how they are built.

`install_field_behavior(line_edit)` attaches an event filter (idempotent) that gives a plain
QLineEdit the behaviour of an engineering-tool field:

* Up/Down arrows and mouse wheel (only while focused) step numeric values by a magnitude-aware
  amount; Shift = x10, Ctrl = x0.1. Integers stay integers.
* Escape reverts to the last committed value; Enter/focus-out commits.
* The whole text is selected when the field gets keyboard focus.
* Inline validation: a field that started numeric turns red when it stops parsing as a number
  or a list of numbers (dynamic property `fieldState` = ok | error | changed, styled in QSS).
* A field edited away from its committed value gets the `changed` state (amber marker).

Because it is a filter on the existing widget, `isinstance(w, QLineEdit)`, `textChanged` and
SharcVar bindings keep working everywhere (about 40 construction sites).
"""
from __future__ import annotations

import math
import re
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtWidgets import QLineEdit

_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
_SEP = re.compile(r"[\s,;]+")


def _is_number(token: str) -> bool:
    return bool(_NUM.match(token.strip()))


def is_numeric_or_list(text: str) -> bool:
    """True for '5', '-3.2e4', '[1, 2, 3]' or '1 2 3'."""
    body = text.strip().strip("[]()")
    if not body:
        return False
    return all(_is_number(t) for t in _SEP.split(body) if t)


def step_for(value: float, is_int: bool) -> float:
    """Magnitude-aware step: 1 for integers, otherwise about 5% of the leading digit."""
    if is_int:
        return 1.0
    mag = abs(value)
    if mag == 0:
        return 0.1
    return 10.0 ** (math.floor(math.log10(mag)) - 1) * (5 if mag >= 1 else 1)


def stepped_text(text: str, direction: int, factor: float = 1.0) -> Optional[str]:
    """Return `text` stepped by `direction` (+1/-1), or None when it is not a single number."""
    raw = text.strip()
    if not _is_number(raw):
        return None
    is_int = re.fullmatch(r"[+-]?\d+", raw) is not None
    value = float(raw)
    delta = 1.0 if is_int else step_for(value, False) * factor
    if is_int:
        delta = max(1.0, round(factor))      # an integer never steps by a fraction
    new = value + direction * delta
    if is_int:
        return str(int(round(new)))
    decimals = max(0, -int(math.floor(math.log10(delta)))) + 1
    return f"{new:.{min(decimals, 10)}f}".rstrip("0").rstrip(".") or "0"


class _FieldFilter(QObject):
    def __init__(self, edit: QLineEdit):
        super().__init__(edit)
        self.edit = edit
        self.committed = edit.text()
        self.numeric = is_numeric_or_list(self.committed)
        edit.textChanged.connect(self._refresh)
        edit.editingFinished.connect(self._commit)
        self._refresh()

    def _commit(self):
        self.committed = self.edit.text()
        if is_numeric_or_list(self.committed):
            self.numeric = True
        self._refresh()

    def _state(self) -> str:
        text = self.edit.text()
        if self.numeric and text.strip() and not is_numeric_or_list(text):
            return "error"
        return "changed" if self.edit.hasFocus() and text != self.committed else "ok"

    def _refresh(self, *_):
        state = self._state()
        if self.edit.property("fieldState") != state:
            self.edit.setProperty("fieldState", state)
            st = self.edit.style()
            st.unpolish(self.edit)
            st.polish(self.edit)
        if state == "error":
            self.edit.setToolTip("Not a valid number. Press Esc to restore the previous value.")
        elif self.edit.toolTip().startswith("Not a valid number"):
            self.edit.setToolTip("")

    def _step(self, direction: int, mods) -> bool:
        factor = 10.0 if mods & Qt.ShiftModifier else 0.1 if mods & Qt.ControlModifier else 1.0
        new = stepped_text(self.edit.text(), direction, factor)
        if new is None:
            return False
        self.edit.setText(new)
        self.edit.editingFinished.emit()
        return True

    def eventFilter(self, obj, event):          # noqa: N802 (Qt API)
        et = event.type()
        if et == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Up, Qt.Key_Down) and not self.edit.isReadOnly():
                return self._step(1 if key == Qt.Key_Up else -1, event.modifiers())
            if key == Qt.Key_Escape and self.edit.text() != self.committed:
                self.edit.setText(self.committed)
                self.edit.selectAll()
                return True
        elif et == QEvent.Wheel and self.edit.hasFocus() and not self.edit.isReadOnly():
            direction = 1 if event.angleDelta().y() > 0 else -1
            if self._step(direction, event.modifiers()):
                return True
        elif et == QEvent.FocusIn and event.reason() in (
                Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason):
            QTimer.singleShot(0, self.edit.selectAll)
        elif et == QEvent.FocusOut:
            self._refresh()
        return False


def install_field_behavior(edit: QLineEdit) -> None:
    """Attach the behaviour once; safe to call repeatedly."""
    if edit.property("_field_behavior"):
        return
    edit.setProperty("_field_behavior", True)
    edit.setFocusPolicy(Qt.StrongFocus)         # wheel never edits an unfocused field
    edit.installEventFilter(_FieldFilter(edit))
