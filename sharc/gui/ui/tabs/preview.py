from __future__ import annotations

import os
from typing import Any, Dict, Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QCheckBox, QLineEdit, QLabel, QGroupBox, QScrollArea, QTextEdit,
    QDialog, QTabWidget, QStackedWidget, QMessageBox
)
from PySide6.QtCore import Qt, QTimer

try:
    from PySide6 import QtWebEngineWidgets  # noqa: F401
    HAS_WEBENGINE = True
except ImportError:
    HAS_WEBENGINE = False

HAS_CESIUM = False
if HAS_WEBENGINE:
    try:
        from web.cesium_preview.spike_widget import CesiumSpikeWidget
        from web.cesium_preview.local_server import _WEB_ROOT as _CESIUM_WEB_ROOT
        HAS_CESIUM = os.path.isdir(os.path.join(_CESIUM_WEB_ROOT, "vendor", "cesium"))
    except ImportError as _cesium_err:
        print(f"[preview] CesiumJS unavailable: {_cesium_err}")
        HAS_CESIUM = False

from utils import build_yaml_text
from core.state import SharcVar
from core.geometry_3d import Geometry3DMixin
from core.scene_builder import SceneBuilderMixin
from core.cesium_bridge import CesiumBridgeMixin

from ui.tabs.assets.preview_tab.preview_detection import (
    get_current_yaml as _get_current_yaml,
    detect_system_type as _detect_system_type_fn,
    detect_topology_type as _detect_topology_type_fn,
)
from ui.tabs.assets.preview_tab.preview_catalog import (
    update_sim_summary as _update_sim_summary_fn,
    update_supported_catalog as _update_supported_catalog_fn,
)
from ui.tabs.assets.preview_tab.spectrum_widget import SpectrumWidget

