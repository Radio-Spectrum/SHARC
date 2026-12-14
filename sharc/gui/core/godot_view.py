"""Hybrid 3D view: Godot 4 draws the engine scene over the Cesium ion photogrammetry of the CesiumJS preview.

The CesiumJS preview stays the main view. The hybrid view is a second renderer beside it: Godot 4.4 (Forward+) with
the 3D Tiles for Godot extension (Apache-2.0, built on cesium-native). The extension streams the same Cesium ion
asset as the preview (Google Photorealistic 3D Tiles, ion asset 2275207) with the user's own ion token.
sharc/gui/godot_view/main.gd draws on top what this module writes from the scene on the preview: base-station masts
and panels, the snapshot beams with their gain lobes (core/beam_lobes) and the UEs. Its camera follows the CesiumJS
camera (the page calls set_camera on the bridge; this module forwards the pose over a local TCP socket).

Engine output and illustration:
- positions, pointing, beams, gain lobes and gains are the engine's, as in the CesiumJS preview;
- the particles that run along each beam only show which UE the beam serves (a tracer), not a propagation path;
- sun, shadows, sky and glow are illustration.

Frames: the local scene frame is the East-North-Up frame of WGS84 at the scene reference, the frame of the CesiumJS
preview (Transforms.eastNorthUpToFixedFrame). main.gd maps it to the extension's frames.

Token: Godot gets the ion token in the SHARC_ION_TOKEN environment variable of its own process, never on the command
line. The extension keeps a plain-text copy in user://cache/ion_session.dat; on Windows that is
%APPDATA%\\Godot\\app_userdata\\SHARC Hybrid View\\cache\\ion_session.dat. main.gd deletes it when the view closes,
and forget_token() deletes it too when Godot had to be killed.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

PROJECT_DIR = Path(__file__).resolve().parent.parent / "godot_view"
PROJECT_NAME = "SHARC Hybrid View"                 # config/name in project.godot: names the user:// folder
DEFAULT_GODOT = Path("C:/tools/godot/4.4.1/Godot_v4.4.1-stable_win64.exe")
DEFAULT_PLUGIN = Path("C:/tools/godot/plugin_v1.0.1")
PLUGIN_DLL = "Godot3DTiles.windows.template_release.x86_64.dll"
PLUGIN_GDEXTENSION = "Godot3DTiles.gdextension"
ION_ASSET_PHOTOREALISTIC = 2275207
WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
LOBE_SCALE_OF_RADIUS = 0.9 * 0.6                   # app.js: lobes at 0.9 x arrowLenM, arrowLenM = 0.6 x hex radius


# ---------------------------------------------------------------------------------------------------------- frames
def geodetic_to_ecef(lat_deg: float, lon_deg: float, alt_m: float) -> np.ndarray:
    """ECEF position [m] of a WGS84 geodetic point (height above the ellipsoid)."""
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    e2 = WGS84_F * (2.0 - WGS84_F)
    n = WGS84_A / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    return np.array([(n + alt_m) * math.cos(lat) * math.cos(lon),
                     (n + alt_m) * math.cos(lat) * math.sin(lon),
                     (n * (1.0 - e2) + alt_m) * math.sin(lat)])


def enu_basis(lat_deg: float, lon_deg: float) -> np.ndarray:
    """3x3 matrix whose columns are East, North and Up at (lat, lon), in ECEF.

    Up is the WGS84 ellipsoid normal, as in Cesium's Transforms.eastNorthUpToFixedFrame."""
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    sl, cl, so, co = math.sin(lat), math.cos(lat), math.sin(lon), math.cos(lon)
    return np.array([[-so, -sl * co, cl * co],
                     [co, -sl * so, cl * so],
                     [0.0, cl, sl]])


def model_axes(az_deg: float, el_deg: float) -> List[List[float]]:
    """Model axes (+X, +Y, +Z) in local ENU for a glTF model turned to azimuth `az_deg` and elevation `el_deg`.

    Same placement as the CesiumJS preview (heading = -azimuth, pitch = elevation; azimuth counter-clockwise from
    East, as the engine): glTF +Z is the boresight, +X its left and +Y up."""
    a, e = math.radians(az_deg), math.radians(el_deg)
    z = np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
    x = np.array([-math.sin(a), math.cos(a), 0.0])
    y = np.cross(z, x)
    return [x.tolist(), y.tolist(), z.tolist()]


