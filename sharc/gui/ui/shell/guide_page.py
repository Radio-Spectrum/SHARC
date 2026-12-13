"""Getting Started document tab: a menu of guides, one per service SHARC can model plus lessons on each area of the
application. Choosing one shows what it covers; "Start interactive guide" plays it as an interactive tour over the
real interface (`ui/shell/tour.py`): every step opens its page, cuts out the parameters it is about, lets the user
edit them in place and notices when they did.

Content lives in `core/guides.py`; nothing here invents a value.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import qtawesome as qta
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from core.guides import GROUPS, Guide, GuideStep, find_guide, guides_in


def _label(text: str, name: str, wrap: bool = True) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName(name)
    lbl.setWordWrap(wrap)
    return lbl


def tour_steps(guide: Guide):
    """GuideSteps as TourSteps: parameter steps point at their rows, or at the Properties panel."""
    from ui.shell.tour import TourStep

    def target(s: GuideStep) -> Optional[str]:
        if s.target:
            return s.target
        return "dock_properties" if s.page and s.page.startswith("param:") else None
    return [TourStep(s.key, s.title, s.concept, page=s.page, target=target(s), try_it=s.action, keys=s.keys,
                     apply=s.apply, tip=s.tip) for s in guide.steps]


def start_guide(win, guide: Guide, first: int = 0):
    """Play `guide` as an interactive tour over `win` (replaces a tour already running)."""
    from ui.shell.tour import TourOverlay
    old = getattr(win, "_tour", None)
    if old is not None:
        try:
            old.finish()
        except RuntimeError:
            pass
    win._tour = TourOverlay(win, tour_steps(guide), offer_never=False, heading=guide.title)
    win._tour.start()
    if first:
        win._tour.go(first)
    return win._tour


class PathDiagram(QWidget):
    """Interferer -> propagation path -> victim: the picture every interference study starts from."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = ("", "", "")
        self._tk: Dict[str, str] = {}
        self.setMinimumHeight(84)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_path(self, path, tokens) -> None:
        self._path = tuple(path)
        self._tk = dict(tokens or {})
        self.setVisible(any(self._path))
        self.update()

    def sizeHint(self):                                  # noqa: N802 (Qt API)
        return QSize(360, 84)

    def paintEvent(self, _ev):                           # noqa: N802 (Qt API)
        t = self._tk
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        box_w = min(150.0, (w - 24) * 0.36)
        top, bh = 18.0, h - 22.0
        boxes = (QRectF(2, top, box_w, bh), QRectF(w - box_w - 2, top, box_w, bh))
        colors = (t.get("warn", "#F5B841"), t.get("accent", "#3AC8E8"))
        small = QFont(self.font())
        small.setPointSizeF(max(6.5, small.pointSizeF() - 2))
        small.setBold(True)
        body = QFont(self.font())
        body.setBold(True)
        for rect, cap, col, text in zip(boxes, ("INTERFERER", "VICTIM"), colors, (self._path[0], self._path[2])):
            p.setPen(QPen(QColor(col), 1.6))
            p.setBrush(QColor(t.get("bg_card", "#20252D")))
            p.drawRoundedRect(rect, 6, 6)
            p.setFont(small)
            p.setPen(QColor(col))
            p.drawText(QRectF(rect.left(), 0, rect.width(), top - 3), Qt.AlignHCenter | Qt.AlignBottom, cap)
            p.setFont(body)
            p.setPen(QColor(t.get("text_primary", "#E6E9ED")))
            p.drawText(rect.adjusted(6, 2, -6, -2), Qt.AlignCenter | Qt.TextWordWrap, text)
        x0, x1, y = boxes[0].right() + 6, boxes[1].left() - 6, top + bh / 2
        muted = QColor(t.get("text_muted", "#8C939C"))
        p.setPen(QPen(muted, 1.6, Qt.DashLine))
        p.drawLine(QPointF(x0, y), QPointF(x1 - 8, y))
        head = QPainterPath(QPointF(x1, y))
        head.lineTo(x1 - 10, y - 5)
        head.lineTo(x1 - 10, y + 5)
        head.closeSubpath()
        p.fillPath(head, muted)
        p.setFont(self.font())
        p.setPen(QColor(t.get("text_secondary", "#C2C8CF")))
        p.drawText(QRectF(x0, top, x1 - x0, bh / 2 - 4), Qt.AlignHCenter | Qt.AlignBottom | Qt.TextWordWrap,
                   self._path[1])


