"""Link-budget window fed by the 3D view, and screenshots saved from it."""
import json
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

LINK = {"ue": 7, "bs": 12, "dist_m": 412.0, "freq_mhz": 3500.0, "bandwidth_mhz": 100.0, "tx_power_dbm": 7.0,
        "g_tx_dbi": 18.4, "fspl_db": 95.2, "g_rx_dbi": 5.0, "body_loss_db": 4.0, "rx_power_dbm": -68.8,
        "noise_dbm": -89.0, "snr_db": 20.2}


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_link_panel_shows_every_budget_line_and_clears():
    _app()
    from ui.components.preview_panels import LinkBudgetPanel
    panel = LinkBudgetPanel()
    panel.set_payload(json.dumps(LINK))
    text = panel.body.text()
    assert "UE 7" in panel.title.text() and "BS 12" in panel.title.text()
    for needle in ("412", "-95.2", "+18.4", "-68.8", "+20.2", "Free-space path loss", "SNR"):
        assert needle in text, needle
    panel.set_payload("garbage")
    assert panel.link is None and panel.body.text() == ""


def test_workbench_docks_follow_the_bridge(win):
    bridge = win.tab_preview._cesium_embed.bridge
    bridge.link_selected.emit(json.dumps(LINK))
    assert win.dock_link.isVisible() and win.link_panel.link["bs"] == 12
    assert win.dock_plots.windowTitle() == "Plots"          # its content comes from the engine (test_engine_plots)


PNG_1X1 = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def test_screenshot_is_saved_in_a_known_folder_and_reported(win, tmp_path, monkeypatch):
    monkeypatch.setenv("SHARC_SCREENSHOT_DIR", str(tmp_path))
    bridge = win.tab_preview._cesium_embed.bridge
    seen = []
    bridge.screenshot_saved.connect(seen.append)
    path = bridge.save_screenshot("sharc_scene_20261020_000000.png", PNG_1X1)
    assert path == str(tmp_path / "sharc_scene_20261020_000000.png")
    assert open(path, "rb").read(8) == b"\x89PNG\r\n\x1a\n"            # a real PNG on disk
    assert seen == [path]
    assert path in win.statusBar().currentMessage()                    # the user is told where it went


def test_screenshot_name_cannot_escape_the_folder(win, tmp_path, monkeypatch):
    monkeypatch.setenv("SHARC_SCREENSHOT_DIR", str(tmp_path))
    path = win.tab_preview._cesium_embed.bridge.save_screenshot("../../evil", PNG_1X1)
    assert os.path.dirname(path) == str(tmp_path) and path.endswith(".png")