def camera_pose(lat_deg: float, lon_deg: float, alt_m: float, range_m: float, pitch_deg: float = -45.0,
                fovy_deg: float = 40.0) -> Dict[str, Any]:
    """Camera looking North at the point (lat, lon, alt) from `range_m` away, pitched down by `pitch_deg`.

    The same framing as the CesiumJS preview (HeadingPitchRange(0, pitch, range)). ECEF position "o", view direction
    "d", up "u" and right "r", as the page sends them."""
    r = enu_basis(lat_deg, lon_deg)
    north, up = r[:, 1], r[:, 2]
    p = math.radians(pitch_deg)
    d = math.cos(p) * north + math.sin(p) * up
    u = -math.sin(p) * north + math.cos(p) * up
    o = geodetic_to_ecef(lat_deg, lon_deg, alt_m) - range_m * d
    return {"o": o.tolist(), "d": d.tolist(), "u": u.tolist(), "r": np.cross(d, u).tolist(), "fovy_deg": fovy_deg}


def jet(t: float) -> List[float]:
    """The colour scale of the beam markers in the CesiumJS preview (app.js jetRGB), as 0..1 RGB."""
    t = min(1.0, max(0.0, float(t)))
    return [min(1.0, max(0.0, 1.5 - abs(4.0 * t - c))) for c in (3.0, 2.0, 1.0)]


# ---------------------------------------------------------------------------------------------------------- scene
def imt_part(payload: Dict[str, Any]) -> Dict[str, Any]:
    """The IMT scene of a preview payload (a composite payload keeps it under "imt")."""
    if isinstance(payload, dict) and payload.get("composite"):
        return payload.get("imt") or {}
    return payload if isinstance(payload, dict) else {}


class _GlbFiles:
    """Writes the preview's registered models (core/model_factory) as GLB files Godot can read."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.paths: Dict[str, str] = {}
        self.missing = 0

    def path(self, uri: str) -> Optional[str]:
        from core import model_factory
        name = str(uri).rsplit("/", 1)[-1]
        name = name[:-4] if name.endswith(".glb") else name
        if name not in self.paths:
            try:
                data = model_factory.glb(name)
            except KeyError:                       # dropped from the registry since the scene was drawn
                self.missing += 1
                return None
            target = self.folder / f"{name}.glb"
            target.write_bytes(data)
            self.paths[name] = target.as_posix()
        return self.paths[name]


FRESNEL_MAX_ZONES = 12


def first_fresnel_semi_axes_m(dist_m: float, freq_mhz: float) -> Tuple[float, float]:
    """(semi-major, semi-minor) of the first Fresnel zone of a free-space link A-B, both in metres.

    The boundary of the first zone is the set of points P with |AP| + |PB| = d + lambda / 2: a prolate spheroid with
    its foci on A and B. Semi-major a = (d + lambda / 2) / 2 (the tips lie lambda / 4 beyond A and B), semi-minor
    b = sqrt(a^2 - (d / 2)^2) = 0.5 sqrt(lambda d + lambda^2 / 4). The textbook radius sqrt(lambda d1 d2 / (d1 + d2))
    is the d >> lambda approximation of this: 0.5 sqrt(lambda d) at the midpoint, within lambda / (8 d) of b."""
    lam = 299.792458 / float(freq_mhz)
    d = float(dist_m)
    a = 0.5 * (d + 0.5 * lam)
    return a, math.sqrt(a * a - 0.25 * d * d)


def first_fresnel_radius_m(dist_m: float, freq_mhz: float) -> float:
    """Largest radius of the first Fresnel zone (semi-minor axis of first_fresnel_semi_axes_m)."""
    return first_fresnel_semi_axes_m(dist_m, freq_mhz)[1]


def _model(name: str, glb: Optional[str], enu: Sequence[float], az_deg: float, el_deg: float,
           scale: float = 1.0) -> Optional[Dict[str, Any]]:
    if glb is None:
        return None
    return {"name": name, "glb": glb, "enu": [float(v) for v in enu], "basis": model_axes(az_deg, el_deg),
            "scale": float(scale)}


def build_specs(imt: Dict[str, Any], fresnel: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The simulation numbers shown on the hybrid view: [{"title", "rows": [[label, value], ...]}], all from the
    engine scene of the preview (nothing here is computed from a model of its own)."""
    stations = imt.get("base_stations") or []
    sites = {(round(float(b["x"]), 1), round(float(b["y"]), 1)) for b in stations}
    ues = imt.get("ue_positions") or []
    links = imt.get("links") or []
    scenario = [["Topology", str(imt.get("topology_type", "-")).replace("_", " ").title()],
                ["Base stations", f"{len(stations)} sectors, {len(sites)} sites"],
                ["User equipment", f"{len(ues)}"],
                ["BS height", f"{float(imt.get('bs_height_m') or 0.0):.0f} m"],
                ["UE height", f"{float(imt.get('ue_height_m') or 0.0):.1f} m"],
                ["BS downtilt", f"{float(imt.get('downtilt_deg') or 0.0):.1f}°"]]
    sections: List[Dict[str, Any]] = []
    if links:
        lk = links[0]
        scenario += [["Frequency", f"{float(lk['freq_mhz']):.0f} MHz"], ["Bandwidth", f"{float(lk['bandwidth_mhz']):.0f} MHz"],
                     ["BS Tx power", f"{float(lk['tx_power_dbm']):.1f} dBm"]]
    sections.append({"title": "Scenario", "rows": scenario})
    inter = imt.get("interference") or {}
    if inter.get("inr_db") is not None:
        sections.append({"title": f"Victim: {inter.get('victim_name', 'system')}", "rows": [
            ["Interference PSD", f"{float(inter['psd_dbm_mhz']):.1f} dBm/MHz"],
            ["Noise PSD", f"{float(inter['noise_psd_dbm_mhz']):.1f} dBm/MHz"],
            ["I/N", f"{float(inter['inr_db']):+.1f} dB"]]})
    if links:
        best = max(links, key=lambda k: float(k.get("snr_db", -1e9)))
        sections.append({"title": "Strongest sampled link", "rows": [
            ["Distance", f"{float(best['dist_m']):.0f} m"], ["Free-space loss", f"{float(best['fspl_db']):.1f} dB"],
            ["BS gain toward UE", f"{float(best['g_tx_dbi']):.1f} dBi"], ["UE gain", f"{float(best['g_rx_dbi']):.1f} dBi"],
            ["Received power", f"{float(best['rx_power_dbm']):.1f} dBm"], ["SNR", f"{float(best['snr_db']):.1f} dB"]]})
    if fresnel:
        longest = max(fresnel, key=lambda z: float(z["dist_m"]))
        sections.append({"title": "First Fresnel zone (free space)", "rows": [
            ["Wavelength", f"{float(longest['lambda_m']) * 100:.2f} cm"],
            ["Longest link", f"{float(longest['dist_m']):.0f} m"],
            ["Zone radius (middle)", f"{float(longest['radius_m']):.1f} m"],
            ["Zones drawn", f"{len(fresnel)} longest links"]]})
    return sections


