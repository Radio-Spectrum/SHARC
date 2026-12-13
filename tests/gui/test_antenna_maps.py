"""Antenna gain / directivity maps: numbers come from the engine antenna; physics sanity checks."""
import os
import sys

import numpy as np
import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SHARC_GUI_NO_RESTORE", "1")

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def test_omni_has_zero_dbi_directivity(win):
    # `win` first: engine imports before the Qt window crash QtCharts on Windows
    from core.antenna_maps import maps_for_pattern
    r = maps_for_pattern("OMNI", {"gain": 0.0})
    assert abs(r["peak_directivity"]) < 0.05
    assert abs(r["efficiency_db"]) < 0.05


def test_isotropic_integral_is_4pi():
    """integral(1 dOmega) over the map grid must be 4*pi (checks the cos(el) weighting)."""
    from core.antenna_maps import _grid_integral
    az = np.arange(-180.0, 180.0 + 1e-6, 3.0)
    el = np.arange(-90.0, 90.0 + 1e-6, 2.5)
    val = _grid_integral({"dphi": az, "elev": el, "gain": np.zeros((el.size, az.size))})
    assert val == pytest.approx(4 * np.pi, rel=1e-3)


def test_directivity_shifts_gain_by_constant(win):
    from core.antenna_maps import maps_for_pattern
    r = maps_for_pattern("ITU-R F.699", {})
    shift = r["directivity"] - r["gain"]
    assert np.allclose(shift, shift.flat[0])
    assert r["hpbw_az"] and 1.0 < r["hpbw_az"] < 20.0


def test_editor_opens_maps_window(win):
    win.var_system.set("SINGLE_SPACE_STATION")
    dlg = win.tab_victim.ant_section.editor.show_maps()
    assert dlg is not None and dlg.summary.text().startswith("Peak gain")
    dlg.close()
