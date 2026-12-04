"""Interactive getting-started tour.

A translucent overlay over the main window dims everything except the widget being explained and lets
clicks through that hole, so the user does the step for real (pick the system, open the database, ...).
Each step can switch the workbench page first and can watch a state variable: when the user performs the
action the card shows "Done" and Next is highlighted. Nothing here changes the scenario by itself.

Entry points: Help > Interactive tour, the Start page ("Learn" column) and a one-time offer on first run.
`TourStep`/`build_steps` are plain data so the content can be edited and tested without Qt.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

SETTINGS_KEY = "tour/done"


@dataclass(frozen=True)
class TourStep:
    key: str
    title: str
    body: str
    page: Optional[str] = None                     # workbench page to open first (key in `pages_config`)
    target: Optional[str] = None                   # attribute path on the window, e.g. "tab_general.cb_sys"
    try_it: str = ""                               # what the user can do right now
    watch: Optional[str] = None                    # attribute path of a SharcVar whose change completes the step


def build_steps() -> List[TourStep]:
    return [
        TourStep("welcome", "Welcome to SHARC",
                 "SHARC simulates the interference an IMT network (base stations and user equipment) causes in "
                 "another service, or receives from it, over many random snapshots. This tour takes about two "
                 "minutes and uses the real interface: you can click inside the highlighted area at any time."),
        TourStep("tree", "The scenario tree",
                 "Every node is one page of parameters. Click a node and the Properties panel shows only that "
                 "part, like in HFSS or CST. Sections group related parameters; the search box above the "
                 "parameters finds any of them by name or unit.",
                 target="scenario_tree"),
        TourStep("system", "1. Choose the system under study",
                 "System Type is the other service: a single earth station, a single space station, a HAPS or "
                 "an MSS system. Link direction says whether the IMT link under study is downlink or uplink.",
                 page="general", target="tab_general.cb_sys",
                 try_it="Open the list and pick a system.", watch="var_system"),
        TourStep("params", "2. Fill in its parameters",
                 "Systems without a dedicated tab (HAPS, MSS) get a System Parameters page built from the "
                 "simulator's own definitions. Number boxes accept the arrow keys and the mouse wheel while "
                 "focused (Shift = x10, Ctrl = x0.1); Esc restores the previous value, and an invalid number "
                 "turns red.",
                 target="dock_properties"),
        TourStep("imt", "3. Describe the IMT network",
                 "Topology, base stations, user equipment, antennas and the propagation channel live under "
                 "IMT System. The defaults are a standard macro-cell layout, so you can run first and refine "
                 "later.",
                 page="imt", target="dock_properties"),
        TourStep("database", "4. Optional: real base stations",
                 "Load a base-station database to use real sites. In Stations you can switch each station "
                 "on or off and change its antenna type (array size); your original file is never modified.",
                 page="database", target="dock_properties"),
        TourStep("preview", "5. Look at the scenario",
                 "The 3D Scene shows what the simulator will build. The toolbar on its right toggles antenna "
                 "gain lobes, heat maps, links, interferer/victim roles, Fresnel zones, wavefronts and "
                 "spreading rays. Antenna gain and directivity maps are under View > IMT base-station "
                 "antenna maps.",
                 page="preview", target="doc_tabs",
                 try_it="Try the buttons on the right edge of the scene."),
        TourStep("run", "6. Validate, run, read results",
                 "The strip at the top follows the workflow: Setup, Validate, Run, Results. Validate checks "
                 "the scenario and estimates time and disk use; Run starts the simulation (Ctrl+R) and the "
                 "Jobs panel queues several.",
                 target="workflow_strip"),
        TourStep("help", "Help is always one key away",
                 "F1 explains the current page and every parameter. The Handbook covers the concepts, and "
                 "Help > Interactive tour starts this walkthrough again.",
                 target="__menubar__"),
    ]


def _resolve(root: QWidget, path: Optional[str]):
    if not path:
        return None
    if path == "__menubar__":
        return root.menuBar()
    obj = root
    for part in path.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    return obj


def tour_done() -> bool:
    return QSettings("SHARC", "GUI").value(SETTINGS_KEY, False) in (True, "true", "True", 1, "1")


def set_tour_done(done: bool) -> None:
    QSettings("SHARC", "GUI").setValue(SETTINGS_KEY, bool(done))


class TourOverlay(QWidget):
    PAD = 6

    def __init__(self, win, steps: Optional[List[TourStep]] = None):
        super().__init__(win)
        self.win = win
        self.steps = steps or build_steps()
        self.index = 0
        self._hole = QRect()
        self._done_step = False
        self._watching = None
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)

        self.card = QFrame(self)
        self.card.setObjectName("TourCard")
        self.card.setFixedWidth(360)
        self.card.setStyleSheet(
            "QFrame#TourCard { background: #20252D; border: 1px solid #3AC8E8; border-radius: 6px; }"
            "QLabel { color: #D6DBE1; } QLabel#TourTitle { color: #FFFFFF; font-size: 14px; font-weight: 600; }"
            "QLabel#TourTry { color: #F5B841; } QLabel#TourStep { color: #8C939C; }"
            "QCheckBox { color: #8C939C; }")
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        self.lbl_step = QLabel("")
        self.lbl_step.setObjectName("TourStep")
        self.lbl_title = QLabel("")
        self.lbl_title.setObjectName("TourTitle")
        self.lbl_title.setWordWrap(True)
        self.lbl_body = QLabel("")
        self.lbl_body.setWordWrap(True)
        self.lbl_try = QLabel("")
        self.lbl_try.setObjectName("TourTry")
        self.lbl_try.setWordWrap(True)
        for w in (self.lbl_step, self.lbl_title, self.lbl_body, self.lbl_try):
            lay.addWidget(w)
        self.chk_never = QCheckBox("Do not offer this tour again")
        self.chk_never.setChecked(True)
        lay.addWidget(self.chk_never)
        row = QHBoxLayout()
        self.btn_skip = QPushButton("Skip tour")
        self.btn_back = QPushButton("Back")
        self.btn_next = QPushButton("Next")
        self.btn_next.setDefault(True)
        row.addWidget(self.btn_skip)
        row.addStretch(1)
        row.addWidget(self.btn_back)
        row.addWidget(self.btn_next)
        lay.addLayout(row)
        self.btn_skip.clicked.connect(self.finish)
        self.btn_back.clicked.connect(lambda: self.go(self.index - 1))
        self.btn_next.clicked.connect(self._next)

        win.installEventFilter(self)
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(150)
        self._relayout_timer.timeout.connect(self._place)

    # ------------------------------------------------------------ flow
    def start(self) -> None:
        self.setGeometry(self.win.rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.go(0)

    def _next(self) -> None:
        if self.index >= len(self.steps) - 1:
            self.finish()
        else:
            self.go(self.index + 1)

    def finish(self) -> None:
        if self.chk_never.isChecked():
            set_tour_done(True)
        self._unwatch()
        self.win.removeEventFilter(self)
        self.hide()
        self.deleteLater()

    def go(self, index: int) -> None:
        self.index = max(0, min(index, len(self.steps) - 1))
        step = self.steps[self.index]
        self._unwatch()
        self._done_step = False
        if step.page:
            label = next((lbl for key, lbl, *_ in self.win.pages_config if key == step.page), step.page)
            try:
                self.win._switch_page(step.page, label)
            except Exception:  # noqa: BLE001 - a tour must never break the app
                pass
        self.lbl_step.setText(f"Step {self.index + 1} of {len(self.steps)}")
        self.lbl_title.setText(step.title)
        self.lbl_body.setText(step.body)
        self.lbl_try.setText(("Try it: " + step.try_it) if step.try_it else "")
        self.lbl_try.setVisible(bool(step.try_it))
        self.btn_back.setEnabled(self.index > 0)
        self.btn_next.setText("Finish" if self.index == len(self.steps) - 1 else "Next")
        self.chk_never.setVisible(self.index == len(self.steps) - 1)
        self._watch(step)
        self._relayout_timer.start()           # the page switch needs a layout pass before we can measure
        self._place()

    # ------------------------------------------------------------ watching the user's action
    def _watch(self, step: TourStep) -> None:
        var = _resolve(self.win, step.watch)
        if var is None or not hasattr(var, "value_changed"):
            return
        self._watching = var
        var.value_changed.connect(self._on_user_action)

    def _unwatch(self) -> None:
        if self._watching is not None:
            try:
                self._watching.value_changed.disconnect(self._on_user_action)
            except (RuntimeError, TypeError):
                pass
            self._watching = None

    def _on_user_action(self, *_):
        if self._done_step:
            return
        self._done_step = True
        self.lbl_try.setText("Done. Press Next to continue.")
        self.lbl_try.setVisible(True)
        self._place()

    # ------------------------------------------------------------ geometry
    def eventFilter(self, obj, ev):                # noqa: N802 (Qt API)
        if obj is self.win and ev.type() in (QEvent.Resize, QEvent.Move):
            self.setGeometry(self.win.rect())
            self._place()
        return False

    def _target_rect(self) -> QRect:
        w = _resolve(self.win, self.steps[self.index].target)
        if w is None or not w.isVisible():
            return QRect()
        top_left = w.mapTo(self.win, QPoint(0, 0))
        return QRect(top_left, w.size()).adjusted(-self.PAD, -self.PAD, self.PAD, self.PAD).intersected(self.rect())

    def _place(self) -> None:
        self._hole = self._target_rect()
        self.card.adjustSize()
        cw, ch = self.card.width(), self.card.sizeHint().height()
        self.card.resize(cw, ch)
        r, m = self.rect(), 16
        if self._hole.isNull():
            pos = QPoint((r.width() - cw) // 2, (r.height() - ch) // 2)
        else:
            h = self._hole
            candidates = [QPoint(h.right() + m, h.top()), QPoint(h.left() - cw - m, h.top()),
                          QPoint(h.left(), h.bottom() + m), QPoint(h.left(), h.top() - ch - m)]
            pos = next((p for p in candidates if QRect(p, self.card.size()).intersected(h).isNull()
                        and r.contains(QRect(p, self.card.size()))), None)
            if pos is None:                    # target fills the window: float the card at its bottom-right corner
                pos = QPoint(r.right() - cw - m, r.bottom() - ch - m)
        pos.setX(max(m, min(pos.x(), r.width() - cw - m)))
        pos.setY(max(m, min(pos.y(), r.height() - ch - m)))
        self.card.move(pos)
        # clicks inside the hole reach the real widgets; everywhere else the overlay swallows them
        region = QRegion(self.rect())
        if not self._hole.isNull():
            region = region.subtracted(QRegion(self._hole))
        self.setMask(region.united(QRegion(self.card.geometry())))
        self.raise_()                          # switching pages raises the Properties dock above the overlay
        self.update()

    def paintEvent(self, ev):                      # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRect(QRectF(self.rect()))
        if not self._hole.isNull():
            hole = QPainterPath()
            hole.addRoundedRect(QRectF(self._hole), 4, 4)
            path = path.subtracted(hole)
        p.fillPath(path, QColor(5, 8, 12, 165))
        if not self._hole.isNull():
            p.setPen(QPen(QColor("#3AC8E8"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self._hole), 4, 4)

    def keyPressEvent(self, ev):                   # noqa: N802 (Qt API)
        if ev.key() == Qt.Key_Escape:
            self.finish()
        elif ev.key() in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter):
            self._next()
        elif ev.key() == Qt.Key_Left:
            self.go(self.index - 1)
        else:
            super().keyPressEvent(ev)


def start_tour(win) -> TourOverlay:
    """Start (or restart) the tour on `win`."""
    old = getattr(win, "_tour", None)
    if old is not None:
        try:
            old.finish()
        except RuntimeError:
            pass
    win._tour = TourOverlay(win)
    win._tour.start()
    return win._tour


def offer_tour_on_first_run(win) -> None:
    """One-time offer shown after start-up (skipped in tests and when the user already finished/declined)."""
    if os.environ.get("SHARC_GUI_NO_RESTORE") or tour_done():
        return
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox(win)
    box.setWindowTitle("Welcome to SHARC")
    box.setText("Take a two-minute interactive tour of the interface?")
    box.setInformativeText("You can start it again any time from Help > Interactive tour.")
    yes = box.addButton("Start tour", QMessageBox.AcceptRole)
    box.addButton("Not now", QMessageBox.RejectRole)
    box.exec()
    if box.clickedButton() is yes:
        start_tour(win)
    else:
        set_tour_done(True)