class GuideCard(QFrame):
    chosen = Signal(str)
    started = Signal(str)

    def __init__(self, guide: Guide, parent=None):
        super().__init__(parent)
        self.guide = guide
        self.setObjectName("GuideCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(guide.summary + "\nDouble-click to start the interactive guide.")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(28, 28)
        lay.addWidget(self.icon, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(_label(guide.title, "CardTitle"))
        col.addWidget(_label(guide.summary, "CardSummary"))
        lay.addLayout(col, 1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

    def refresh_icons(self, tokens) -> None:
        self.icon.setPixmap(qta.icon(self.guide.glyph, color=tokens.get("accent", "#3AC8E8")).pixmap(QSize(26, 26)))

    def set_selected(self, on: bool) -> None:
        if bool(self.property("selected")) != on:
            self.setProperty("selected", on)
            self.style().unpolish(self)
            self.style().polish(self)

    def mouseReleaseEvent(self, ev):                     # noqa: N802 (Qt API)
        if ev.button() == Qt.LeftButton:
            self.chosen.emit(self.guide.key)
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev):                 # noqa: N802 (Qt API)
        if ev.button() == Qt.LeftButton:
            self.started.emit(self.guide.key)
        super().mouseDoubleClickEvent(ev)


class GettingStartedPage(QWidget):
    """Document tab: the menu of guides and, on the right, what the chosen guide covers."""

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.setObjectName("GuidePage")
        self._cards: List[GuideCard] = []
        self.selected: Optional[Guide] = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ---- the menu
        menu = QWidget()
        menu.setObjectName("GuideMenu")
        ml = QVBoxLayout(menu)
        ml.setContentsMargins(24, 18, 18, 18)
        ml.setSpacing(10)
        ml.addWidget(_label("Getting started", "GuidePageTitle", wrap=False))
        ml.addWidget(_label(
            "Pick the service you want to study and SHARC walks you through its set-up on the real interface, "
            "one step at a time: what to set, why it matters, and the engine options that model it. The lessons "
            "at the bottom explain each part of the application.", "GuideIntro"))
        for key, title, hint in GROUPS:
            guides = guides_in(key)
            if not guides:
                continue
            ml.addSpacing(6)
            ml.addWidget(_label(title.upper(), "ColumnTitle", wrap=False))
            ml.addWidget(_label(hint, "GuideMuted"))
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(8)
            for i, g in enumerate(guides):
                card = GuideCard(g)
                card.chosen.connect(self.select)
                card.started.connect(self.start)
                self._cards.append(card)
                grid.addWidget(card, i // 2, i % 2)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            ml.addLayout(grid)
        ml.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("GuideScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(menu)
        lay.addWidget(scroll, 1)

        # ---- details of the chosen guide
        side = QFrame()
        side.setObjectName("GuideDetails")
        side.setFixedWidth(400)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(18, 18, 18, 18)
        sl.setSpacing(10)
        self.lbl_title = _label("Choose a guide", "GuideTitle")
        self.lbl_overview = _label("Click a card to see what the guide covers; double-click it to start right away.",
                                   "GuideText")
        self.diagram = PathDiagram()
        self.diagram.setVisible(False)
        self.lbl_steps_head = _label("WHAT YOU WILL DO", "ColumnTitle", wrap=False)
        self.lbl_steps = _label("", "GuideSteps")
        self.lbl_steps.setTextFormat(Qt.RichText)
        self.btn_start = QPushButton("Start interactive guide")
        self.btn_start.setObjectName("GuideStart")
        self.btn_start.setMinimumHeight(34)
        self.btn_start.clicked.connect(lambda: self.selected and self.start(self.selected.key))
        for w in (self.lbl_title, self.lbl_overview, self.diagram, self.lbl_steps_head):
            sl.addWidget(w)
        steps_scroll = QScrollArea()
        steps_scroll.setObjectName("GuideStepsScroll")
        steps_scroll.setWidgetResizable(True)
        steps_scroll.setFrameShape(QFrame.NoFrame)
        steps_scroll.setWidget(self.lbl_steps)
        self.lbl_steps.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        sl.addWidget(steps_scroll, 1)
        sl.addWidget(self.btn_start)
        self.lbl_steps_head.setVisible(False)
        self.btn_start.setEnabled(False)
        lay.addWidget(side)
        self.refresh_theme(getattr(win, "tk", {}) or {})

    # ------------------------------------------------------------------ actions
    def select(self, key: str) -> bool:
        guide = find_guide(key)
        if guide is None:
            return False
        self.selected = guide
        for c in self._cards:
            c.set_selected(c.guide.key == key)
        self.lbl_title.setText(guide.title)
        self.lbl_overview.setText(guide.overview)
        self.diagram.set_path(guide.path, getattr(self.win, "tk", {}) or {})
        items = "".join(f"<li><b>{s.title}</b></li>" for s in guide.steps)
        self.lbl_steps.setText(f"<ol style='margin-left:-20px'>{items}</ol>")
        self.lbl_steps_head.setVisible(True)
        self.btn_start.setEnabled(True)
        return True

    def start(self, key: str):
        if not self.select(key):
            return None
        return start_guide(self.win, self.selected)

    def refresh_theme(self, tokens) -> None:
        for c in self._cards:
            c.refresh_icons(tokens)
        if self.selected is not None:
            self.diagram.set_path(self.selected.path, tokens)
