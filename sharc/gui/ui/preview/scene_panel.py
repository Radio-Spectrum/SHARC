"""Scene panel: what the 3D view shows, for the current scenario only.

The 3D page reports what the scene offers (`publishCaps` in app.js: layers, analysis maps, tools); this panel lists
those and nothing else, so a control never appears for something the scenario does not have. Every action goes back
to the page (`sharcMap`, `sharcLayer`, `sharcPress`).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from ui.components.properties import SectionBody

# Tools of the page: (caps key, element id in index.html, label, tooltip)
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


def _section(parent_lay: QVBoxLayout, title: str) -> SectionBody:
    box = QGroupBox()
    box.setFlat(True)
    box.setObjectName("Section")
    box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    sec = SectionBody(box, title)
    box.setLayout(sec.outer)
    parent_lay.addWidget(box)
    sec.box = box
    return sec


class ScenePanel(QScrollArea):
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

        # Analysis map
        self.sec_map = _section(lay, "Analysis map")
        self.map_combo = QComboBox()
        self.map_combo.currentIndexChanged.connect(self._on_map_chosen)
        self.sec_map.add_row("Map", self.map_combo)
        self.map_info = QLabel()
        self.map_info.setWordWrap(True)
        self.map_info.setObjectName("HintLabel")
        self.map_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sec_map.add_span(self.map_info)

        self.sec_style = _section(lay, "Map style")
        style_box = preview_tab._build_heat_style_group()
        style_box.setTitle("")
        style_box.setFlat(True)
        self.sec_style.add_span(style_box)
        self.sec_style.toggle()                              # collapsed until needed

        # Layers and overlays (rebuilt for every scene)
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

        # View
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

        # Tools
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

        # Satellite footprint settings: only with a satellite in the scene
        self.sec_foot = _section(lay, "Satellite footprint")
        foot_box = preview_tab._build_footprint_group()
        foot_box.setTitle("")
        foot_box.setFlat(True)
        self.sec_foot.add_span(foot_box)

        lay.addStretch(1)
        self.setWidget(body)
        self._apply_caps()

    # ---------------------------------------------------------------- page I/O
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

    def _apply_caps(self) -> None:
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
            if self._godot_view is not None:                 # Godot draws: only its own controls are shown
                for name in self.CESIUM_SECTIONS:
                    getattr(self, name).box.setVisible(False)
        self._update_map_info()

    def _update_map_info(self) -> None:
        caps = self.caps
        eng = caps.get("engine") or {}
        why = caps.get("engine_why") or ""
        lines = []
        if self._engine_state == "computing":
            lines.append("Computing the victim I/N map with the engine (one snapshot)…")
        elif eng:
            m, v = eng.get("model") or {}, eng.get("victim") or {}
            lines.append(f"Victim I/N from the engine: channel {m.get('channel', '?')}, {m.get('link', '').lower()}, "
                         f"victim antenna {m.get('victim_antenna', '?')}, IMT transmit power after power control.")
            if v.get("inr_db") is not None:
                lines.append(f"At the victim: {v['inr_db']:.1f} dB (engine snapshot), map {v['inr_map_db']:.1f} dB. "
                             f"One snapshot: UE positions and random channel terms of that draw.")
        elif why and why != "computing":
            lines.append(f"Victim I/N map not available: {why}.")
        if not caps.get("maps"):
            lines.append("No analysis map for this scene.")
        self.map_info.setText("\n".join(lines))
        self.map_info.setVisible(bool(lines))


    # ---------------------------------------------------------------- the Godot engine (one engine at a time)
    CESIUM_SECTIONS = ("sec_map", "sec_style", "sec_layers", "sec_overlays", "sec_view", "sec_tools", "sec_foot")
    FRESNEL_SCALES = (("True scale (x1)", 1.0), ("x4", 4.0), ("x25", 25.0))
    BASEMAPS = (("Photorealistic 3D (Google)", "photo"), ("World terrain + OSM buildings", "osm"),
                ("World terrain (Cesium)", "terrain"))
    LAYERS = (("lyr_bs", "Base stations"), ("lyr_lobes", "Antenna gain lobes"), ("lyr_beams", "Beams"),
              ("lyr_ues", "User equipment"), ("fresnel", "First Fresnel zones"))
    PANELS = (("specs", "Simulation numbers"), ("contrib", "Interference by base station"), ("plots", "Engine plots"))

    def set_godot(self, view, scene) -> None:
        """Godot draws the 3D view: its controls replace the CesiumJS ones here (the controls never sit on the 3D scene)."""
        self.clear_godot()
        self._godot_view = view
        for name in self.CESIUM_SECTIONS:
            getattr(self, name).box.setVisible(False)
        lay = self._lay

        def send(cmd, **kw):
            v = self._godot_view
            if v is not None:
                v.send_ui(cmd, **kw)

        sec = _section(lay, "Layers")
        for key, text in self.LAYERS:
            cb = QCheckBox(text)
            cb.setChecked(True)
            cb.toggled.connect(lambda on, k=key: send("layer", key=k, on=bool(on)))
            sec.add_row("", cb)
        self._godot_secs.append(sec)

        sec = _section(lay, "Ground map and base map")
        heat = QComboBox()
        heat.addItem("Off", -1)
        for i, h in enumerate((scene or {}).get("heat") or []):
            heat.addItem(f"{h['title']} [{h['unit']}]", i)
        heat.currentIndexChanged.connect(lambda _i: send("heat", idx=int(heat.currentData())))
        sec.add_row("Heat map", heat)
        base = QComboBox()
        for text, mode in self.BASEMAPS:
            base.addItem(text, mode)
        base.currentIndexChanged.connect(lambda _i: send("basemap", mode=str(base.currentData())))
        sec.add_row("Base map", base)
        fres = QComboBox()
        for text, k in self.FRESNEL_SCALES:
            fres.addItem(text, k)
        fres.setToolTip("Drawn size of the first Fresnel zones; x1 is the physical size.")
        fres.currentIndexChanged.connect(lambda _i: send("fresnel_scale", k=float(fres.currentData())))
        sec.add_row("Fresnel zone size", fres)
        self._godot_secs.append(sec)

        sec = _section(lay, "On the 3D view")
        for name, text in self.PANELS:
            cb = QCheckBox(text)
            cb.setChecked(False)
            cb.toggled.connect(lambda on, n=name: send("panel", name=n, on=bool(on)))
            sec.add_row("", cb)
        cine = QCheckBox("Cinematic orbit")
        cine.toggled.connect(lambda on: send("cine", on=bool(on)))
        sec.add_row("", cine)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(8, 4, 8, 4)
        for text, cmd in (("Reset view", "reset"), ("Screenshot", "shot")):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, c=cmd: send(c))
            h.addWidget(b)
        sec.add_span(row)
        self._godot_secs.append(sec)

        specs = (scene or {}).get("specs") or []
        if specs:
            sec = _section(lay, "Simulation numbers")
            html = []
            for s in specs:
                html.append(f"<b>{s['title']}</b><br>" + "<br>".join(f"{a}: {b}" for a, b in s["rows"]))
            lab = QLabel("<br><br>".join(html))
            lab.setWordWrap(True)
            lab.setObjectName("HintLabel")
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            sec.add_span(lab)
            self._godot_secs.append(sec)

    def clear_godot(self) -> None:
        """Back to the CesiumJS controls."""
        self._godot_view = None
        for sec in self._godot_secs:
            sec.box.setParent(None)
            sec.box.deleteLater()
        self._godot_secs = []
        for name in self.CESIUM_SECTIONS:
            getattr(self, name).box.setVisible(True)
        self._apply_caps()
