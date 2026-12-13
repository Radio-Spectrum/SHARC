"""Generic System tab: schema comes from the engine, edits reach the YAML, pages follow the system."""
import os
import sys

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SHARC_GUI_NO_RESTORE", "1")

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def test_every_generic_system_has_fields(win):
    # `win` first: importing the engine before the Qt window exists crashes QtCharts on Windows.
    from core.system_schema import SYSTEM_CLASSES, schema
    for system in SYSTEM_CLASSES:
        assert schema(system), system


def test_edit_reaches_yaml_and_untouched_keeps_default(win):
    from core.yaml_builder import build_yaml_structure
    win.var_system.set("HAPS")
    tab = win.tab_system
    ed = tab._editors["HAPS"]["altitude"]
    ed.setText("21000")
    y = build_yaml_structure(win)
    assert y["haps"]["altitude"] == 21000.0
    assert y["haps"]["frequency"] == 27250.0      # untouched: default block value
    ed.setText("20000.0")                          # back to the engine default: nothing recorded
    assert "altitude" not in tab.edited("HAPS")


def test_pages_follow_system(win):
    win.var_system.set("MSS_SS")
    assert "system" in win._get_visible_page_keys()
    assert "victim" not in win._get_visible_page_keys()
    win.var_system.set("SINGLE_SPACE_STATION")
    assert "system" not in win._get_visible_page_keys()
    assert "victim" in win._get_visible_page_keys()