# ---------------------------------------------------------------------------
# Preview Tab Principal
# ---------------------------------------------------------------------------
class PreviewTab(QWidget, Geometry3DMixin, SceneBuilderMixin, CesiumBridgeMixin):
    """
    Preview Tab — CesiumJS 3D Globe rendering engine.
    """

    def __init__(self, app: Any, parent_frame=None):
        super().__init__(parent_frame)
        self.app = app

        if not hasattr(self.app, "show_borders"):
            self.app.show_borders = SharcVar(True, bool)
        if not hasattr(self.app, "plot_engine"):
            self.app.plot_engine = SharcVar("cesium", str)
        if not hasattr(self.app, "show_beamwidth"):
            self.app.show_beamwidth = SharcVar(True, bool)
        if not hasattr(self.app, "var_auto_beamwidth"):
            self.app.var_auto_beamwidth = SharcVar(True, bool)
        if not hasattr(self.app, "var_beamwidth_deg"):
            self.app.var_beamwidth_deg = SharcVar("2.0", str)
        if not hasattr(self.app, "var_show_gainmap"):
            self.app.var_show_gainmap = SharcVar(False, bool)
        if not hasattr(self.app, "var_gain_vmin"):
            self.app.var_gain_vmin = SharcVar("-10", str)
        if not hasattr(self.app, "var_gain_vmax"):
            self.app.var_gain_vmax = SharcVar("50", str)

        self._cesium_embed: Optional["CesiumSpikeWidget"] = None

        self._build_ui()

    def _build_ui(self):
        # A aba é só a vista 3D: ocupa todo o documento. Os controles ficam
        # em `controls_panel` (dock "View") e o espectro em `spectrum_widget`
        # (aba própria), ambos acoplados pela casca (ui/shell/workbench.py).
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self._lbl_scenario = QLabel("", self)  # texto de cenário (usado por plot_engines)
        self._lbl_scenario.hide()

        if HAS_CESIUM:
            self._cesium_embed = CesiumSpikeWidget(
                scene_provider=self._cesium_scene_provider, embedded=True)
            self._view_stack = QStackedWidget(self)             # CesiumJS, or Godot 4 (cinematic) on the same scene
            self._view_stack.addWidget(self._cesium_embed)
            main_layout.addWidget(self._view_stack)
            self._cesium_embed.ready.connect(self._draw_preview)
            self._cesium_embed.center_picked.connect(self._on_center_picked)
            self._cesium_embed.bridge.resample_requested.connect(self._resample_sites)
        else:
            lbl_no_cesium = QLabel(
                "CesiumJS not available.\n\n"
                "Install PySide6-WebEngine and fetch the vendored Cesium build\n"
                "(see sharc/gui/web/cesium_preview/local_server.py)."
            )
            lbl_no_cesium.setAlignment(Qt.AlignCenter)
            lbl_no_cesium.setObjectName("StatusMsg")
            main_layout.addWidget(lbl_no_cesium)

        self._spectrum_widget = SpectrumWidget(self.app)
        self.spectrum_widget = self._spectrum_widget

        # ═══════════════════════════════════════════════
        # RIGHT SIDEBAR (Controls & Summaries)
        # ═══════════════════════════════════════════════
        self.right_scroll = QScrollArea()
        self.right_scroll.setWidgetResizable(True)
        self.right_scroll.setMinimumWidth(300)
        self.right_scroll.setFrameShape(QScrollArea.NoFrame)
        self.controls_panel = self.right_scroll
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)

        # --- 1. Main Action ---
        btn_refresh = QPushButton("Refresh Preview")
        btn_refresh.setObjectName("ActionBtn")
        btn_refresh.clicked.connect(self._draw_preview)
        right_layout.addWidget(btn_refresh)

        self.btn_godot = QPushButton("Cinematic 3D (Godot)")
        self.btn_godot.setCheckable(True)
        self.btn_godot.setEnabled(HAS_CESIUM)
        self.btn_godot.setToolTip("Draw the same scene with Godot 4 over the photorealistic Cesium ion tiles: "
                                  "atmosphere, sun shadows, light shafts. Mouse: orbit, pan, zoom; C = cinematic orbit.")
        self.btn_godot.toggled.connect(self.set_godot_mode)
        right_layout.addWidget(self.btn_godot)

        # --- 2. Display Options ---
        frm_vis = QGroupBox("Display Options")
        l_vis = QVBoxLayout(frm_vis)

        cb_borders = QCheckBox("Show country borders")
        self.app.show_borders.value_changed.connect(cb_borders.setChecked)
        cb_borders.toggled.connect(lambda v: (self.app.show_borders.set(v), self._draw_preview()))
        cb_borders.setChecked(self.app.show_borders.get())
        l_vis.addWidget(cb_borders)

        cb_footprint = QCheckBox("Show satellite footprint")
        self.app.show_beamwidth.value_changed.connect(cb_footprint.setChecked)
        cb_footprint.toggled.connect(lambda v: (self.app.show_beamwidth.set(v), self._draw_preview()))
        cb_footprint.setChecked(self.app.show_beamwidth.get())
        l_vis.addWidget(cb_footprint)

        # Auto BW
        f_bw = QHBoxLayout()
        cb_auto_bw = QCheckBox("Auto BW")
        self.app.var_auto_beamwidth.value_changed.connect(cb_auto_bw.setChecked)
        cb_auto_bw.toggled.connect(lambda v: (self.app.var_auto_beamwidth.set(v), self._draw_preview()))
        cb_auto_bw.setChecked(self.app.var_auto_beamwidth.get())
        
        e_bw = QLineEdit()
        e_bw.setFixedWidth(50)
        self.app.var_beamwidth_deg.value_changed.connect(e_bw.setText)
        e_bw.textChanged.connect(self.app.var_beamwidth_deg.set)
        e_bw.setText(self.app.var_beamwidth_deg.get())

        f_bw.addWidget(cb_auto_bw)
        f_bw.addWidget(QLabel(" / "))
        f_bw.addWidget(e_bw)
        f_bw.addWidget(QLabel("°"))
        f_bw.addStretch()
        l_vis.addLayout(f_bw)

        # Gain Map
        cb_gainmap = QCheckBox("Show gain map")
        self.app.var_show_gainmap.value_changed.connect(cb_gainmap.setChecked)
        cb_gainmap.toggled.connect(lambda v: (self.app.var_show_gainmap.set(v), self._draw_preview()))
        cb_gainmap.setChecked(self.app.var_show_gainmap.get())
        l_vis.addWidget(cb_gainmap)

        f_clim = QHBoxLayout()
        e_vmin = QLineEdit()
        e_vmax = QLineEdit()
        e_vmin.setFixedWidth(40)
        e_vmax.setFixedWidth(40)

        self.app.var_gain_vmin.value_changed.connect(e_vmin.setText)
        e_vmin.textChanged.connect(self.app.var_gain_vmin.set)
        e_vmin.setText(self.app.var_gain_vmin.get())

        self.app.var_gain_vmax.value_changed.connect(e_vmax.setText)
        e_vmax.textChanged.connect(self.app.var_gain_vmax.set)
        e_vmax.setText(self.app.var_gain_vmax.get())

        f_clim.addWidget(QLabel("vMin:"))
        f_clim.addWidget(e_vmin)
        f_clim.addWidget(QLabel("vMax:"))
        f_clim.addWidget(e_vmax)
        f_clim.addStretch()
        l_vis.addLayout(f_clim)

        right_layout.addWidget(frm_vis)


        # --- 3. Supported Types ---
        frm_catalog = QGroupBox("Visible Before Run")
        l_cat = QVBoxLayout(frm_catalog)
        self.txt_catalog = QTextEdit()
        self.txt_catalog.setObjectName("ConsoleLog")
        self.txt_catalog.setReadOnly(True)
        self.txt_catalog.setFixedHeight(120)
        l_cat.addWidget(self.txt_catalog)
        right_layout.addWidget(frm_catalog)

        # --- 6. Simulation Summary ---
        frm_summary = QGroupBox("Simulation Summary")
        l_sum = QVBoxLayout(frm_summary)
        self.txt_summary = QTextEdit()
        self.txt_summary.setObjectName("ConsoleLog")
        self.txt_summary.setReadOnly(True)
        self.txt_summary.setFixedHeight(150)
        l_sum.addWidget(self.txt_summary)

        f_sum_btns = QHBoxLayout()
        btn_ref_sum = QPushButton("Refresh")
        btn_pop_sum = QPushButton("Pop Out")
        btn_ref_sum.clicked.connect(self._update_sim_summary)
        btn_pop_sum.clicked.connect(self._pop_out_summary)
        f_sum_btns.addWidget(btn_ref_sum)
        f_sum_btns.addWidget(btn_pop_sum)
        l_sum.addLayout(f_sum_btns)
        right_layout.addWidget(frm_summary)

        # --- 7. YAML Preview ---
        frm_yaml = QGroupBox("YAML Preview")
        l_yaml = QVBoxLayout(frm_yaml)
        self.txt_yaml = QTextEdit()
        self.txt_yaml.setObjectName("ConsoleLog")
        self.txt_yaml.setReadOnly(True)
        self.txt_yaml.setFixedHeight(150)
        l_yaml.addWidget(self.txt_yaml)

        f_yml_btns = QHBoxLayout()
        btn_ref_yaml = QPushButton("Update YAML")
        btn_pop_yaml = QPushButton("Pop Out")
        btn_ref_yaml.clicked.connect(self._update_yaml_preview)
        btn_pop_yaml.clicked.connect(self._pop_out_yaml)
        f_yml_btns.addWidget(btn_ref_yaml)
        f_yml_btns.addWidget(btn_pop_yaml)
        l_yaml.addLayout(f_yml_btns)
        # O YAML é detalhe interno (gerado em segundo plano ao rodar): sem painel aqui.
        frm_yaml.hide()

        right_layout.addStretch()
        self.right_scroll.setWidget(right_panel)
        # The old control column above keeps the YAML / summary / catalogue texts other code reads; the dock shows
        # the Scene panel (only what the current scene offers) instead.
        from ui.preview.engine_map_runner import EngineMapRunner
        from ui.preview.scene_panel import ScenePanel
        self.scene_panel = ScenePanel(self)
        self.controls_panel = self.scene_panel
        self.engine_maps = EngineMapRunner(self._run_js, self)
        self.engine_maps.state_changed.connect(self.scene_panel.set_engine_state)
        self.engine_maps.result_ready.connect(self._on_engine_map_ready)
        if self._cesium_embed is not None:
            self._cesium_embed.bridge.caps_changed.connect(self.scene_panel.set_caps)

        self._update_supported_catalog("", "")
        self.refresh()

    # =========================================================================
    # Helpers & Callbacks
    # =========================================================================

    def _pop_out_summary(self):
        self.pop_sum = QDialog(self)
        self.pop_sum.setWindowTitle("Simulation Summary")
        self.pop_sum.resize(400, 500)
        l = QVBoxLayout(self.pop_sum)
        txt = QTextEdit()
        txt.setObjectName("ConsoleLog")
        txt.setPlainText(self.txt_summary.toPlainText())
        txt.setReadOnly(True)
        l.addWidget(txt)
        btn = QPushButton("Close")
        btn.clicked.connect(self.pop_sum.accept)
        l.addWidget(btn)
        self.pop_sum.show()

    def _update_yaml_preview(self):
        data = self._current_yaml()
        text = build_yaml_text(data) if data else "No configuration generated."
        if hasattr(self, "txt_yaml"):
            self.txt_yaml.setPlainText(text)

    def refresh(self):
        self._update_yaml_preview()
        self._update_sim_summary()
        self._draw_preview()
        if hasattr(self, "_spectrum_widget"):
            self._spectrum_widget.schedule_render()

    def _pop_out_yaml(self):
        self._update_yaml_preview()
        self.pop_yaml = QDialog(self)
        self.pop_yaml.setWindowTitle("YAML Configuration")
        self.pop_yaml.resize(600, 600)
        l = QVBoxLayout(self.pop_yaml)
        txt = QTextEdit()
        txt.setObjectName("ConsoleLog")
        txt.setPlainText(self.txt_yaml.toPlainText())
        txt.setReadOnly(True)
        l.addWidget(txt)
        btn = QPushButton("Close")
        btn.clicked.connect(self.pop_yaml.accept)
        l.addWidget(btn)
        self.pop_yaml.show()

    def _update_sim_summary(self):
        _update_sim_summary_fn(self, self._current_yaml())

    def _current_yaml(self) -> Dict[str, Any]:
        return _get_current_yaml(self.app)

    def _detect_system_type(self, data: Dict[str, Any]) -> str:
        return _detect_system_type_fn(data, self.app)

    def _update_supported_catalog(self, topo_type: str, sys_type: str):
        _update_supported_catalog_fn(self, topo_type, sys_type)

    def _detect_topology_type(self, data: Dict[str, Any]) -> str:
        return _detect_topology_type_fn(data, self.app)

    def _resolve_preview_type(self, topo_type: str, sys_type: str) -> str:
        """Pick the scene type to render.

        System types that correspond to a dedicated global renderer
        (satellite/earth-station/HAPS) take priority over the IMT
        topology whenever they differ — otherwise a user who switches
        ``general.system`` to SINGLE_SPACE_STATION still sees MACROCELL.
        """
        SYSTEM_OVERRIDES = {
            "SINGLE_SPACE_STATION", "SINGLE_EARTH_STATION",
            "HAPS", "MSS_SS", "MSS_D2D", "MSS_DC",
            "EESS_SS", "METSAT_SS", "FSS_SS",
        }
        if sys_type in SYSTEM_OVERRIDES and topo_type not in (
            "Macro_countries", "NTN", "INDOOR",
            sys_type,
        ):
            return sys_type
        return topo_type

    def _on_center_picked(self, lat: float, lon: float) -> None:
        """The scenario centre was placed on the map: update the IMT reference and redraw."""
        tab_db = getattr(self.app, "tab_database", None)
        if tab_db is not None:
            from core.yaml_builder import _as_bool
            if _as_bool(tab_db.state.get("db_enabled").get()) and _as_bool(tab_db.state.get("db_from_sites").get()):
                self.app._safe_log("[SCENARIO] The base-station positions come from the database, so the "
                                   "scenario cannot be moved. Turn off 'Take sites from database' to place it freely.")
                self._draw_preview()               # puts the marker back
                return
        st = self.app.tab_imt.state
        st.get("topo_c_lat").set(round(float(lat), 5))
        st.get("topo_c_lon").set(round(float(lon), 5))
        self.app._safe_log(f"[SCENARIO] Scenario centre set to {lat:.5f}, {lon:.5f}")
        self._draw_preview()

    def _schedule_site_check(self):
        """Warn (in the 3D view and in Messages) when a base station falls on water."""
        tab = getattr(self.app, "tab_terrain", None)
        if tab is None:
            return
        try:
            enabled = tab.state.get("terr_check_water").get()
            enabled = enabled if isinstance(enabled, bool) else str(enabled).lower() in ("true", "1")
            if not enabled:
                self._apply_site_warning(None)
                return
            from core.engine_scene import build_engine_scene, station_lat_lon, EngineSceneError
            from core.site_checks import SiteCheckJob
            engine = build_engine_scene(self._current_yaml())
            if str(engine.params.imt.topology.type).upper() in ("NTN", "MSS_DC"):
                return                                    # stations are not on the ground
            lat, lon = station_lat_lon(engine)
            key = (len(lat), round(float(lat.sum()), 5), round(float(lon.sum()), 5))
            if key == getattr(self, "_site_key", None):
                return                                    # same positions: keep the last verdict
            self._site_key = key
            job = getattr(self, "_site_job", None)
            if job is not None and job.isRunning():
                return
            self._site_job = SiteCheckJob(lat, lon, self)
            self._site_job.done.connect(self._on_site_check)
            self._site_job.start()
        except Exception:  # noqa: BLE001 - never disturb the preview for a convenience check
            return

    def _on_site_check(self, wet, lat, lon):
        if not len(wet):
            self._apply_site_warning(None)
            return
        sites = [{"lat": float(lat[i]), "lon": float(lon[i]), "index": int(i)} for i in wet]
        msg = f"{len(wet)} of {len(lat)} base stations are on open water (ESA WorldCover)"
        self.app._safe_log(f"[WARNING] {msg}. Check their coordinates.")
        self._apply_site_warning({"message": msg, "sites": sites[:200]})

    def _resample_sites(self) -> None:
        """Next seed, then redraw: the sites (and the water check) are drawn again."""
        import random
        try:
            seed = int(self.app.var_seed.get()) + 1
        except (TypeError, ValueError):                   # "RANDOM" or blank
            seed = random.randint(1, 999999)
        self.app.var_seed.set(seed)
        self._site_key = None
        self.app._safe_log(f"[SCENARIO] Sites resampled with seed {seed}")
        self._draw_preview()

    def _apply_site_warning(self, payload):
        import json
        self._last_site_warning = payload
        if self._cesium_embed is not None and not self.godot_active():
            self._cesium_embed.view.page().runJavaScript(f"setSiteWarning({json.dumps(payload)});")
        if self.godot_active():
            self._godot_view.update_site_warning(payload)

    def set_contour(self, data: Optional[Dict[str, Any]], fly: bool = True) -> bool:
        """Draw a protection contour on whichever 3D engine is active (and remember it across switches)."""
        import json
        self._last_contour = data
        ok = False
        if self._cesium_embed is not None and not self.godot_active():
            self._cesium_embed.view.page().runJavaScript(
                f"setContour({json.dumps(data)}, {'true' if fly else 'false'});" if data else "clearContour();"
            )
            ok = True
        if self.godot_active():
            self._godot_view.update_contour(data, fly=fly)
            ok = True
        return ok

    def clear_contour(self) -> None:
        self.set_contour(None, fly=False)

    # ------------------------------------------------------------ heat-map style
    def _build_heat_style_group(self) -> QGroupBox:
        """Palette, range, opacity, iso-lines, bands and the I/N protection contour of the ground heat maps.

        The style is saved in QSettings, sent to the 3D view (`setHeatStyle`) and used by File > Export Publication
        Figures, so the screen and the figure look the same."""
        from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSlider, QSpinBox
        from core.heat_style import MAX_BANDS, PALETTE_LABELS, HeatStyle, load_style, save_style

        style = load_style()
        box = QGroupBox("Heat map")
        lay = QVBoxLayout(box)
        w = self.heat_widgets = {}

        w["palette"] = QComboBox()
        for key, label in PALETTE_LABELS.items():
            w["palette"].addItem(label, key)
        w["palette"].setCurrentIndex(max(0, w["palette"].findData(style.palette)))
        w["reverse"] = QCheckBox("Reverse colours")
        w["reverse"].setChecked(style.reverse)
        row = QHBoxLayout()
        row.addWidget(QLabel("Scale:"))
        row.addWidget(w["palette"], 1)
        lay.addLayout(row)
        lay.addWidget(w["reverse"])

        w["fixed"] = QCheckBox("Fixed range")
        w["fixed"].setToolTip("Use the same minimum and maximum on every map (default: each map's own range).")
        w["fixed"].setChecked(not style.auto_range)
        w["vmin"], w["vmax"] = QDoubleSpinBox(), QDoubleSpinBox()
        for sp, v in ((w["vmin"], style.vmin), (w["vmax"], style.vmax)):
            sp.setRange(-400.0, 400.0)
            sp.setDecimals(1)
            sp.setSingleStep(5.0)
            sp.setValue(v)
        row = QHBoxLayout()
        row.addWidget(w["fixed"])
        row.addWidget(w["vmin"])
        row.addWidget(QLabel("to"))
        row.addWidget(w["vmax"])
        lay.addLayout(row)

        w["opacity"] = QSlider(Qt.Horizontal)
        w["opacity"].setRange(20, 100)
        w["opacity"].setValue(int(round(style.opacity * 100)))
        row = QHBoxLayout()
        row.addWidget(QLabel("Opacity:"))
        row.addWidget(w["opacity"], 1)
        lay.addLayout(row)

        w["isolines"] = QCheckBox("Iso-lines")
        w["isolines"].setChecked(style.isolines)
        w["bands"] = QSpinBox()
        w["bands"].setRange(0, MAX_BANDS)
        w["bands"].setSpecialValueText("Smooth")
        w["bands"].setToolTip("0 = smooth colour scale; 2 or more = that many discrete colour bands.")
        w["bands"].setValue(style.bands)
        row = QHBoxLayout()
        row.addWidget(w["isolines"])
        row.addStretch()
        row.addWidget(QLabel("Bands:"))
        row.addWidget(w["bands"])
        lay.addLayout(row)

        w["thr_on"] = QCheckBox("Protection contour, I/N =")
        w["thr_on"].setChecked(style.threshold_on)
        w["thr"] = QDoubleSpinBox()
        w["thr"].setRange(-100.0, 100.0)
        w["thr"].setDecimals(1)
        w["thr"].setSuffix(" dB")
        w["thr"].setValue(style.threshold_db)
        row = QHBoxLayout()
        row.addWidget(w["thr_on"])
        row.addWidget(w["thr"])
        lay.addLayout(row)

        btn_reset = w["reset"] = QPushButton("Reset heat-map style")
        lay.addWidget(btn_reset)

        def read() -> HeatStyle:
            return HeatStyle(
                palette=w["palette"].currentData(), reverse=w["reverse"].isChecked(),
                auto_range=not w["fixed"].isChecked(), vmin=w["vmin"].value(), vmax=w["vmax"].value(),
                opacity=w["opacity"].value() / 100.0, isolines=w["isolines"].isChecked(), bands=w["bands"].value(),
                threshold_on=w["thr_on"].isChecked(), threshold_db=w["thr"].value()).sanitized()

        def changed(*_):
            for key in ("vmin", "vmax"):
                w[key].setEnabled(w["fixed"].isChecked())
            w["thr"].setEnabled(w["thr_on"].isChecked())
            self.heat_style = read()
            save_style(self.heat_style)
            self._push_heat_style()

        def reset():
            d = HeatStyle()
            w["palette"].setCurrentIndex(w["palette"].findData(d.palette))
            w["reverse"].setChecked(d.reverse)
            w["fixed"].setChecked(not d.auto_range)
            w["vmin"].setValue(d.vmin)
            w["vmax"].setValue(d.vmax)
            w["opacity"].setValue(int(round(d.opacity * 100)))
            w["isolines"].setChecked(d.isolines)
            w["bands"].setValue(d.bands)
            w["thr_on"].setChecked(d.threshold_on)
            w["thr"].setValue(d.threshold_db)

        for key in ("palette",):
            w[key].currentIndexChanged.connect(changed)
        for key in ("reverse", "fixed", "isolines", "thr_on"):
            w[key].toggled.connect(changed)
        for key in ("vmin", "vmax", "thr"):
            w[key].valueChanged.connect(changed)
        w["opacity"].valueChanged.connect(changed)
        w["bands"].valueChanged.connect(changed)
        btn_reset.clicked.connect(reset)

        self.heat_style = read()
        for key in ("vmin", "vmax"):
            w[key].setEnabled(w["fixed"].isChecked())
        w["thr"].setEnabled(w["thr_on"].isChecked())
        if self._cesium_embed is not None:
            self._cesium_embed.ready.connect(self._push_heat_style)     # the page restarts with the default style
        return box

    def _build_footprint_group(self) -> QGroupBox:
        """Grid resolution and minimum elevation of the satellite footprint maps (`core/sat_footprint.py`).

        Saved in QSettings; a change recomputes the maps and redraws the scene."""
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QDoubleSpinBox, QSpinBox
        from core import sat_footprint

        st = QSettings("SHARC", "GUI")
        box = QGroupBox("Satellite footprint")
        lay = QVBoxLayout(box)
        grid = self.footprint_grid = QSpinBox()
        grid.setRange(*sat_footprint.GRID_RANGE)
        grid.setSingleStep(20)
        grid.setSuffix(" cells")
        grid.setToolTip("Cells per side of the footprint grid (default 161). More cells give a finer map and "
                        "contours, but take longer to compute.")
        grid.setValue(int(st.value("footprint/grid", sat_footprint.GRID_N)))
        elev = self.footprint_min_elev = QDoubleSpinBox()
        elev.setRange(0.0, 60.0)
        elev.setDecimals(1)
        elev.setSingleStep(5.0)
        elev.setSuffix(" deg")
        elev.setToolTip("Ground cells that see the satellite under this elevation are not drawn. 0 draws the whole "
                        "beam pattern.")
        elev.setValue(float(st.value("footprint/min_elev_deg", 0.0)))
        for label, widget in (("Grid:", grid), ("Min. elevation:", elev)):
            row = QHBoxLayout()
            row.addWidget(QLabel(label))
            row.addWidget(widget, 1)
            lay.addLayout(row)
            widget.setKeyboardTracking(False)               # recompute on Enter / focus out, not on every digit

        def apply(*_):
            st.setValue("footprint/grid", grid.value())
            st.setValue("footprint/min_elev_deg", elev.value())
            if sat_footprint.set_options(grid.value(), elev.value()):
                self._draw_preview()

        sat_footprint.set_options(grid.value(), elev.value())
        grid.valueChanged.connect(apply)
        elev.valueChanged.connect(apply)
        return box

    # -- Godot mode (core/godot_view.py): the stack shows the Godot view instead of CesiumJS
    def godot_active(self) -> bool:
        return getattr(self, "_godot_view", None) is not None

    def set_godot_mode(self, on: bool, quiet: bool = False) -> str:
        """Show the scene with Godot (on) or CesiumJS (off); return an error message, "" when fine."""
        if self._cesium_embed is None:
            return "CesiumJS is not available."
        btn = getattr(self, "btn_godot", None)
        if btn is not None and btn.isChecked() != bool(on):
            btn.blockSignals(True)
            btn.setChecked(bool(on))
            btn.blockSignals(False)
        self._stop_godot()
        if not on:
            return ""
        problem = self._start_godot()
        if problem:
            if not quiet:
                QMessageBox.information(self, "Cinematic 3D (Godot)", problem)
            if btn is not None:
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
        return problem

    def _augment_godot_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        style = getattr(self, "heat_style", None)
        out = dict(payload)
        out["engine_result"] = getattr(getattr(self, "engine_maps", None), "result", None)
        out["threshold_db"] = (
            style.threshold_db if style is not None and getattr(style, "threshold_on", False) else None
        )
        out["site_warning"] = getattr(self, "_last_site_warning", None)
        out["contour"] = getattr(self, "_last_contour", None)
        if self.app.show_borders.get() and not out.get("borders"):
            try:
                out["borders"] = self._borders_dict()
            except Exception:  # noqa: BLE001
                pass
        return out

    def _on_godot_event(self, msg: Dict[str, Any]) -> None:
        if msg.get("type") == "tool_state":
            panel = getattr(self, "scene_panel", None)
            if panel is not None:
                panel.sync_godot_tool_state(str(msg.get("key", "")), bool(msg.get("on", False)))

    def _on_engine_map_ready(self, _result: Dict[str, Any]) -> None:
        if self.godot_active():
            self._push_godot_maps()

    def _push_godot_maps(self) -> None:
        view = getattr(self, "_godot_view", None)
        if view is None:
            return
        style = getattr(self, "heat_style", None)
        thr = style.threshold_db if style is not None and getattr(style, "threshold_on", False) else None
        res = getattr(getattr(self, "engine_maps", None), "result", None)
        updated = view.update_maps(res, style=style, threshold_db=thr)
        panel = getattr(self, "scene_panel", None)
        if panel is not None and updated is not None:
            panel.update_godot_maps(updated)

    def _start_godot(self) -> str:
        import json
        from core import godot_view
        bridge = self._cesium_embed.bridge
        raw = bridge.last_scene
        if not raw:
            raw = self._cesium_scene_provider("SCENARIO")
            bridge.last_scene = raw
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = None
        if not payload:
            return "Press Refresh Preview first: the Godot view draws the scene the preview built."
        style = getattr(self, "heat_style", None)
        payload = self._augment_godot_payload(payload)
        view = godot_view.make_view(
            bridge=bridge, run_js=self._run_js, parent=self, embedded=True,
            on_center_picked=self._on_center_picked, on_event=self._on_godot_event,
        )
        problem = view.start(payload, style=style)
        if problem:
            view.shutdown()
            view.deleteLater()
            return problem
        self._godot_view = view
        self._view_stack.addWidget(view)
        self._view_stack.setCurrentWidget(view)
        QTimer.singleShot(1200, lambda: self._freeze_cesium(True))     # one engine at a time
        panel = getattr(self, "scene_panel", None)
        if panel is not None:
            panel.set_godot(view, getattr(view, "_payload", None))
        self._hold_cesium_legend(True)
        return ""

    def _dock_plots_visible(self, visible: bool) -> None:
        dock = getattr(self.window(), "dock_plots", None)
        if dock is None:
            return
        if not visible:
            self._plots_dock_was_open = dock.isVisible()
            dock.hide()
        elif getattr(self, "_plots_dock_was_open", True):
            dock.show()

    def _hold_cesium_legend(self, hold: bool) -> None:
        """The floating Legend of the CesiumJS page stays closed while Godot draws."""
        win = self.window()
        dock = getattr(win, "dock_legend", None)
        if dock is None:
            return
        if hold:
            win._legends_hidden = True
            dock.hide()
        else:
            win._legends_hidden = False

    def _freeze_cesium(self, frozen: bool) -> None:
        """Stop (or resume) the CesiumJS page: while Godot draws, the page keeps only the last scene it built."""
        if frozen and not self.godot_active():
            return
        embed = self._cesium_embed
        view = getattr(embed, "view", None) if embed is not None else None
        if view is None:
            return
        try:
            from PySide6.QtWebEngineCore import QWebEnginePage
            state = QWebEnginePage.LifecycleState
            view.page().setLifecycleState(state.Frozen if frozen else state.Active)
        except Exception:  # noqa: BLE001 - an older Qt without lifecycle states keeps the page running
            pass

    def _stop_godot(self) -> None:
        view = getattr(self, "_godot_view", None)
        if view is None:
            return
        self._godot_view = None
        self._freeze_cesium(False)
        panel = getattr(self, "scene_panel", None)
        if panel is not None:
            panel.clear_godot()
        self._hold_cesium_legend(False)
        view.shutdown()
        self._view_stack.removeWidget(view)
        view.deleteLater()
        self._view_stack.setCurrentWidget(self._cesium_embed)
        if self._cesium_embed is not None:
            self._cesium_embed.request_scene("SCENARIO")

    def _reload_godot_live(self) -> None:
        """Rebuild the scene directly in Python and hot-reload Godot over TCP without restarting the process."""
        import json
        view = getattr(self, "_godot_view", None)
        if view is None or self._cesium_embed is None:
            return
        raw = self._cesium_scene_provider("SCENARIO")
        self._cesium_embed.bridge.last_scene = raw
        try:
            payload = json.loads(raw)
        except ValueError:
            return
        if isinstance(payload, dict) and payload.get("error"):
            return
        style = getattr(self, "heat_style", None)
        err = view.reload_scene(self._augment_godot_payload(payload), style=style, keep_camera=True)
        if err == "not_running":
            self.set_godot_mode(True, quiet=True)
            return
        if not err:
            panel = getattr(self, "scene_panel", None)
            if panel is not None:
                panel.set_godot(view, getattr(view, "_payload", None))

    def _run_js(self, code: str) -> None:
        view = getattr(self._cesium_embed, "view", None)
        if view is not None and not self.godot_active():
            view.page().runJavaScript(code)

    def _push_heat_style(self, *_):
        """Send the chosen heat-map style to the active 3D view (it redraws the visible map)."""
        embed = self._cesium_embed
        style = getattr(self, "heat_style", None)
        if embed is not None and style is not None and not self.godot_active():
            embed.view.page().runJavaScript(f"setHeatStyle({style.to_js()});")
        if self.godot_active():
            self._push_godot_maps()
        panel = getattr(self.window(), "plots_panel", None)
        if panel is not None and style is not None:          # the I/N protection level is shared with the plots
            panel.set_threshold(style.threshold_on, style.threshold_db)

    def _draw_preview(self):
        data = self._current_yaml()
        topo_type = self._detect_topology_type(data)
        sys_type = self._detect_system_type(data)

        self._update_sim_summary()
        self._update_supported_catalog(topo_type, sys_type)

        if self._cesium_embed is not None:
            self._cesium_embed.show()
            try:
                if self.godot_active():
                    self._reload_godot_live()                # hot-reload Godot directly; CesiumJS stays frozen
                else:
                    self._cesium_embed.request_scene("SCENARIO")
                if getattr(self, "engine_maps", None) is not None:
                    self.engine_maps.request(data)
                self._schedule_site_check()
            except Exception as e:
                print(f"[PreviewTab] 3D preview render failed: {e}")