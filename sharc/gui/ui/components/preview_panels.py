"""Panels that accompany the 3D preview: the link budget of the clicked UE link, and the engine plots.

The link budget is fed with JSON by the 3D view (`PyBridge.link_selected`); the plots come from the engine map run
(`EngineMapRunner.result_ready`). Both live in docks of the workbench, so they stay readable next to the scene.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget


def _loads(payload: str) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(payload)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class LinkBudgetPanel(QWidget):
    """Link budget of one UE <- base-station link, as a table."""

    ROWS = [("Distance", "dist_m", "m", "{:.0f}"), ("Frequency", "freq_mhz", "MHz", "{:.0f}"),
            ("Bandwidth", "bandwidth_mhz", "MHz", "{:.0f}"),
            ("Tx power (after ohmic loss)", "tx_power_dbm", "dBm", "{:+.1f}"),
            ("Tx antenna gain toward the UE", "g_tx_dbi", "dBi", "{:+.1f}"),
            ("Free-space path loss", "fspl_db", "dB", "-{:.1f}"),
            ("UE antenna gain", "g_rx_dbi", "dBi", "{:+.1f}"), ("Body loss", "body_loss_db", "dB", "-{:.1f}"),
            ("Received power", "rx_power_dbm", "dBm", "{:+.1f}"),
            ("Noise (kTB + NF)", "noise_dbm", "dBm", "{:+.1f}"), ("SNR", "snr_db", "dB", "{:+.1f}")]

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        self.title = QLabel("Click a UE link in the 3D scene")
        self.title.setStyleSheet("font-weight: 600;")
        self.body = QLabel("")
        self.body.setTextFormat(Qt.RichText)
        lay.addWidget(self.title)
        lay.addWidget(self.body)
        lay.addStretch(1)
        self.link: Optional[Dict[str, Any]] = None
        self.setMinimumWidth(330)

    def set_payload(self, payload: str) -> None:
        link = _loads(payload)
        self.link = link
        if not link:
            self.title.setText("Click a UE link in the 3D scene")
            self.body.setText("")
            return
        self.title.setText(f"Link budget: BS {link.get('bs')} to UE {link.get('ue')}")
        rows = []
        for label, key, unit, fmt in self.ROWS:
            if key in link:
                strong = key in ("rx_power_dbm", "snr_db")
                val = fmt.format(float(link[key]))
                rows.append(f"<tr><td style='padding-right:14px;color:#A0A6AD'>{label}</td>"
                            f"<td align='right'>{'<b>' if strong else ''}{val}{'</b>' if strong else ''}</td>"
                            f"<td style='padding-left:6px;color:#8A9098'>{unit}</td></tr>")
        self.body.setText("<table cellspacing='3'>" + "".join(rows) + "</table>")


class PlotsPanel(QWidget):
    """Engine plots of the scenario (spectrum, interference by base station, I/N against distance) and the victim
    I/N of the same engine snapshot. Fed by `EngineMapRunner.result_ready`; drawn by `core.engine_plots`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        from core import engine_plots
        self._ep = engine_plots
        self.result: Optional[Dict[str, Any]] = None
        self.state = ""
        self.threshold_db: Optional[float] = -6.0
        self.palette = dict(engine_plots.DARK)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 4, 4)
        lay.setSpacing(8)
        self.summary = QLabel("")
        self.summary.setObjectName("PlotsSummary")
        self.summary.setTextFormat(Qt.RichText)
        self.summary.setWordWrap(True)
        self.summary.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.summary.setFixedWidth(250)
        lay.addWidget(self.summary)
        self.figure = Figure(layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumHeight(170)
        lay.addWidget(self.canvas, 1)
        self.setMinimumHeight(190)
        self.setObjectName("PlotsPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._apply_background()
        self._render()

    def _apply_background(self) -> None:
        """Summary and canvas share the plot background, whatever the dock around them uses."""
        self.setStyleSheet(f"#PlotsPanel, #PlotsSummary {{ background: {self.palette['bg']}; }}")

    def sizeHint(self):  # noqa: N802
        return QSize(1000, 240)

    # ----------------------------------------------------------------- inputs
    def set_engine(self, result: Optional[Dict[str, Any]]) -> None:
        self.result = result if isinstance(result, dict) else None
        self.state = ""
        self._render()

    def set_state(self, state: str) -> None:
        self.state = state or ""
        if self.state == "computing":
            self._render_summary()

    def set_threshold(self, on: bool, db: float) -> None:
        self.threshold_db = float(db) if on else None
        self._render()

    def refresh_theme(self, tokens: Dict[str, str]) -> None:
        t = tokens or {}
        self.palette = {"bg": t.get("bg_panel", "#1B1D20"), "fg": t.get("text_primary", "#D6D9DD"),
                        "muted": t.get("text_muted", "#8A9098"), "grid": t.get("border", "#33373D"),
                        "imt": t.get("warn", "#E8A13A"), "victim": t.get("accent", "#3AC8E8"),
                        "limit": t.get("danger", "#E0605A"), "ok": t.get("success", "#5DB36A"),
                        "noise": t.get("text_secondary", "#A0A6AD")}
        self._apply_background()
        self._render()

    # ----------------------------------------------------------------- drawing
    def _render(self) -> None:
        ep, pal = self._ep, self.palette
        if ep.available(self.result):
            ep.draw(self.figure, self.result, self.threshold_db, pal)
        else:
            self.figure.clear()
            self.figure.set_facecolor(pal["bg"])
            reason = (self.result or {}).get("unavailable")
            text = ("Engine plots appear here once the 3D scene is drawn." if not reason else
                    f"No engine plots for this scenario: {reason}.")
            self.figure.text(0.5, 0.5, text, ha="center", va="center", color=pal["muted"], fontsize=9, wrap=True)
        self.canvas.draw_idle()
        self._render_summary()

    def _render_summary(self) -> None:
        pal = self.palette
        s = self._ep.summary(self.result, self.threshold_db)
        rows = []
        if self.state == "computing":
            rows.append(f"<div style='color:{pal['victim']}'>Computing with the engine…</div>")
        if s["inr_db"] is None:
            rows.append(f"<div style='color:{pal['muted']}'>No victim I/N for this scenario.</div>")
            self.summary.setText("".join(rows))
            return
        col = pal["fg"] if s["meets"] is None else (pal["ok"] if s["meets"] else pal["limit"])
        rows.append(f"<div style='color:{pal['muted']};font-size:10px;letter-spacing:1px'>VICTIM I/N, ONE ENGINE "
                    f"SNAPSHOT</div><div style='color:{col};font-size:22px;font-weight:600'>{s['inr_db']:+.1f} dB</div>")
        if s["meets"] is not None:
            verdict = "within" if s["meets"] else "above"
            rows.append(f"<div style='color:{col}'>{verdict} the protection level I/N = {s['threshold_db']:g} dB"
                        f"</div>")
        parts = []
        if s["i_dbm"] is not None:
            parts.append(f"I = {s['i_dbm']:.1f} dBm")
        if s["noise_dbm"] is not None:
            parts.append(f"N = {s['noise_dbm']:.1f} dBm")
        if parts:
            rows.append(f"<div style='color:{pal['fg']};margin-top:6px'>{' · '.join(parts)}</div>")
        model = " · ".join(x for x in (s["channel"], s["link"], s["victim_antenna"]) if x)
        seed = f"seed {s['seed']} · " if s["seed"] is not None else ""
        active = f"{s['n_active_bs']} active base stations · " if s["n_active_bs"] else ""
        rows.append(f"<div style='color:{pal['muted']};margin-top:6px'>{model}<br>{active}{seed}"
                    f"{s['seconds'] or 0:.1f} s</div>")
        rows.append(f"<div style='color:{pal['muted']};margin-top:6px;font-size:10px'>Same draw as snapshot 1 of a "
                    f"run. Run the simulation for the statistics over all snapshots.</div>")
        self.summary.setText("".join(rows))
