"""Window with the gain map, directivity map and principal-plane cuts of an antenna.

Input is the dict returned by `core.antenna_maps.analyse` (so the numbers come from the engine's
antenna, never from a GUI approximation). Maps are azimuth x elevation, boresight at the peak, with
-3/-10/-20 dB contours; hovering shows the value under the cursor.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QTabWidget, QVBoxLayout, QWidget

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure

_BG = "#1A1C1F"
_FG = "#C8CDD3"
_GRID = "#30343A"


def _style_axes(ax) -> None:
    ax.set_facecolor(_BG)
    ax.tick_params(colors=_FG, labelsize=8)
    for s in ax.spines.values():
        s.set_color("#4A4F57")
    ax.xaxis.label.set_color(_FG)
    ax.yaxis.label.set_color(_FG)
    ax.title.set_color(_FG)


class _MapCanvas(QWidget):
    """One azimuth x elevation heat map with contours and a hover read-out."""

    def __init__(self, data: Dict[str, Any], key: str, label: str, parent=None):
        super().__init__(parent)
        self._data, self._key, self._label = data, key, label
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.fig = Figure(figsize=(6, 3.4), facecolor=_BG, tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.fig)
        lay.addWidget(NavigationToolbar2QT(self.canvas, self))
        lay.addWidget(self.canvas, 1)
        self.readout = QLabel(" ")
        lay.addWidget(self.readout)
        self._draw()
        self.canvas.mpl_connect("motion_notify_event", self._hover)

    def _draw(self) -> None:
        d = self._data
        z = np.asarray(d[self._key], dtype=float)
        az, el = np.asarray(d["dphi"], float), np.asarray(d["elev"], float)
        top = float(np.nanmax(z))
        ax = self.fig.add_subplot(111)
        _style_axes(ax)
        im = ax.imshow(z, origin="lower", aspect="auto", cmap="turbo", vmin=top - 60.0, vmax=top,
                       extent=(az[0], az[-1], el[0], el[-1]), interpolation="nearest")
        levels = [top - 20.0, top - 10.0, top - 3.0]
        cs = ax.contour(az, el, z, levels=levels, colors=["#FFFFFF"], linewidths=0.6)
        ax.clabel(cs, fmt=lambda v: f"{v - top:+.0f} dB", fontsize=7, colors="#FFFFFF")
        ax.plot([d["peak_az"]], [d["peak_el"]], "+", color="white", ms=10, mew=1.2)
        ax.set_xlabel("Azimuth offset from boresight [deg]")
        ax.set_ylabel("Elevation [deg]")
        ax.set_title(f"{self._label}   peak {top:.1f} dBi", fontsize=10)
        ax.grid(color=_GRID, lw=0.4)
        cb = self.fig.colorbar(im, ax=ax, pad=0.01)
        cb.set_label("dBi", color=_FG)
        cb.ax.tick_params(colors=_FG, labelsize=8)
        self._ax = ax

    def _hover(self, ev) -> None:
        if ev.inaxes is not self._ax or ev.xdata is None:
            return
        d = self._data
        z = np.asarray(d[self._key], dtype=float)
        ix = int(np.abs(np.asarray(d["dphi"], float) - ev.xdata).argmin())
        iy = int(np.abs(np.asarray(d["elev"], float) - ev.ydata).argmin())
        self.readout.setText(f"az {ev.xdata:+.1f}   el {ev.ydata:+.1f}   {z[iy, ix]:.1f} dBi "
                             f"({z[iy, ix] - float(np.nanmax(z)):+.1f} dB from peak)")


class _CutsCanvas(QWidget):
    def __init__(self, data: Dict[str, Any], parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.fig = Figure(figsize=(6, 3.4), facecolor=_BG, tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.fig)
        lay.addWidget(NavigationToolbar2QT(self.canvas, self))
        lay.addWidget(self.canvas, 1)
        az, el = np.asarray(data["dphi"], float), np.asarray(data["elev"], float)
        g, dd = np.asarray(data["gain"], float), np.asarray(data["directivity"], float)
        iy = int(np.abs(el - data["peak_el"]).argmin())
        ix = int(np.abs(az - data["peak_az"]).argmin())
        for n, (x, gc, dc, xl, ttl) in enumerate((
                (az, g[iy, :], dd[iy, :], "Azimuth offset [deg]", f"Azimuth cut at el {data['peak_el']:+.1f}"),
                (el, g[:, ix], dd[:, ix], "Elevation [deg]", f"Elevation cut at az {data['peak_az']:+.1f}"))):
            ax = self.fig.add_subplot(1, 2, n + 1)
            _style_axes(ax)
            ax.plot(x, gc, color="#3AC8E8", lw=1.0, label="Gain")
            ax.plot(x, dc, color="#F5B841", lw=1.0, ls="--", label="Directivity")
            ax.set_ylim(float(np.nanmax(gc)) - 60.0, float(np.nanmax(dd)) + 3.0)
            ax.set_xlabel(xl)
            ax.set_ylabel("dBi")
            ax.set_title(ttl, fontsize=9)
            ax.grid(color=_GRID, lw=0.4)
            leg = ax.legend(fontsize=8, facecolor=_BG, edgecolor="#4A4F57")
            for t in leg.get_texts():
                t.set_color(_FG)


def summary_text(d: Dict[str, Any]) -> str:
    def w(v: Optional[float]) -> str:
        return "open (beam does not close in the grid)" if v is None else f"{v:.2f} deg"
    lines = [
        f"Peak gain {d['peak']:.2f} dBi   |   peak directivity {d['peak_directivity']:.2f} dBi   |   "
        f"gain - directivity {d['efficiency_db']:+.2f} dB",
        f"Half-power beamwidth: azimuth {w(d['hpbw_az'])}, elevation {w(d['hpbw_el'])}   |   "
        f"directivity integral: {d['integral_method']}",
    ]
    if d.get("envelope_warning"):
        lines.append("Note: " + d["envelope_warning"])
    return "\n".join(lines)


class AntennaMapsDialog(QDialog):
    def __init__(self, data: Dict[str, Any], title: str = "Antenna", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Antenna maps - {title}")
        self.resize(860, 620)
        lay = QVBoxLayout(self)
        self.summary = QLabel(summary_text(data))
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        tabs = QTabWidget()
        tabs.addTab(_MapCanvas(data, "gain", "Gain map", self), "Gain map")
        tabs.addTab(_MapCanvas(data, "directivity", "Directivity map", self), "Directivity map")
        tabs.addTab(_CutsCanvas(data, self), "Cuts")
        lay.addWidget(tabs, 1)


def show_maps(data: Dict[str, Any], title: str, parent=None) -> AntennaMapsDialog:
    dlg = AntennaMapsDialog(data, title, parent)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    dlg.show()
    return dlg
