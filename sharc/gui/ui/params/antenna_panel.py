"""Radiation diagram shown at the top of every Antenna page of the parameter tree.

Polar plot of the horizontal and vertical cuts (dBi), peak gain and half-power beamwidths, all
from the engine antenna (`core.params.antenna_preview`). It redraws 250 ms after the last change
of a parameter of this antenna, and "Gain & directivity maps…" opens the full map window.
"""
from __future__ import annotations

from typing import Tuple

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from core.params import antenna_preview
from core.params.model import ScenarioModel

_BG, _FG, _GRID = "#1A1C1F", "#C8CDD3", "#3A3F46"
_H, _V = "#4FC3F7", "#FFB74D"
_RANGE_DB = 40.0


class AntennaPanel(QWidget):
    def __init__(self, model: ScenarioModel, prefix: Tuple[str, ...], title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AntennaPanel")
        self.model, self.prefix, self.title = model, prefix, title
        self._dotted = ".".join(prefix) + "."
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        self.fig = Figure(figsize=(4.2, 3.0), facecolor=_BG, tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setMinimumHeight(250)
        lay.addWidget(self.canvas)
        row = QHBoxLayout()
        self.summary = QLabel("")
        self.summary.setObjectName("PageSubtitle")
        self.summary.setWordWrap(True)
        row.addWidget(self.summary, 1)
        self.btn_maps = QPushButton("Gain && directivity maps…")
        self.btn_maps.setToolTip("Full gain and directivity maps, cuts and beamwidths of this antenna.")
        self.btn_maps.clicked.connect(self.open_maps)
        row.addWidget(self.btn_maps)
        lay.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.redraw)
        model.subscribe(self._on_change)
        self._maps_dialog = None
        self.redraw()

    def _on_change(self, key, _value) -> None:
        if key is None or key.startswith(self._dotted):
            self._timer.start()

    def _block(self):
        return antenna_preview.antenna_block(self.model.get, self.model.specs, self.prefix)

    def redraw(self) -> None:
        if not self.isVisibleTo(self.window()) and self.fig.axes:
            self._timer.start(1000)             # page hidden: try later, do not burn CPU now
            return
        res = antenna_preview.cuts(self._block())
        self.fig.clear()
        ax = self.fig.add_subplot(111, projection="polar")
        ax.set_facecolor(_BG)
        ax.tick_params(colors=_FG, labelsize=7)
        ax.grid(color=_GRID, linewidth=0.6)
        ax.set_theta_zero_location("N")
        ax.set_theta_direction(-1)
        if "error" in res:
            ax.set_yticklabels([])
            self.summary.setText(f"<span style='color:#e06c75'>No diagram: {res['error']}</span>")
            self.canvas.draw_idle()
            return
        peak = res["peak"]
        floor = peak - _RANGE_DB
        for deg, db, color, name in ((res["h_deg"], res["h_db"], _H, "Horizontal"),
                                     (res["v_deg"], res["v_db"], _V, "Vertical")):
            if res["symmetric"] and name == "Vertical":
                continue                        # identical cut for an axisymmetric pattern
            r = np.clip(np.asarray(db, float), floor, None) - floor
            ax.plot(np.radians(deg), r, color=color, linewidth=1.3, label=name)
        ticks = [10.0, 20.0, 30.0, _RANGE_DB]
        ax.set_rticks(ticks)
        ax.set_yticklabels([f"{floor + t:.0f}" for t in ticks], color=_FG, fontsize=6)
        ax.set_rlim(0, _RANGE_DB)
        if not res["symmetric"]:
            leg = ax.legend(loc="lower left", fontsize=7, frameon=False, bbox_to_anchor=(-0.15, -0.12))
            for t in leg.get_texts():
                t.set_color(_FG)

        def w(v):
            return f"{v:.1f}°" if v is not None else "—"
        if res["symmetric"]:
            text = f"Peak {peak:.1f} dBi · beamwidth (−3 dB) {w(res['hpbw_h'])} · axisymmetric"
        else:
            text = (f"Peak {peak:.1f} dBi · beamwidth (−3 dB) H {w(res['hpbw_h'])}, V {w(res['hpbw_v'])} "
                    f"· one beam on boresight")
        self.summary.setText(text + "<br><span style='color:gray'>Scale: dBi, 40 dB range. "
                                    "Computed by the engine antenna model.</span>")
        self.canvas.draw_idle()

    def open_maps(self) -> None:
        from ui.components.antenna_maps_dialog import show_maps
        try:
            data = antenna_preview.map_data(self._block())
        except Exception as exc:  # noqa: BLE001
            self.summary.setText(f"<span style='color:#e06c75'>Maps unavailable: {exc}</span>")
            return
        self._maps_dialog = show_maps(data, self.title, self.window())
