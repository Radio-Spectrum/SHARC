"""Preview plots drawn from one engine snapshot (core.engine_plots) and the Plots dock that shows them.

The fixtures in tests/gui/data are real `core.engine_maps.victim_inr_map` results (3500 MHz, 100 MHz IMT macro
network, downlink, FSPL, seed 157): an earth station co-channel, the same earth station at 3620 MHz / 20 MHz with only
the 3GPP E-UTRA spectral mask (adjacent channel), and a satellite victim with no ground map.
"""
import json
import os
import sys

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

from core import engine_plots  # noqa: E402

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _load(name):
    with open(os.path.join(DATA, f"engine_result_{name}.json"), encoding="utf-8") as fh:
        return json.load(fh)


ES, ES_ADJ, SSS = _load("es"), _load("es_adjacent"), _load("sss")


def _texts(fig):
    out = []
    for ax in fig.axes:
        out += [ax.get_title(loc="left"), ax.get_xlabel(), ax.get_ylabel()]
        out += [t.get_text() for t in ax.texts]
        leg = ax.get_legend()
        if leg:
            out += [t.get_text() for t in leg.get_texts()]
    return " | ".join(out)


# ------------------------------------------------------------------------------------------------- numbers
def test_crossing_is_interpolated_between_the_last_point_above_and_the_next():
    assert engine_plots.crossing_km([0, 1, 2, 3], [20, 10, 0, -10], -6.0) == pytest.approx(2.6)
    assert engine_plots.crossing_km([0, 1, 2], [-20, -30, -40], -6.0) is None        # never above
    assert engine_plots.crossing_km([0, 1, 2], [10, 5, 1], -6.0) == 2.0                # above to the end
    assert engine_plots.crossing_km([0, 1, 2, 3], [10, None, 0, -10], -6.0) == pytest.approx(2.6)


def test_crossing_of_the_real_earth_station_curve_is_where_the_curve_meets_the_level():
    d = ES["plots"]["distance"]
    thr = 60.0
    x = engine_plots.crossing_km(d["r_km"], d["inr_db"], thr)
    assert x is not None and 0.0 < x < d["r_km"][-1]
    beyond = [v for r, v in zip(d["r_km"], d["inr_db"]) if r > x and v is not None]
    assert beyond and max(beyond) <= thr


def test_summary_takes_the_engine_numbers_and_judges_against_the_level():
    s = engine_plots.summary(ES, -6.0)
    assert s["inr_db"] == pytest.approx(97.318, abs=1e-3)
    assert (s["i_dbm"], s["noise_dbm"], s["n_active_bs"]) == (3.34, -93.98, 57)
    assert s["meets"] is False and s["channel"] == "FSPL" and s["link"] == "downlink"
    assert engine_plots.summary(SSS, -6.0)["meets"] is True                  # -33.9 dB is below -6 dB
    assert engine_plots.summary(SSS, None)["meets"] is None                   # no level, no verdict
    assert engine_plots.summary({"unavailable": "x"}, -6.0)["inr_db"] is None


def test_total_interference_is_the_power_sum_of_the_base_stations():
    """The bars are per base station; their power sum must give back the engine total (top 20 of 57 kept)."""
    import math
    for res in (ES, SSS, ES_ADJ):
        p = res["plots"]
        total = 10 * math.log10(sum(10 ** (c["i_dbm"] / 10) for c in p["contrib"]))
        assert total == pytest.approx(p["i_dbm"], abs=0.2)


def test_inr_is_interference_over_noise():
    for res in (ES, SSS, ES_ADJ):
        p = res["plots"]
        assert res["victim"]["inr_db"] == pytest.approx(p["i_dbm"] - p["noise_dbm"], abs=0.02)


# ------------------------------------------------------------------------------------------------- drawing
def test_ground_victim_gets_spectrum_bars_and_distance():
    fig = Figure()
    axes = engine_plots.draw(fig, ES, -6.0, engine_plots.DARK)
    assert len(axes) == 3
    text = _texts(fig)
    for needle in ("Spectrum", "Interference by base station", "I/N against distance", "co-channel overlap 100 MHz",
                   "top 12 of 57 active base stations", "I/N = -6 dB"):
        assert needle in text, needle
    FigureCanvasAgg(fig).draw()                                 # really renders, not only builds artists


def test_satellite_victim_has_no_distance_plot():
    fig = Figure()
    assert len(engine_plots.draw(fig, SSS, -6.0, engine_plots.LIGHT)) == 2
    FigureCanvasAgg(fig).draw()


def test_adjacent_channel_draws_the_engine_mask_and_no_overlap():
    spec = ES_ADJ["plots"]["spectrum"]
    assert spec["mask"] and len(spec["mask"]["f_mhz"]) > 100
    assert max(spec["mask"]["dbm_mhz"]) < spec["psd_dbm_mhz"]["max"]          # out of band is below in band
    fig = Figure()
    ax = engine_plots.draw(fig, ES_ADJ, -6.0, engine_plots.DARK)[0]
    labels = [ln.get_label() for ln in ax.get_lines()]
    assert any("mask" in lb.lower() for lb in labels), labels
    assert "no overlap: only adjacent-channel paths" in _texts(fig)
    FigureCanvasAgg(fig).draw()


def test_threshold_moves_the_level_line_on_the_bar_plot():
    def level_x(thr):
        fig = Figure()
        ax = engine_plots.draw(fig, ES, thr, engine_plots.DARK)[1]
        xs = [ln.get_xdata()[0] for ln in ax.get_lines() if "I/N" in ln.get_label()]
        return xs[0] if xs else None
    a, b = level_x(-6.0), level_x(-12.0)
    assert a is not None and b is not None
    assert a - b == pytest.approx(6.0, abs=0.01)                                # N + level, in dBm
    assert level_x(None) is None


# ------------------------------------------------------------------------------------------------- Plots dock
def _app():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_plots_dock_shows_the_engine_result_and_its_verdict():
    _app()
    from ui.components.preview_panels import PlotsPanel
    panel = PlotsPanel()
    panel.resize(1000, 260)
    assert "once the 3D scene is drawn" in panel.figure.texts[0].get_text()
    panel.set_threshold(True, -6.0)
    panel.set_engine(ES)
    assert len(panel.figure.axes) == 3
    text = panel.summary.text()
    assert "+97.3 dB" in text and "above the protection level" in text and "57 active base stations" in text
    panel.set_engine(SSS)
    assert len(panel.figure.axes) == 2 and "within the protection level" in panel.summary.text()
    panel.set_threshold(False, -6.0)
    assert "protection level" not in panel.summary.text()


def test_plots_dock_explains_why_there_is_nothing_to_plot():
    _app()
    from ui.components.preview_panels import PlotsPanel
    panel = PlotsPanel()
    panel.set_engine({"unavailable": "the IMT network is the victim in this scenario"})
    assert not panel.figure.axes
    assert "the IMT network is the victim" in panel.figure.texts[0].get_text()
    panel.set_state("computing")
    assert "Computing with the engine" in panel.summary.text()


def test_plots_dock_follows_the_engine_runner_and_the_theme(win):
    runner = win.tab_preview.engine_maps
    runner.result_ready.emit(SSS)
    assert win.plots_panel.result is SSS and len(win.plots_panel.figure.axes) == 2
    win.plots_panel.refresh_theme({"bg_panel": "#FFFFFF", "text_primary": "#000000"})
    assert win.plots_panel.palette["bg"] == "#FFFFFF"
    win.plots_panel.refresh_theme(win.tk)