HEAT_CMAPS = {"psd": "viridis", "power": "viridis", "inr": "magma"}
HEAT_ALPHA = 0.5
M_PER_DEG = 111_320.0                                # the constant core/heatmap.py uses to size its grid


def heat_layers(heat: Optional[Dict[str, Any]], folder: Path) -> List[Dict[str, Any]]:
    """Ground heat maps of the engine (core/heatmap.compute) as transparent PNG textures for the Godot view.

    The grid is square in the local East-North frame (row 0 = south); the PNG has north on top. The colours follow
    the value range of the engine map (vmin..vmax), the legend ships its own colour stops."""
    if not heat or not heat.get("maps"):
        return []
    import matplotlib
    from matplotlib import colormaps
    n = int(heat["n"])
    half_m = 0.5 * (float(heat["north"]) - float(heat["south"])) * M_PER_DEG
    out: List[Dict[str, Any]] = []
    for key, m in heat["maps"].items():
        cmap = colormaps[HEAT_CMAPS.get(key, "viridis")]
        v = np.asarray(m["values"], float).reshape(n, n)
        lo, hi = float(m["vmin"]), float(m["vmax"])
        t = np.clip((v - lo) / max(hi - lo, 1e-9), 0.0, 1.0)
        rgba = cmap(t)
        rgba[..., 3] = HEAT_ALPHA * np.clip(0.25 + 1.5 * t, 0.0, 1.0)       # weak cells fade out, the map stays readable
        png = folder / f"heat_{key}.png"
        matplotlib.image.imsave(str(png), np.flipud(rgba))
        stops = [matplotlib.colors.to_hex(cmap(x)) for x in (0.0, 0.25, 0.5, 0.75, 1.0)]
        out.append({"key": key, "title": m["title"], "unit": m["unit"], "vmin": lo, "vmax": hi,
                    "png": str(png).replace("\\", "/"), "half_m": half_m, "stops": stops})
    return out


