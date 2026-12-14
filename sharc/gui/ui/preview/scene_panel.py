"""Scene panel: what the 3D view shows, for the current scenario only.

Works identically for both 3D engines (one engine runs at a time):
- CesiumJS (`publishCaps` in app.js -> `sharcMap`, `sharcLayer`, `sharcPress`);
- Hybrid Godot 4 (`core/godot_view.py` -> TCP UI commands and live styled map/scene updates).

Only controls that apply to the active scenario appear, and all controls live here in the View dock rather than as
cards covering the 3D viewport.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from ui.components.properties import SectionBody

OVERLAYS = (
    ("interf", "btnInterf", "Interference paths to the victim",
     "Base stations coloured by their contribution to the interference at the victim, with their paths to it"),
    ("links", "btnLinks", "Serving links (SNR)", "UE to base-station links coloured by SNR; click one for its link budget"),
    ("lobes", "btnLobes", "Antenna gain lobes (3D)", "3D pattern of the base-station antenna, from the engine antenna model"),
)
VIEW_TOGGLES = (
    ("grid", "btnGrid", "Graticule and place names", ""),
    ("light", "btnLight", "Sun lighting", ""),
    ("legend", "btnLegend", "Legend in the view", "Layer list and colour scales drawn in the 3D view (K)"),
)
TOOLS = (
    ("place", "btnPlace", "Place scenario", "Click the map to move the scenario centre"),
    ("street", "btnStreet", "Street view", "Walk through the scene at eye level (W A S D, drag to look, Esc to leave)"),
    ("play", "btnPlay", "Play snapshots", "Redraw the UEs snapshot by snapshot, as the simulation draws them"),
)


def _section(parent_lay: QVBoxLayout, title: str, before_stretch: bool = False) -> SectionBody:
    box = QGroupBox()
    box.setFlat(True)
    box.setObjectName("Section")
    box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    sec = SectionBody(box, title)
    box.setLayout(sec.outer)
    if before_stretch and parent_lay.count() > 0:
        parent_lay.insertWidget(parent_lay.count() - 1, box)
    else:
        parent_lay.addWidget(box)
    sec.box = box
    return sec


def _godot_available_layers(scene: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Return `(group_key, label)` for layers present in `scene`."""
    models = scene.get("models") or []
    systems = scene.get("systems") or []
    constellations = scene.get("constellations") or []
    country = scene.get("country") or {}
    ntn = scene.get("ntn") or {}
    ground = scene.get("ground") or {}
    osm = scene.get("osm") or {}

    has_bs = (any(m.get("group", "lyr_bs") == "lyr_bs" and "lobe" not in str(m.get("name", "")).lower() for m in models)
              or bool(scene.get("indoor_bs")) or bool(country.get("sites")) or bool(ntn.get("anchors")))
    has_topo = bool(ground.get("hex") or ground.get("wedges") or ground.get("rings") or country.get("cells"))
    has_cones = bool(scene.get("cones"))
    has_blds = bool(scene.get("buildings"))
    has_ues = (any(not str(p.get("name", "")).startswith("Scheduled UE") for p in (scene.get("points") or []))
               or bool(country.get("ues")) or any(bool(c.get("ues")) for c in constellations))
    has_beams = bool(scene.get("segments"))
    has_victim = any(s.get("kind") == "earth_station" for s in systems) or bool(scene.get("d2d"))
    has_sat = (any(s.get("kind") == "space_station" for s in systems)
               or bool(ntn.get("sat_enu")) or bool(constellations))
    has_fp = (any(bool(s.get("shells")) for s in systems)
              or any(bool(c.get("beams")) for c in constellations))
    has_borders = bool(scene.get("borders"))
    has_env = bool(osm.get("buildings") or osm.get("trees") or osm.get("roads"))
    has_hydro = bool(osm.get("rivers") or osm.get("lakes"))
    has_water = bool(scene.get("water"))
    has_contour = bool(scene.get("contour"))

    candidates = (
        ("lyr_bs", "Base stations", has_bs),
        ("lyr_topology", "Cells and sector wedges", has_topo),
        ("lyr_boresight", "Beam cones and boresight", has_cones),
        ("lyr_buildings", "Indoor buildings", has_blds),
        ("lyr_ues", "User equipment", has_ues),
        ("lyr_beams", "Snapshot beams", has_beams),
        ("lyr_victim", "Victim / earth station", has_victim),
        ("lyr_sat", "Space station / constellation", has_sat),
        ("lyr_footprint", "Satellite footprint", has_fp),
        ("lyr_borders", "Country borders", has_borders),
        ("lyr_env", "Map buildings, trees and roads", has_env),
        ("lyr_hydro", "Rivers and lakes", has_hydro),
        ("lyr_water", "Sites on water", has_water),
        ("lyr_contour", "Protection contour", has_contour),
    )
    return [(k, label) for k, label, present in candidates if present]


