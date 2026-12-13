"""Database stations: switching stations off and changing their antenna type reach the engine."""
import json
import os
import sys

import pytest
from PySide6.QtCore import Qt

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SHARC_GUI_NO_RESTORE", "1")

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _write_db(path):
    import pandas as pd
    pd.DataFrame({
        "latitude": [-15.70, -15.75, -15.80, -15.85], "longitude": [-47.90, -47.85, -47.80, -47.75],
        "azimute": [0, 120, 240, 0], "altura": [25, 25, 30, 30],
        "n_rows": [8] * 4, "n_columns": [8] * 4, "beamforming_gain": [18.0] * 4,
        "element_max_g": [5.0] * 4, "tx_power": [43.0] * 4, "sub_num_rows": [1] * 4, "downtilt": [6.0] * 4,
    }).to_csv(path, index=False)


def test_off_stations_and_antenna_type_reach_the_engine(win, tmp_path):
    import pandas as pd
    from core.yaml_builder import build_yaml_structure
    db = tmp_path / "db.csv"
    _write_db(db)
    tab = win.tab_database
    s = tab.state
    s.get("db_file").set(str(db))
    s.get("db_enabled").set(True)
    s.get("db_from_sites").set(True)
    s.get("db_from_antenna").set(True)
    tab.refresh_info()
    table = tab.station_table
    assert table.table.rowCount() == 4

    table.table.item(1, 0).setCheckState(Qt.Unchecked)   # station 2 OFF
    table.table.selectRow(2)
    table.preset_box.setCurrentText("Array 4x4")
    table._apply_preset_selected()

    block = build_yaml_structure(win)["database"]
    derived = pd.read_csv(block["database_file_name"])
    assert len(derived) == 3                           # one station left out
    assert list(derived["azimute"]) == [0, 240, 0]
    assert derived.loc[1, "n_rows"] == 4 and derived.loc[1, "n_columns"] == 4
    assert abs(derived.loc[1, "beamforming_gain"] - 12.04) < 0.01
    assert pd.read_csv(db).shape[0] == 4               # original untouched
    saved = json.loads(s.get("db_overrides").get())
    assert saved["disabled"] == [1] and "2" in saved["antenna"]


def test_no_edits_use_original_file(win, tmp_path):
    from core.yaml_builder import build_yaml_structure
    db = tmp_path / "db.csv"
    _write_db(db)
    s = win.tab_database.state
    s.get("db_overrides").set("")
    s.get("db_file").set(str(db))
    s.get("db_enabled").set(True)
    assert build_yaml_structure(win)["database"]["database_file_name"] == str(db)