def plots_image(result: Optional[Dict[str, Any]], threshold_db: Optional[float], folder: Path) -> Optional[str]:
    """The engine plots (spectrum, interference by base station, I/N against distance) as one wide PNG for the
    Godot view: the very figure of the Plots dock (core/engine_plots.draw), so the numbers are the same."""
    from core import engine_plots
    if not engine_plots.available(result):
        return None
    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        fig = Figure(figsize=(15.0, 3.3), dpi=110)
        FigureCanvasAgg(fig)
        engine_plots.draw(fig, result, threshold_db, font_pt=8.0)
        fig.subplots_adjust(left=0.05, right=0.99, bottom=0.2, top=0.86, wspace=0.28)
        png = folder / "plots.png"
        fig.savefig(str(png), facecolor=fig.get_facecolor())
    except Exception:  # noqa: BLE001 - a plot must never stop the view
        return None
    return str(png).replace("\\", "/")


def link_cards(imt: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every sampled link with the numbers of its card (click a link in the view)."""
    cards = []
    for lk in imt.get("links") or []:
        try:
            cards.append({"name": f"BS {lk['bs']} to UE {lk['ue']}", "a": [float(v) for v in lk["bs_xyz"]],
                          "b": [float(v) for v in lk["ue_xyz"]],
                          "rows": [["Distance", f"{float(lk['dist_m']):.0f} m"],
                                   ["Free-space loss", f"{float(lk['fspl_db']):.1f} dB"],
                                   ["BS gain toward UE", f"{float(lk['g_tx_dbi']):.1f} dBi"],
                                   ["UE gain", f"{float(lk['g_rx_dbi']):.1f} dBi"],
                                   ["Received power", f"{float(lk['rx_power_dbm']):.1f} dBm"],
                                   ["SNR", f"{float(lk['snr_db']):.1f} dB"]]})
        except (KeyError, TypeError, ValueError):
            continue
    return cards


def contribution_bars(imt: Dict[str, Any], top: int = 8) -> Dict[str, Any]:
    """Share of each base station in the interference at the victim, from the engine (interference.contrib)."""
    inter = imt.get("interference") or {}
    contrib = inter.get("contrib")
    if not contrib:
        return {}
    c = np.asarray(contrib, float)
    lin = 10.0 ** (c / 10.0)
    share = 100.0 * lin / max(float(lin.sum()), 1e-30)
    order = np.argsort(-share)[:top]
    return {"title": "Interference by base station", "rows": [[f"BS {int(i)}", float(share[i]), float(c[i])] for i in order],
            "total_psd_dbm_mhz": inter.get("psd_dbm_mhz"), "inr_db": inter.get("inr_db")}


def godot_scene(payload: Dict[str, Any], folder: Path) -> Dict[str, Any]:
    """Write the scene file of main.gd (and the GLB files it names) for a preview payload; return the scene.

    Raises ValueError when the payload has no base-station scene (the hybrid view draws MACROCELL, HOTSPOT and
    SINGLE_BS scenes for now)."""
    imt = imt_part(payload)
    ref, stations = imt.get("reference"), imt.get("base_stations")
    if not ref or not stations:
        raise ValueError("The hybrid view needs a base-station scene (MACROCELL, HOTSPOT or SINGLE_BS) "
                         "on the preview.")
    folder.mkdir(parents=True, exist_ok=True)
    lat, lon, alt = float(ref["lat_deg"]), float(ref["lon_deg"]), float(ref.get("alt_m") or 0.0)
    radius = float(imt.get("hex_radius_m") or 50.0)
    files = _GlbFiles(folder)
    models: List[Optional[Dict[str, Any]]] = []
    segments: List[Dict[str, Any]] = []
    points: List[Dict[str, Any]] = []

    bsm = (imt.get("models") or {}).get("bs")
    if bsm:                                        # app.js addSiteModels: one mast per site, one panel per sector
        sites: Dict[Tuple[float, float], List[int]] = {}
        for i, s in enumerate(stations):
            sites.setdefault((round(float(s["x"]), 1), round(float(s["y"]), 1)), []).append(i)
        arm = float(bsm["panel"]["arm_m"]) + float(bsm["panel"]["depth_m"]) / 2.0
        mast_of = bsm.get("mast_of") or []
        for idx in sites.values():
            s0 = stations[idx[0]]
            k = mast_of[idx[0]] if idx[0] < len(mast_of) else 0
            mast = bsm["masts"][k] if k < len(bsm["masts"]) else bsm["masts"][0]
            models.append(_model("Base-station mast", files.path(mast["uri"]), (s0["x"], s0["y"], 0.0), 0.0, 0.0))
            for i in idx:
                s = stations[i]
                a = math.radians(float(s["azimuth_deg"]))
                models.append(_model(f"Sector antenna {float(s['azimuth_deg']):.0f} deg", files.path(bsm["panel"]["uri"]),
                                     (s["x"] + arm * math.cos(a), s["y"] + arm * math.sin(a), s["z"]),
                                     float(s["azimuth_deg"]), -float(s.get("downtilt_deg") or 0.0)))

    ue_r = max(1.5, 0.006 * radius)
    h_ue = float(imt.get("ue_height_m") or 1.5)
    for i, u in enumerate(imt.get("ue_positions") or []):
        points.append({"name": f"UE {i}", "enu": [float(u["x"]), float(u["y"]), h_ue],
                       "rgba": [0.92, 0.92, 0.92, 1.0], "radius_m": 0.6 * ue_r})

    beams = (imt.get("beams") or {}).get("beams") or []
    gv = [float(b["g_victim_dbi"]) for b in beams if b.get("g_victim_dbi") is not None]
    lo, hi = (min(gv), max(gv)) if gv else (0.0, 0.0)
    lobe_scale = LOBE_SCALE_OF_RADIUS * radius
    tube = max(0.4, 0.0015 * radius)
    for b in beams:
        g = b.get("g_victim_dbi")
        t = (float(g) - lo) / (hi - lo) if (g is not None and hi > lo) else 0.5
        rgba = jet(t) + [0.9]
        bx, by, bz = (float(v) for v in b["bs_xyz"])
        az, el, dist = math.radians(b["beam_az_deg"]), math.radians(b["beam_el_deg"]), float(b["dist_m"])
        end = [bx + dist * math.cos(el) * math.cos(az), by + dist * math.cos(el) * math.sin(az), bz + dist * math.sin(el)]
        segments.append({"name": f"Beam BS {b['bs']} to UE {b['ue']}", "a": [bx, by, bz], "b": end, "rgba": rgba,
                         "radius_m": tube, "dashed": bool(b.get("clipped"))})
        points.append({"name": f"Scheduled UE {b['ue']} (BS {b['bs']})", "enu": [float(v) for v in b["ue_xyz"]],
                       "rgba": rgba, "radius_m": ue_r})
        if b.get("lobe"):
            models.append(_model(f"Gain lobe BS {b['bs']} beam {b['beam']}", files.path(b["lobe"]["uri"]),
                                 (bx, by, bz), float(b["sector_az_deg"]), 0.0, lobe_scale))

    fresnel: List[Dict[str, Any]] = []
    links = sorted(imt.get("links") or [], key=lambda lk: -float(lk.get("dist_m") or 0.0))[:FRESNEL_MAX_ZONES]
    for k, lk in enumerate(links):      # the longest links have the zones worth seeing; all of them would be a haze
        a, b = [float(v) for v in lk["bs_xyz"]], [float(v) for v in lk["ue_xyz"]]
        d = math.dist(a, b)
        if d < 1.0 or not lk.get("freq_mhz"):
            continue
        t = (float(lk.get("snr_db", 0.0)) + 10.0) / 50.0                  # app.js linkColor: -10 dB blue ... 40 dB red
        semi_major, semi_minor = first_fresnel_semi_axes_m(d, float(lk["freq_mhz"]))
        fresnel.append({"name": f"Link BS {lk['bs']} to UE {lk['ue']}: {lk['snr_db']} dB SNR", "a": a, "b": b,
                        "radius_m": semi_minor, "half_m": semi_major, "dist_m": d,
                        "lambda_m": 299.792458 / float(lk["freq_mhz"]), "rgba": jet(t) + [0.9]})

    extent = max([math.hypot(float(s["x"]), float(s["y"])) for s in stations] + [0.0]) + radius
    heat_layers_ = heat_layers(imt.get("heat"), folder)
    scene = {
        "source": "engine",
        "reference": {"lat_deg": lat, "lon_deg": lon, "alt_m": alt},
        "reference_ecef": geodetic_to_ecef(lat, lon, alt).tolist(),
        "enu_to_ecef": enu_basis(lat, lon).T.tolist(),          # columns East, North, Up
        "ion_asset": ION_ASSET_PHOTOREALISTIC,
        "max_sse": 8.0,
        "sun": {"az_deg": 45.0, "el_deg": 50.0},
        "camera": camera_pose(lat, lon, alt, max(2.6 * extent, 400.0)),
        "models": [m for m in models if m is not None],
        "segments": segments,
        "points": points,
        "fresnel": fresnel,
        "specs": build_specs(imt, fresnel),
        "heat": heat_layers_,
        "links": link_cards(imt),
        "contrib": contribution_bars(imt),
        "plots_png": plots_image(payload.get("engine_result") if isinstance(payload, dict) else None,
                                 payload.get("threshold_db") if isinstance(payload, dict) else None, folder),
        "missing_models": files.missing,
    }
    (folder / "scene.json").write_text(json.dumps(scene), encoding="utf-8")
    return scene


# ---------------------------------------------------------------------------------------------------------- install
def _setting(key: str) -> str:
    try:
        from PySide6.QtCore import QSettings
        return str(QSettings("SHARC", "GUI").value(key, "") or "").strip()
    except Exception:  # noqa: BLE001 - no Qt settings: use the defaults
        return ""


def preferred_engine() -> str:
    """The 3D renderer of the Preview tab, from Settings: "godot" (hybrid, the default) or "cesium". Only one of the
    two runs at a time."""
    value = str(_setting("preview/engine") or "godot").lower()
    return "cesium" if value.startswith("cesium") else "godot"


def find_godot() -> Path:
    """Godot 4.4 executable: SHARC_GODOT_EXE, then the hybrid/godot_exe setting, then the default install."""
    return Path(os.environ.get("SHARC_GODOT_EXE") or _setting("hybrid/godot_exe") or DEFAULT_GODOT)


def find_plugin() -> Path:
    """Unpacked 3D Tiles for Godot release (addons/ and bin/): SHARC_GODOT_PLUGIN, hybrid/godot_plugin, default."""
    return Path(os.environ.get("SHARC_GODOT_PLUGIN") or _setting("hybrid/godot_plugin") or DEFAULT_PLUGIN)


def ion_token() -> str:
    """The user's Cesium ion token (Terrain tab). Never print or log it."""
    return _setting("terrain/terr_ion_token")


def ensure_project(project: Path = PROJECT_DIR, plugin: Optional[Path] = None) -> List[str]:
    """Copy the extension into the Godot project once (it is not in the repository); return the problems found."""
    plugin = plugin or find_plugin()
    problems = []
    addon = project / "addons" / "cesium_godot"
    if not (addon / "plugin.cfg").exists():
        source = plugin / "addons" / "cesium_godot"
        if (source / "plugin.cfg").exists():
            shutil.copytree(source, addon, dirs_exist_ok=True)
        else:
            problems.append(f"3D Tiles for Godot not found in {plugin} (expected addons/cesium_godot).")
    for name in (PLUGIN_GDEXTENSION, PLUGIN_DLL):
        target = project / "bin" / name
        if not target.exists():
            if (plugin / "bin" / name).exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(plugin / "bin" / name, target)
            else:
                problems.append(f"{name} not found in {plugin / 'bin'}.")
    return problems


def needs_import(project: Path = PROJECT_DIR) -> bool:
    """True until Godot has scanned the project once (it then knows the extension's classes)."""
    return not (project / ".godot" / "extension_list.cfg").exists()


def import_command(exe: Path, project: Path = PROJECT_DIR) -> List[str]:
    return [str(exe), "--headless", "--path", str(project), "--import"]


def godot_args(project: Path, scene_file: Path, port: int = 0, wid: Optional[int] = None,
               size: Optional[Tuple[int, int]] = None, orbit: bool = False) -> List[str]:
    """Command line of the view. The ion token is not on it (environment only)."""
    args = ["--path", str(project)]
    if wid:
        args += ["--wid", str(int(wid))]
    if size:
        args += ["--resolution", f"{int(size[0])}x{int(size[1])}", "--position", "0,0"]
    args += ["--", "--scene", Path(scene_file).as_posix()]
    if port:
        args += ["--port", str(int(port))]
    if orbit:
        args += ["--orbit", "1"]            # own mouse camera (the Preview tab cannot forward the mouse to CesiumJS)
    return args


def user_dir() -> Path:
    """Godot's user:// folder of the project."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "Godot" / "app_userdata" / PROJECT_NAME
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "godot" / "app_userdata" / PROJECT_NAME


def forget_token() -> bool:
    """Delete the extension's plain-text copy of the ion token; True when there was one."""
    try:
        (user_dir() / "cache" / "ion_session.dat").unlink()
        return True
    except FileNotFoundError:
        return False


# ---------------------------------------------------------------------------------------------------------- window
def _child_window(parent_hwnd: int, pid: int) -> int:
    """Godot's window of process `pid`, made a child of `parent_hwnd` (Windows); 0 until Godot has created it.

    Godot 4.4 --wid on Windows does not make a child window: it creates a visible popup owned by the parent, at the
    size and position of the command line, outside the Qt widget. The popup is re-parented here: WS_CHILD style
    without caption or border, SetParent, then the caller sizes it to the host (_move_window)."""
    if sys.platform != "win32" or not parent_hwnd or not pid:
        return 0
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
    found: List[int] = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(hwnd):
            return True
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        if name.value == "Engine":                      # Godot's window class (the IME and D3D helpers are hidden)
            found.append(int(hwnd))
            return False
        return True

    user32.EnumWindows(proc_type(visit), 0)
    if not found:
        user32.EnumChildWindows(wintypes.HWND(parent_hwnd), proc_type(visit), 0)    # already a child
    if not found:
        return 0
    hwnd = found[0]
    gwl_style, ws_child, ws_visible = -16, 0x40000000, 0x10000000
    ws_frame = 0x80000000 | 0x00C00000 | 0x00040000 | 0x00080000 | 0x00020000 | 0x00010000    # popup caption sizing box
    style = user32.GetWindowLongPtrW(hwnd, gwl_style)
    user32.SetWindowLongPtrW(hwnd, gwl_style, (style & ~ws_frame & 0xFFFFFFFF) | ws_child | ws_visible)
    user32.SetParent(wintypes.HWND(hwnd), wintypes.HWND(parent_hwnd))
    return hwnd


def _move_window(hwnd: int, width: int, height: int) -> None:
    if sys.platform == "win32" and hwnd:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        swp_nozorder, swp_framechanged, swp_showwindow = 0x0004, 0x0020, 0x0040
        user32.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, max(1, int(width)), max(1, int(height)),
                            swp_nozorder | swp_framechanged | swp_showwindow)