class ScenePanel(QScrollArea):
    CESIUM_SECTIONS = ("sec_map", "sec_style", "sec_layers", "sec_overlays", "sec_view", "sec_tools", "sec_foot")
    FRESNEL_SCALES = (("True scale (x1)", 1.0), ("x4", 4.0), ("x25", 25.0))
    BASEMAPS = (
        ("Photorealistic 3D (Google)", "photo"),
        ("World terrain + OSM buildings", "osm"),
        ("World terrain (Cesium)", "terrain"),
    )
    PANELS = (
        ("specs", "Simulation numbers on 3D view"),
        ("contrib", "Interference bars on 3D view"),
        ("plots", "Engine plots on 3D view"),
    )

    def __init__(self, preview_tab, parent=None):
        super().__init__(parent)
        self.preview = preview_tab
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setMinimumWidth(280)
        self.caps: Dict[str, Any] = {}
        self._updating = False
        self._engine_state = ""

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._lay = lay
        self._godot_secs: list = []
        self._godot_view = None
        self._godot_scene: Dict[str, Any] = {}
        self._godot_state: Dict[str, Any] = {
            "layers": {},
            "heat_key": None,
            "heat_touched": False,
            "basemap": "photo",
            "fresnel_k": 1.0,
            "sun": True,
            "legend": True,
            "cine": False,
            "panels": {"specs": False, "contrib": False, "plots": False},
        }
        self._godot_heat_combo: Optional[QComboBox] = None
        self._godot_map_info: Optional[QLabel] = None
        self._godot_tool_checks: Dict[str, QCheckBox] = {}

        # 3D Renderer selector (always visible at top: one engine runs at a time)
        self.sec_engine = _section(lay, "3D renderer")
        self.engine_combo = QComboBox()
        self.engine_combo.addItem("Hybrid (Godot 4 + Cesium tiles)", "godot")
        self.engine_combo.addItem("CesiumJS", "cesium")
        self.engine_combo.setCurrentIndex(1)
        self.engine_combo.currentIndexChanged.connect(self._on_engine_chosen)
        self.sec_engine.add_row("Engine", self.engine_combo)

        # Analysis map (CesiumJS)
        self.sec_map = _section(lay, "Analysis map")
        self.map_combo = QComboBox()
        self.map_combo.currentIndexChanged.connect(self._on_map_chosen)
        self.sec_map.add_row("Map", self.map_combo)
        self.map_info = QLabel()
        self.map_info.setWordWrap(True)
        self.map_info.setObjectName("HintLabel")
        self.map_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sec_map.add_span(self.map_info)

        # Shared Map style (used by both CesiumJS and Hybrid Godot!)
        self.sec_style = _section(lay, "Map style")
        style_box = preview_tab._build_heat_style_group()
        style_box.setTitle("")
        style_box.setFlat(True)
        self.sec_style.add_span(style_box)
        self.sec_style.toggle()                              # collapsed until needed

        # Layers and overlays (CesiumJS)
        self.sec_layers = _section(lay, "Layers")
        self._layer_host = QWidget()
        self._layer_lay = QVBoxLayout(self._layer_host)
        self._layer_lay.setContentsMargins(8, 4, 8, 4)
        self._layer_lay.setSpacing(2)
        self.sec_layers.add_span(self._layer_host)
        self._layer_boxes: Dict[str, QCheckBox] = {}

        self.sec_overlays = _section(lay, "Overlays")
        self._tool_boxes: Dict[str, QCheckBox] = {}
        for key, elem, label, tip in OVERLAYS:
            cb = self._tool_box(key, elem, label, tip)
            self.sec_overlays.add_row("", cb)

        # View (CesiumJS)
        self.sec_view = _section(lay, "View")
        for key, elem, label, tip in VIEW_TOGGLES:
            self.sec_view.add_row("", self._tool_box(key, elem, label, tip))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(8, 4, 8, 4)
        for text, elem, tip in (("Frame scene", "btnHome", "Zoom to the whole scene (H)"),
                                ("2D / 3D", "btnMode", "Switch between the 3D globe and the 2D map"),
                                ("Base map", "btnBase", "Next base map")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, e=elem: self._press(e))
            h.addWidget(b)
        self.sec_view.add_span(row)

        # Tools (CesiumJS)
        self.sec_tools = _section(lay, "Tools")
        for key, elem, label, tip in TOOLS:
            self.sec_tools.add_row("", self._tool_box(key, elem, label, tip))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(8, 4, 8, 4)
        for text, slot, tip in (("Screenshot", lambda: self._press("btnShot"), "Save a picture of the 3D view"),
                                ("Redraw", preview_tab._draw_preview, "Rebuild the scene from the current parameters"),
                                ("YAML…", preview_tab._pop_out_yaml, "The YAML the run will use"),
                                ("Summary…", preview_tab._pop_out_summary, "Scenario summary")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=slot: f())
            h.addWidget(b)
        self.sec_tools.add_span(row)

        # Shared Satellite footprint settings: shown whenever a satellite is in the scene
        self.sec_foot = _section(lay, "Satellite footprint")
        foot_box = preview_tab._build_footprint_group()
        foot_box.setTitle("")
        foot_box.setFlat(True)
        self.sec_foot.add_span(foot_box)

        lay.addStretch(1)
        self.setWidget(body)
        self._apply_caps()

    # ---------------------------------------------------------------- renderer switcher
    def _on_engine_chosen(self, _index: int) -> None:
        if self._updating:
            return
        want_godot = self.engine_combo.currentData() == "godot"
        QSettings("SHARC", "GUI").setValue("preview/engine", "godot" if want_godot else "cesium")
        problem = self.preview.set_godot_mode(want_godot)
        if problem and want_godot:
            self._sync_engine_combo(False)

    def _sync_engine_combo(self, godot_on: bool) -> None:
        idx = 0 if godot_on else 1
        if self.engine_combo.currentIndex() != idx:
            self.engine_combo.blockSignals(True)
            self.engine_combo.setCurrentIndex(idx)
            self.engine_combo.blockSignals(False)

    # ---------------------------------------------------------------- CesiumJS page I/O
    def _js(self, code: str) -> None:
        embed = getattr(self.preview, "_cesium_embed", None)
        if embed is not None:
            embed.view.page().runJavaScript(code)

    def _press(self, elem: str) -> None:
        self._js(f"window.sharcPress && sharcPress({json.dumps(elem)});")

    def _tool_box(self, key: str, elem: str, label: str, tip: str) -> QCheckBox:
        cb = QCheckBox(label)
        if tip:
            cb.setToolTip(tip)
        cb.toggled.connect(lambda on, e=elem, k=key: self._on_tool_toggled(k, e, on))
        self._tool_boxes[key] = cb
        return cb

    def _on_tool_toggled(self, key: str, elem: str, on: bool) -> None:
        if self._updating:
            return
        state = (self.caps.get("tools") or {}).get(key) or {}
        if bool(state.get("on")) != bool(on):
            self._press(elem)

    def _on_map_chosen(self, _index: int) -> None:
        if self._updating:
            return
        self._js(f"window.sharcMap && sharcMap({json.dumps(self.map_combo.currentData() or '')});")

    def _on_layer_toggled(self, layer: str, on: bool) -> None:
        if not self._updating:
            self._js(f"window.sharcLayer && sharcLayer({json.dumps(layer)}, {json.dumps(bool(on))});")

    # ---------------------------------------------------------------- updates
    def set_caps(self, payload: str) -> None:
        try:
            self.caps = json.loads(payload) or {}
        except ValueError:
            return
        self._apply_caps()

    def set_engine_state(self, state: str) -> None:
        self._engine_state = state
        self._update_map_info()
        self._update_godot_map_info()

    def _apply_caps(self) -> None:
        if self._godot_view is not None:
            for name in self.CESIUM_SECTIONS:
                if name not in ("sec_style", "sec_foot"):
                    getattr(self, name).box.setVisible(False)
            return
        caps = self.caps
        self._updating = True
        try:
            maps: List[Dict[str, Any]] = caps.get("maps") or []
            self.map_combo.clear()
            self.map_combo.addItem("None", "")
            for m in maps:
                self.map_combo.addItem(f"{m['title']} [{m['unit']}]", m["id"])
            i = self.map_combo.findData(caps.get("map") or "")
            self.map_combo.setCurrentIndex(max(i, 0))

            have = {l["id"] for l in caps.get("layers") or []}
            for lid in list(self._layer_boxes):
                if lid not in have:
                    self._layer_boxes.pop(lid).deleteLater()
            for l in caps.get("layers") or []:
                cb = self._layer_boxes.get(l["id"])
                if cb is None:
                    cb = QCheckBox(l.get("label") or l["id"])
                    cb.setStyleSheet(f"QCheckBox::indicator:checked {{ background: {l.get('color') or '#4fc3f7'}; }}")
                    cb.toggled.connect(lambda on, lid=l["id"]: self._on_layer_toggled(lid, on))
                    self._layer_lay.addWidget(cb)
                    self._layer_boxes[l["id"]] = cb
                cb.setText(l.get("label") or l["id"])
                cb.setChecked(bool(l.get("on", True)))
            self.sec_layers.box.setVisible(bool(self._layer_boxes))

            tools = caps.get("tools") or {}
            for key, cb in self._tool_boxes.items():
                st = tools.get(key) or {}
                cb.setChecked(bool(st.get("on")))
                cb.setVisible(bool(st.get("available", key in ("grid", "light", "legend", "place", "street"))))
            self.sec_overlays.box.setVisible(any(self._tool_boxes[k].isVisibleTo(self) for k, *_ in OVERLAYS))
            self.sec_foot.box.setVisible(any(str(m.get("id", "")).startswith("sat_") for m in maps))
            self.sec_style.box.setVisible(bool(maps))
        finally:
            self._updating = False
        self._update_map_info()

    def _format_engine_lines(self, eng: Optional[Dict[str, Any]], why: str, has_maps: bool) -> str:
        lines = []
        if self._engine_state == "computing":
            lines.append("Computing the victim I/N map with the engine (one snapshot)…")
        elif eng:
            m, v = eng.get("model") or {}, eng.get("victim") or {}
            lines.append(f"Victim I/N from the engine: channel {m.get('channel', '?')}, {m.get('link', '').lower()}, "
                         f"victim antenna {m.get('victim_antenna', '?')}, IMT transmit power after power control.")
            if v.get("inr_db") is not None:
                map_part = f", map {v['inr_map_db']:.1f} dB" if v.get("inr_map_db") is not None else ""
                lines.append(f"At the victim: {v['inr_db']:.1f} dB (engine snapshot){map_part}. "
                             "One snapshot: UE positions and random channel terms of that draw.")
        elif why and why != "computing":
            lines.append(f"Victim I/N map not available: {why}.")
        if not has_maps:
            lines.append("No analysis map for this scene.")
        return "\n".join(lines)

    def _update_map_info(self) -> None:
        caps = self.caps
        txt = self._format_engine_lines(caps.get("engine"), caps.get("engine_why") or "", bool(caps.get("maps")))
        self.map_info.setText(txt)
        self.map_info.setVisible(bool(txt))

    # ---------------------------------------------------------------- Hybrid Godot controls
    def set_godot(self, view, scene: Optional[Dict[str, Any]]) -> None:
        """Show capability-driven controls for the active Godot 4 scene (reusing Map style and Satellite footprint)."""
        self._clear_godot_sections()
        self._godot_view = view
        self._godot_scene = scene or {}
        self._sync_engine_combo(True)
        for name in self.CESIUM_SECTIONS:
            getattr(self, name).box.setVisible(False)

        lay = self._lay
        sc = self._godot_scene
        st = self._godot_state

        def send(cmd: str, **kw) -> None:
            v = self._godot_view
            if v is not None:
                v.send_ui(cmd, **kw)

        # 1. Analysis map + shared Map style
        sec_gmap = _section(lay, "Analysis map", before_stretch=True)
        heat_cb = QComboBox()
        self._godot_heat_combo = heat_cb
        self._populate_godot_heat_combo(sc)
        heat_cb.currentIndexChanged.connect(self._on_godot_heat_chosen)
        sec_gmap.add_row("Map", heat_cb)
        g_info = QLabel()
        g_info.setWordWrap(True)
        g_info.setObjectName("HintLabel")
        g_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        sec_gmap.add_span(g_info)
        self._godot_map_info = g_info
        self._godot_secs.append(sec_gmap)
        self._update_godot_map_info()

        # Re-insert shared Map style right beneath Analysis map
        lay.removeWidget(self.sec_style.box)
        lay.insertWidget(lay.count() - 1, self.sec_style.box)
        self.sec_style.box.setVisible(bool(sc.get("heat")))

        # 2. Layers (only those present in this scene)
        avail_layers = _godot_available_layers(sc)
        if avail_layers:
            sec_lyr = _section(lay, "Layers", before_stretch=True)
            for key, text in avail_layers:
                cb = QCheckBox(text)
                on = bool(st["layers"].get(key, True))
                cb.setChecked(on)
                if not on:
                    send("layer", key=key, on=False)
                cb.toggled.connect(lambda checked, k=key: self._on_godot_layer(k, checked))
                sec_lyr.add_row("", cb)
            self._godot_secs.append(sec_lyr)

        # 3. Overlays (only those available in this scene)
        has_interf = bool(sc.get("interf"))
        has_links = bool(sc.get("links")) or any(bool(c.get("links")) for c in (sc.get("constellations") or []))
        has_lobes = any("lobe" in str(m.get("name", "")).lower() or m.get("group") == "lyr_lobes"
                        for m in (sc.get("models") or []))
        has_fresnel = bool(sc.get("fresnel"))
        overlay_defs = (
            ("lyr_interf", "Interference paths to the victim",
             "Base stations and paths coloured by engine interference contribution at the victim", has_interf),
            ("lyr_links", "Serving links (SNR)",
             "UE to base-station links coloured by SNR; click a link for its link budget", has_links),
            ("lyr_lobes", "Antenna gain lobes (3D)",
             "3D antenna pattern lobes from the engine antenna model", has_lobes),
            ("fresnel", "First Fresnel zones",
             "True-scale prolate spheroids of the first Fresnel zone on the longest links", has_fresnel),
        )
        if any(p for *_, p in overlay_defs):
            sec_ov = _section(lay, "Overlays", before_stretch=True)
            for key, text, tip, present in overlay_defs:
                if not present:
                    continue
                cb = QCheckBox(text)
                cb.setToolTip(tip)
                on = bool(st["layers"].get(key, False))
                cb.setChecked(on)
                if on:
                    send("layer", key=key, on=True)
                cb.toggled.connect(lambda checked, k=key: self._on_godot_layer(k, checked))
                sec_ov.add_row("", cb)
            if has_fresnel:
                fres = QComboBox()
                for text, k in self.FRESNEL_SCALES:
                    fres.addItem(text, k)
                fi = max(0, fres.findData(st["fresnel_k"]))
                fres.setCurrentIndex(fi)
                fres.setToolTip("Drawn radius of the first Fresnel zones; x1 is the exact physical size.")
                fres.currentIndexChanged.connect(
                    lambda _i, fc=fres: (st.__setitem__("fresnel_k", float(fc.currentData())),
                                         send("fresnel_scale", k=float(fc.currentData()))))
                sec_ov.add_row("Fresnel scale", fres)
            self._godot_secs.append(sec_ov)

        # 4. View
        sec_view = _section(lay, "View", before_stretch=True)
        base = QComboBox()
        for text, mode in self.BASEMAPS:
            base.addItem(text, mode)
        base.setCurrentIndex(max(0, base.findData(st["basemap"])))
        base.currentIndexChanged.connect(
            lambda _i, bc=base: (st.__setitem__("basemap", str(bc.currentData())),
                                 send("basemap", mode=str(bc.currentData()))))
        sec_view.add_row("Base map", base)

        cb_grid = QCheckBox("Graticule and place names")
        cb_grid.setChecked(bool(st["layers"].get("lyr_grid", False)))
        cb_grid.toggled.connect(lambda checked: self._on_godot_layer("lyr_grid", checked))
        sec_view.add_row("", cb_grid)

        cb_sun = QCheckBox("Sun lighting")
        cb_sun.setChecked(bool(st["sun"]))
        cb_sun.toggled.connect(lambda checked: (st.__setitem__("sun", bool(checked)), send("sun", on=bool(checked))))
        sec_view.add_row("", cb_sun)

        cb_leg = QCheckBox("Legend in the view")
        cb_leg.setChecked(bool(st["legend"]))
        cb_leg.toggled.connect(lambda checked: (st.__setitem__("legend", bool(checked)), send("legend", on=bool(checked))))
        sec_view.add_row("", cb_leg)

        cb_cine = QCheckBox("Cinematic orbit")
        cb_cine.setChecked(bool(st["cine"]))
        cb_cine.toggled.connect(lambda checked: (st.__setitem__("cine", bool(checked)), send("cine", on=bool(checked))))
        sec_view.add_row("", cb_cine)

        vrow = QWidget()
        vh = QHBoxLayout(vrow)
        vh.setContentsMargins(8, 4, 8, 4)
        btns = [("Frame scene", "reset", "Zoom to the network / reference scene (R)"),
                ("2D / 3D", "mode_2d", "Toggle top-down map view and 3D perspective (T)")]
        has_space = (any(s.get("kind") == "space_station" for s in (sc.get("systems") or []))
                     or bool((sc.get("ntn") or {}).get("sat_enu")) or bool(sc.get("constellations")))
        if has_space:
            btns.append(("Frame satellite", "frame_sat", "Zoom out to frame both the satellite and the ground network"))
        for text, cmd, tip in btns:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, c=cmd: send(c))
            vh.addWidget(b)
        sec_view.add_span(vrow)
        self._godot_secs.append(sec_view)

        # 5. Tools
        sec_tools = _section(lay, "Tools", before_stretch=True)
        self._godot_tool_checks = {}
        for key, label, tip, present in (
            ("place", "Place scenario", "Click the ground in the 3D view to move the scenario centre (or right-click)", True),
            ("street", "Street view", "Walk through the scene at eye level (W A S D, Shift run, drag look, Esc leave)", True),
            ("play", "Play snapshots", "Animate UE positions and serving links across consecutive engine snapshots",
             bool((sc.get("snapshots") or {}).get("frames"))),
        ):
            if not present:
                continue
            cb = QCheckBox(label)
            cb.setToolTip(tip)
            cb.toggled.connect(lambda checked, k=key: send(k, on=bool(checked)))
            sec_tools.add_row("", cb)
            self._godot_tool_checks[key] = cb

        for name, text in self.PANELS:
            if name == "contrib" and not sc.get("contrib"):
                continue
            cb = QCheckBox(text)
            on = bool(st["panels"].get(name, False))
            cb.setChecked(on)
            if on:
                send("panel", name=name, on=True)
            cb.toggled.connect(lambda checked, n=name: (st["panels"].__setitem__(n, bool(checked)),
                                                        send("panel", name=n, on=bool(checked))))
            sec_tools.add_row("", cb)

        trow = QWidget()
        th = QHBoxLayout(trow)
        th.setContentsMargins(8, 4, 8, 4)
        for text, slot, tip in (
            ("Screenshot", lambda: send("shot"), "Save a picture of the Godot 3D view"),
            ("Redraw", self.preview._draw_preview, "Rebuild the scene from the current parameters"),
            ("YAML…", self.preview._pop_out_yaml, "The YAML the run will use"),
            ("Summary…", self.preview._pop_out_summary, "Scenario summary"),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=slot: f())
            th.addWidget(b)
        sec_tools.add_span(trow)
        self._godot_secs.append(sec_tools)

        # 6. Shared Satellite footprint options when a satellite footprint exists
        lay.removeWidget(self.sec_foot.box)
        lay.insertWidget(lay.count() - 1, self.sec_foot.box)
        has_sat_map = any(str(h.get("key", "")).startswith("sat_") for h in (sc.get("heat") or []))
        has_sat_shells = any(bool(s.get("shells")) for s in (sc.get("systems") or []))
        self.sec_foot.box.setVisible(has_sat_map or has_sat_shells)

        # 7. Simulation numbers summary
        specs = sc.get("specs") or []
        if specs:
            sec_sp = _section(lay, "Simulation numbers", before_stretch=True)
            html = [f"<b>{s['title']}</b><br>" + "<br>".join(f"{a}: {b}" for a, b in s["rows"]) for s in specs]
            lab = QLabel("<br><br>".join(html))
            lab.setWordWrap(True)
            lab.setObjectName("HintLabel")
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            sec_sp.add_span(lab)
            self._godot_secs.append(sec_sp)

    def update_godot_maps(self, scene: Optional[Dict[str, Any]]) -> None:
        """Refresh Godot's analysis-map combo and engine status text after EngineMapRunner or HeatStyle updates."""
        if self._godot_view is None or not isinstance(scene, dict):
            return
        self._godot_scene = scene
        if self._godot_heat_combo is not None:
            self._populate_godot_heat_combo(scene)
        self.sec_style.box.setVisible(bool(scene.get("heat")))
        self._update_godot_map_info()

    def sync_godot_tool_state(self, key: str, on: bool) -> None:
        cb = self._godot_tool_checks.get(key)
        if cb is not None and cb.isChecked() != bool(on):
            cb.blockSignals(True)
            cb.setChecked(bool(on))
            cb.blockSignals(False)

    def _populate_godot_heat_combo(self, scene: Dict[str, Any]) -> None:
        cb = self._godot_heat_combo
        if cb is None:
            return
        st = self._godot_state
        layers = scene.get("heat") or []
        cb.blockSignals(True)
        cb.clear()
        cb.addItem("None", -1)
        chosen_idx = 0
        for i, h in enumerate(layers):
            cb.addItem(f"{h['title']} [{h['unit']}]", i)
            if st["heat_touched"] and st["heat_key"] == h.get("key"):
                chosen_idx = i + 1
        if not st["heat_touched"]:
            def_i = int(scene.get("default_heat", -1))
            if 0 <= def_i < len(layers):
                chosen_idx = def_i + 1
        cb.setCurrentIndex(chosen_idx)
        cb.blockSignals(False)

    def _on_godot_heat_chosen(self, _index: int) -> None:
        cb = self._godot_heat_combo
        if cb is None or self._godot_view is None:
            return
        idx = int(cb.currentData())
        layers = self._godot_scene.get("heat") or []
        self._godot_state["heat_touched"] = True
        self._godot_state["heat_key"] = layers[idx].get("key") if 0 <= idx < len(layers) else ""
        self._godot_view.send_ui("heat", idx=idx)

    def _on_godot_layer(self, key: str, on: bool) -> None:
        self._godot_state["layers"][key] = bool(on)
        if self._godot_view is not None:
            self._godot_view.send_ui("layer", key=key, on=bool(on))

    def _update_godot_map_info(self) -> None:
        if self._godot_map_info is None:
            return
        info = self._godot_scene.get("engine_info") or {}
        txt = self._format_engine_lines(info.get("engine"), info.get("why") or "", bool(self._godot_scene.get("heat")))
        self._godot_map_info.setText(txt)
        self._godot_map_info.setVisible(bool(txt))

    def _clear_godot_sections(self) -> None:
        self._godot_heat_combo = None
        self._godot_map_info = None
        self._godot_tool_checks = {}
        for sec in self._godot_secs:
            sec.box.setParent(None)
            sec.box.deleteLater()
        self._godot_secs = []

    def clear_godot(self) -> None:
        """Back to the CesiumJS controls."""
        self._godot_view = None
        self._godot_scene = {}
        self._clear_godot_sections()
        self._sync_engine_combo(False)
        for name in self.CESIUM_SECTIONS:
            getattr(self, name).box.setVisible(True)
        self._apply_caps()