def make_view(bridge=None, run_js=None, parent=None, embedded: bool = False):
    """The hybrid view (Qt is imported here, so the functions above stay usable without it).

    embedded=False: a window of its own. embedded=True: a plain child widget for the Preview tab, which calls
    shutdown() when it switches back to CesiumJS."""
    from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
    from PySide6.QtNetwork import QHostAddress, QTcpServer
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

    class HybridView(QWidget):
        """Godot runs inside this window (--wid) and follows the CesiumJS camera."""

        def __init__(self):
            super().__init__(parent) if embedded else super().__init__(parent, Qt.Window)
            if not embedded:
                self.setWindowTitle("Hybrid 3D view (Godot over Cesium ion)")
                self.resize(1280, 800)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            self.host = QWidget(self)
            self.host.setAttribute(Qt.WA_NativeWindow, True)
            self.host.setMinimumSize(320, 200)
            lay.addWidget(self.host, 1)
            self.status = QLabel("", self)
            self.status.setWordWrap(True)
            lay.addWidget(self.status)
            self._server = QTcpServer(self)
            self._server.newConnection.connect(self._accept)
            self._sock = None
            self._proc: Optional[QProcess] = None
            self._importer: Optional[QProcess] = None
            self._child = 0
            self._last_camera: Optional[str] = None
            self._folder: Optional[Path] = None
            self._payload: Optional[Dict[str, Any]] = None
            self._fit = QTimer(self, interval=250)
            self._fit.timeout.connect(self._fit_child)
            if bridge is not None and hasattr(bridge, "camera_changed"):
                bridge.camera_changed.connect(self.send_camera)

        # -- start
        def start(self, payload: Dict[str, Any]) -> str:
            """Open the view on `payload` (a preview scene); return an error message, or "" when it is starting."""
            exe = find_godot()
            if not exe.exists():
                return (f"Godot 4.4 was not found at {exe}. Set SHARC_GODOT_EXE or the hybrid/godot_exe setting.")
            if not ion_token():
                return ("The hybrid view streams the same photorealistic tiles as the preview: "
                        "enter a Cesium ion access token in the Terrain tab first.")
            problems = ensure_project()
            if problems:
                return " ".join(problems)
            self._folder = Path(tempfile.mkdtemp(prefix="sharc_godot_"))
            try:
                scene = godot_scene(payload, self._folder)
            except ValueError as exc:
                return str(exc)
            self._payload = scene
            if needs_import():
                self.status.setText("First start: Godot is scanning the hybrid-view project (once)...")
                self._importer = QProcess(self)
                self._importer.finished.connect(lambda *_: self._launch(exe))
                cmd = import_command(exe)
                self._importer.start(cmd[0], cmd[1:])
            else:
                self._launch(exe)
            return ""

        def _launch(self, exe: Path) -> None:
            if self._importer is not None and needs_import():
                self.status.setText("Godot could not scan the hybrid-view project: "
                                    + bytes(self._importer.readAllStandardError()).decode(errors="replace")[-400:])
                return
            if not self._server.isListening():
                self._server.listen(QHostAddress.LocalHost, 0)
            ratio = self.host.devicePixelRatioF()
            size = (max(1, int(self.host.width() * ratio)), max(1, int(self.host.height() * ratio)))
            args = godot_args(PROJECT_DIR, self._folder / "scene.json", self._server.serverPort(),
                              wid=int(self.host.winId()), size=size, orbit=embedded)
            env = QProcessEnvironment.systemEnvironment()
            env.insert("SHARC_ION_TOKEN", ion_token())
            self._proc = QProcess(self)
            self._proc.setProcessEnvironment(env)
            self._proc.readyReadStandardOutput.connect(self._read_output)
            self._proc.finished.connect(self._finished)
            self._proc.start(str(exe), args)
            self._fit.start()
            n = len(self._payload.get("models", [])) if self._payload else 0
            self.status.setText(f"Starting Godot: {n} engine models, photorealistic tiles from Cesium ion. "
                                "Particles along the beams are a tracer (which UE a beam serves), not a path.")
            if run_js is not None and not embedded:        # embedded: Godot has its own orbit camera
                run_js("window.setCameraSync && setCameraSync(true);")

        # -- camera link
        def _accept(self) -> None:
            self._sock = self._server.nextPendingConnection()
            if self._last_camera:
                self._send(self._last_camera)

        def send_camera(self, payload: str) -> None:
            try:
                msg = json.loads(payload)
            except ValueError:
                return
            msg["type"] = "camera"
            self._last_camera = json.dumps(msg)
            self._send(self._last_camera)

        def send_ui(self, cmd: str, **fields) -> None:
            """A command of the View tab (layers, panels, heat map, base map, Fresnel scale ...)."""
            self._send(json.dumps({"type": "ui", "cmd": cmd, **fields}))

        def _send(self, line: str) -> None:
            if self._sock is not None and self._sock.isValid():
                self._sock.write((line + "\n").encode("ascii", errors="replace"))

        # -- window
        def _fit_child(self) -> None:
            """Size Godot's window to the host (Qt sizes are logical pixels, Windows wants physical ones)."""
            if self._proc is None:
                return
            if not self._child:
                self._child = _child_window(int(self.host.winId()), int(self._proc.processId()))
                if not self._child:
                    return                         # not created yet: the timer tries again
                self._fit.stop()
            ratio = self.host.devicePixelRatioF()
            _move_window(self._child, self.host.width() * ratio, self.host.height() * ratio)

        def resizeEvent(self, event):  # noqa: N802 - Qt API
            super().resizeEvent(event)
            self._fit_child()

        def _read_output(self) -> None:
            text = bytes(self._proc.readAllStandardOutput()).decode(errors="replace").strip()
            for line in text.splitlines():
                if line.startswith("SHARC"):
                    self.status.setText(line)

        def _finished(self, *_) -> None:
            self._fit.stop()
            forget_token()

        def closeEvent(self, event):  # noqa: N802 - Qt API
            self.shutdown()
            super().closeEvent(event)

        def shutdown(self) -> None:
            """Stop Godot, forget the token and delete the scene files (idempotent)."""
            self._fit.stop()
            if run_js is not None and not embedded:
                run_js("window.setCameraSync && setCameraSync(false);")
            self._send(json.dumps({"type": "quit"}))
            if self._proc is not None and self._proc.state() != QProcess.NotRunning:
                if not self._proc.waitForFinished(3000):
                    self._proc.kill()
                    self._proc.waitForFinished(2000)
            forget_token()
            if self._folder is not None:
                shutil.rmtree(self._folder, ignore_errors=True)
                self._folder = None

    return HybridView()


def run_import(exe: Optional[Path] = None, project: Path = PROJECT_DIR, timeout_s: int = 240) -> Tuple[bool, str]:
    """Scan the project once without a window (tools and tests); True when Godot now knows the extension."""
    exe = exe or find_godot()
    out = subprocess.run(import_command(exe, project), capture_output=True, text=True, timeout=timeout_s)
    return (not needs_import(project)), (out.stdout + out.stderr)[-2000:]
