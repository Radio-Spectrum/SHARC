"""Hybrid 3D view: Godot 4 draws the engine scene over the Cesium ion photogrammetry of the CesiumJS preview.

The CesiumJS preview and the Godot 4.4 (Forward+) renderer share one scene contract:
- 3D Tiles for Godot (Apache-2.0, built on cesium-native) streams Google Photorealistic 3D Tiles (ion asset 2275207),
  Cesium World Terrain (asset 1) and Cesium OSM Buildings (asset 96188) using the user's Cesium ion token.
- sharc/gui/godot_view/main.gd draws the full SHARC engine scene on top: terrestrial topologies (MACROCELL, HOTSPOT,
  SINGLE_BS, INDOOR, Macro_countries), space/non-terrestrial topologies (NTN, MSS_DC, MSS_D2D), victim/other systems
  (SINGLE_EARTH_STATION dish/pedestal/labels/lobe, SINGLE_SPACE_STATION satellite/nadir/boresight/footprint volume),
  beam cones, snapshot beams and 3D gain lobes, SNR serving links, per-BS interference paths, first Fresnel zones,
  engine and real-channel ground heat maps styled with HeatStyle, protection contours, site-on-water warnings,
  country borders, graticule and city labels, optional OSM buildings/trees/roads and Natural Earth rivers/lakes,
  snapshot playback, street-level walk mode and click-to-place scenario centre.

Engine output and illustration:
- positions, pointing, beams, gain lobes, gains, interference contributions and heat maps come from the engine;
- particles running along each beam only trace which UE the beam serves, not a propagation path;
- sun, shadows, sky and glow are illustration.

Token: Godot receives the ion token through the SHARC_ION_TOKEN environment variable of its own process, never on the
command line. The extension writes user://cache/ion_session.dat; main.gd and forget_token() delete it on exit.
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
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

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
FRESNEL_MAX_ZONES = 12
HEAT_CMAPS = {"psd": "viridis", "power": "viridis", "inr": "magma", "engine_inr": "magma",
              "sat_gain": "turbo", "sat_psd": "viridis"}
HEAT_ALPHA = 0.85
M_PER_DEG = 111_320.0

TURBO_STOPS = (
    (0.00, 0.19, 0.07, 0.23), (0.07, 0.23, 0.17, 0.45), (0.15, 0.25, 0.39, 0.76), (0.22, 0.18, 0.53, 0.90),
    (0.30, 0.11, 0.73, 0.80), (0.37, 0.20, 0.83, 0.63), (0.45, 0.36, 0.91, 0.44), (0.52, 0.57, 0.96, 0.33),
    (0.60, 0.78, 0.94, 0.20), (0.67, 0.92, 0.85, 0.14), (0.75, 0.98, 0.70, 0.12), (0.82, 0.99, 0.53, 0.13),
    (0.90, 0.87, 0.30, 0.12), (1.00, 0.64, 0.12, 0.11),
)

WORLD_CITIES = (
    ("New York", 40.71, -74.01), ("Los Angeles", 34.05, -118.24), ("Chicago", 41.88, -87.63),
    ("Mexico City", 19.43, -99.13), ("Toronto", 43.65, -79.38), ("Sao Paulo", -23.55, -46.63),
    ("Rio de Janeiro", -22.91, -43.17), ("Brasilia", -15.79, -47.88), ("Buenos Aires", -34.60, -58.38),
    ("Lima", -12.05, -77.04), ("Bogota", 4.71, -74.07), ("Santiago", -33.45, -70.67),
    ("London", 51.51, -0.13), ("Paris", 48.86, 2.35), ("Berlin", 52.52, 13.41), ("Madrid", 40.42, -3.70),
    ("Rome", 41.90, 12.50), ("Moscow", 55.76, 37.62), ("Istanbul", 41.01, 28.98), ("Lisbon", 38.72, -9.14),
    ("Cairo", 30.04, 31.24), ("Lagos", 6.52, 3.38), ("Johannesburg", -26.20, 28.05), ("Nairobi", -1.29, 36.82),
    ("Cape Town", -33.93, 18.42), ("Tokyo", 35.68, 139.69), ("Beijing", 39.90, 116.40),
    ("Shanghai", 31.23, 121.47), ("Mumbai", 19.08, 72.88), ("Delhi", 28.61, 77.21), ("Seoul", 37.57, 126.98),
    ("Singapore", 1.35, 103.82), ("Dubai", 25.20, 55.27), ("Bangkok", 13.76, 100.50),
    ("Jakarta", -6.21, 106.85), ("Tehran", 35.69, 51.39), ("Sydney", -33.87, 151.21),
    ("Melbourne", -37.81, 144.96), ("Auckland", -36.85, 174.76),
)


# ---------------------------------------------------------------------------------------------------------- frames
def geodetic_to_ecef(lat_deg: float, lon_deg: float, alt_m: float) -> np.ndarray:
    """ECEF position [m] of a WGS84 geodetic point (height above the ellipsoid)."""
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    e2 = WGS84_F * (2.0 - WGS84_F)
    n = WGS84_A / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    return np.array([(n + alt_m) * math.cos(lat) * math.cos(lon),
                     (n + alt_m) * math.cos(lat) * math.sin(lon),
                     (n * (1.0 - e2) + alt_m) * math.sin(lat)])


def ecef_to_geodetic(x: float, y: float, z: float) -> Tuple[float, float, float]:
    """WGS84 (lat_deg, lon_deg, alt_m) from ECEF [m] (Bowring iterative inverse)."""
    e2 = WGS84_F * (2.0 - WGS84_F)
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, max(p * (1.0 - e2), 1e-12))
    alt = 0.0
    for _ in range(6):
        sl = math.sin(lat)
        n = WGS84_A / math.sqrt(1.0 - e2 * sl * sl)
        alt = p / max(math.cos(lat), 1e-12) - n if abs(lat) < 1.3 else z / sl - n * (1.0 - e2)
        lat = math.atan2(z, max(p * (1.0 - e2 * n / max(n + alt, 1.0)), 1e-12))
    return math.degrees(lat), math.degrees(lon), alt


def enu_basis(lat_deg: float, lon_deg: float) -> np.ndarray:
    """3x3 matrix whose columns are East, North and Up at (lat, lon), in ECEF.

    Up is the WGS84 ellipsoid normal, as in Cesium's Transforms.eastNorthUpToFixedFrame."""
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    sl, cl, so, co = math.sin(lat), math.cos(lat), math.sin(lon), math.cos(lon)
    return np.array([[-so, -sl * co, cl * co],
                     [co, -sl * so, cl * so],
                     [0.0, cl, sl]])


def lla_to_enu(lat_deg: float, lon_deg: float, alt_m: float, ref_ecef: np.ndarray,
               basis: np.ndarray) -> List[float]:
    """Curved-Earth 3D coordinates [m] of (lat, lon, alt) in the scene's local ENU frame."""
    v = (geodetic_to_ecef(float(lat_deg), float(lon_deg), float(alt_m)) - ref_ecef) @ basis
    return [float(v[0]), float(v[1]), float(v[2])]


def model_axes(az_deg: float, el_deg: float) -> List[List[float]]:
    """Model axes (+X, +Y, +Z) in local ENU for a glTF model turned to azimuth `az_deg` and elevation `el_deg`.

    Same placement as the CesiumJS preview (heading = -azimuth, pitch = elevation; azimuth counter-clockwise from
    East, as the engine): glTF +Z is the boresight, +X its left and +Y up."""
    a, e = math.radians(az_deg), math.radians(el_deg)
    z = np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
    x = np.array([-math.sin(a), math.cos(a), 0.0])
    y = np.cross(z, x)
    return [x.tolist(), y.tolist(), z.tolist()]


def orient_toward_axes(origin_enu: Sequence[float], target_enu: Sequence[float],
                       radial_up: Optional[Sequence[float]] = None) -> List[List[float]]:
    """glTF model basis (+X left, +Y up, +Z boresight) pointing from `origin_enu` toward `target_enu`."""
    d = np.subtract(target_enu, origin_enu).astype(float)
    dn = float(np.linalg.norm(d))
    z = d / dn if dn > 1e-6 else np.array([0.0, 0.0, -1.0])
    up = np.asarray(radial_up if radial_up is not None else [0.0, 0.0, 1.0], dtype=float)
    un = float(np.linalg.norm(up))
    up = up / un if un > 1e-6 else np.array([0.0, 0.0, 1.0])
    up = up - z * float(np.dot(up, z))
    if np.linalg.norm(up) < 1e-6:
        up = np.array([0.0, 1.0, 0.0]) if abs(z[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
        up = up - z * float(np.dot(up, z))
    y = up / float(np.linalg.norm(up))
    x = np.cross(y, z)
    x = x / max(float(np.linalg.norm(x)), 1e-9)
    return [x.tolist(), y.tolist(), z.tolist()]


def site_axes_in_ref(site_lat: float, site_lon: float, az_local_deg: float, el_local_deg: float,
                     ref_basis: np.ndarray) -> List[List[float]]:
    """glTF model basis (+X, +Y, +Z) in the reference ENU frame for a model mounted in `(site_lat, site_lon)`'s ENU."""
    local_cols = np.asarray(model_axes(az_local_deg, el_local_deg), float)   # rows are +X, +Y, +Z in site ENU
    site_b = enu_basis(site_lat, site_lon)                                   # site ENU -> ECEF
    rot = ref_basis.T @ site_b                                               # site ENU -> ref ENU
    return [(rot @ row).tolist() for row in local_cols]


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


def satellite_view(sat_enus: List[List[float]], ground_extent_m: float,
                   fovy_deg: float = 40.0) -> Optional[Dict[str, Any]]:
    """Orbital "satellite view" (CesiumJS frameScene with satellites): look North from the South, pitched 20° down,
    at the middle of the ground-to-satellite segment, far enough that the network and every satellite fit the frame.

    Returns the Godot orbit parameters {target (ENU m), range (m), heading_deg, pitch_deg} or None without satellites."""
    if not sat_enus:
        return None
    sats = np.asarray(sat_enus, dtype=float)
    centre = sats.mean(axis=0)
    target = 0.5 * centre
    radius = max(float(np.max(np.linalg.norm(sats - target, axis=1))), float(np.linalg.norm(target)),
                 float(ground_extent_m))
    rng = 1.25 * radius / math.tan(math.radians(fovy_deg) / 2.0)
    return {"target": target.tolist(), "range": rng, "heading_deg": 0.0, "pitch_deg": 20.0}


def ground_enu(lat_deg: float, lon_deg: float, height_m: float, ref_ecef: np.ndarray,
               ref_basis: np.ndarray) -> List[float]:
    """ENU of a point `height_m` above the scene reference altitude (ground features, not absolute altitudes).

    Ground features used to be placed at a fixed altitude above the ellipsoid; with a reference at 1000 m they sat
    about 1 km under the overlay ground the Godot view lifts onto the terrain."""
    ref_alt = ecef_to_geodetic(float(ref_ecef[0]), float(ref_ecef[1]), float(ref_ecef[2]))[2]
    return lla_to_enu(lat_deg, lon_deg, ref_alt + float(height_m), ref_ecef, ref_basis)


def jet(t: float) -> List[float]:
    """The colour scale of the beam markers in the CesiumJS preview (app.js jetRGB), as 0..1 RGB."""
    t = min(1.0, max(0.0, float(t)))
    return [min(1.0, max(0.0, 1.5 - abs(4.0 * t - c))) for c in (3.0, 2.0, 1.0)]


def turbo(t: float) -> List[float]:
    """Turbo colour scale (app.js turboColor) for satellite footprint rings and volume cones."""
    t = min(1.0, max(0.0, float(t)))
    lo = 0
    for i in range(len(TURBO_STOPS) - 1):
        if TURBO_STOPS[i][0] <= t <= TURBO_STOPS[i + 1][0]:
            lo = i
            break
    hi = min(lo + 1, len(TURBO_STOPS) - 1)
    span = TURBO_STOPS[hi][0] - TURBO_STOPS[lo][0]
    f = (t - TURBO_STOPS[lo][0]) / span if span > 0 else 0.0
    return [TURBO_STOPS[lo][k] + f * (TURBO_STOPS[hi][k] - TURBO_STOPS[lo][k]) for k in (1, 2, 3)]


def hsl_rgb(h: float, s: float = 0.65, l: float = 0.55) -> List[float]:
    """HSL (0..1) to RGB (0..1), matching Cesium.Color.fromHsl for constellation satellites."""
    import colorsys
    r, g, b = colorsys.hls_to_rgb(float(h) % 1.0, float(l), float(s))
    return [float(r), float(g), float(b)]


# ---------------------------------------------------------------------------------------------------------- scene
def imt_part(payload: Dict[str, Any]) -> Dict[str, Any]:
    """The IMT scene of a preview payload (a composite payload keeps it under "imt")."""
    if isinstance(payload, dict) and payload.get("composite"):
        return payload.get("imt") or {}
    return payload if isinstance(payload, dict) else {}


def system_part(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The victim/other-system scene of a composite payload, or None."""
    if isinstance(payload, dict) and payload.get("composite"):
        sys_p = payload.get("system")
        return sys_p if isinstance(sys_p, dict) else None
    return None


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


def first_fresnel_semi_axes_m(dist_m: float, freq_mhz: float) -> Tuple[float, float]:
    """(semi-major, semi-minor) of the first Fresnel zone of a free-space link A-B, both in metres."""
    lam = 299.792458 / float(freq_mhz)
    d = float(dist_m)
    a = 0.5 * (d + 0.5 * lam)
    return a, math.sqrt(a * a - 0.25 * d * d)


def first_fresnel_radius_m(dist_m: float, freq_mhz: float) -> float:
    """Largest radius of the first Fresnel zone (semi-minor axis of first_fresnel_semi_axes_m)."""
    return first_fresnel_semi_axes_m(dist_m, freq_mhz)[1]


def _model(name: str, glb: Optional[str], enu: Sequence[float], az_deg: float = 0.0, el_deg: float = 0.0,
           scale: float = 1.0, basis: Optional[List[List[float]]] = None,
           group: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if glb is None:
        return None
    out: Dict[str, Any] = {
        "name": name, "glb": glb, "enu": [float(v) for v in enu],
        "basis": basis if basis is not None else model_axes(az_deg, el_deg),
        "scale": float(scale),
    }
    if group:
        out["group"] = group
    return out


def build_specs(imt: Dict[str, Any], fresnel: Sequence[Dict[str, Any]],
                system: Optional[Dict[str, Any]] = None,
                engine_result: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The simulation numbers shown on the View panel, all from the engine scene of the preview."""
    stations = imt.get("base_stations") or []
    sites = {(round(float(b["x"]), 1), round(float(b["y"]), 1)) for b in stations if "x" in b and "y" in b}
    ues = imt.get("ue_positions") or []
    links = imt.get("links") or ((imt.get("country") or {}).get("links") or [])
    topo_label = str(imt.get("topology_type", "-")).replace("_", " ").title()
    scenario: List[List[str]] = [["Topology", topo_label]]
    if stations:
        scenario.append(["Base stations", f"{len(stations)} sectors, {len(sites)} sites"])
    elif (imt.get("country") or {}).get("sites"):
        scenario.append(["Country sites", f"{len(imt['country']['sites'])}"])
    if ues:
        scenario.append(["User equipment", f"{len(ues)}"])
    elif (imt.get("country") or {}).get("ue_total"):
        scenario.append(["User equipment", f"{imt['country']['ue_total']}"])
    if imt.get("buildings"):
        scenario.append(["Buildings", f"{len(imt['buildings'])}"])
    if imt.get("anchor_points"):
        scenario.append(["NTN anchors", f"{len(imt['anchor_points'])}"])
    if imt.get("constellation"):
        c = imt["constellation"]
        scenario += [["Satellites", f"{len(c.get('satellites') or [])}"],
                     ["Beams", f"{len(c.get('beams') or [])} ({float(c.get('beam_radius_m', 0)) / 1000:.1f} km)"]]
    if imt.get("bs_height_m") is not None:
        scenario.append(["BS height", f"{float(imt.get('bs_height_m') or 0.0):.0f} m"])
    if imt.get("ue_height_m") is not None:
        scenario.append(["UE height", f"{float(imt.get('ue_height_m') or 0.0):.1f} m"])
    if imt.get("downtilt_deg") is not None:
        scenario.append(["BS downtilt", f"{float(imt.get('downtilt_deg') or 0.0):.1f}°"])
    sections: List[Dict[str, Any]] = []
    if links:
        lk = links[0]
        if lk.get("freq_mhz"):
            scenario += [["Frequency", f"{float(lk['freq_mhz']):.0f} MHz"],
                         ["Bandwidth", f"{float(lk['bandwidth_mhz']):.0f} MHz"],
                         ["BS Tx power", f"{float(lk['tx_power_dbm']):.1f} dBm"]]
    sections.append({"title": "Scenario", "rows": scenario})

    sat_holder = system if (system and system.get("satellite")) else (imt if imt.get("satellite") else None)
    if sat_holder and isinstance(sat_holder.get("satellite"), dict) and "alt_m" in sat_holder["satellite"]:
        sat = sat_holder["satellite"]
        sm = ((sat_holder.get("footprint") or {}).get("summary")) or {}
        srows = [["Altitude", f"{float(sat['alt_m']) / 1000.0:.0f} km"],
                 ["Sub-satellite", f"{float(sat['lat_deg']):.2f}°, {float(sat['lon_deg']):.2f}°"]]
        if sm.get("beamwidth_deg"):
            srows.append(["3 dB beamwidth", f"{float(sm['beamwidth_deg']):.2f}°"])
        if sm.get("peak_gain_dbi") is not None:
            srows.append(["Peak gain", f"{float(sm['peak_gain_dbi']):.1f} dBi"])
        sections.append({"title": "Space station", "rows": srows})

    eng_v = (engine_result or {}).get("victim") or {}
    eng_m = (engine_result or {}).get("model") or {}
    inter = imt.get("interference") or {}
    if eng_v.get("inr_db") is not None:
        vrows = [["I/N (engine snapshot)", f"{float(eng_v['inr_db']):+.1f} dB"]]
        if eng_m.get("channel"):
            vrows.append(["Channel", f"{eng_m.get('channel')} ({str(eng_m.get('link', '')).lower()})"])
        sections.append({"title": f"Victim ({eng_m.get('system', 'system')})", "rows": vrows})
    elif inter.get("inr_db") is not None:
        sections.append({"title": f"Victim: {inter.get('victim_name', 'system')}", "rows": [
            ["Interference PSD", f"{float(inter['psd_dbm_mhz']):.1f} dBm/MHz"],
            ["Noise PSD", f"{float(inter['noise_psd_dbm_mhz']):.1f} dBm/MHz"],
            ["I/N", f"{float(inter['inr_db']):+.1f} dB"]]})
    if links:
        best = max(links, key=lambda k: float(k.get("snr_db", -1e9)))
        sections.append({"title": "Strongest sampled link", "rows": [
            ["Distance", f"{float(best['dist_m']):.0f} m"], ["Path loss", f"{float(best['fspl_db']):.1f} dB"],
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


def _upsample_bilinear(grid: np.ndarray, size: int) -> np.ndarray:
    """Fast 2D bilinear upsampling of an (n, n) array to (size, size) without extra dependencies."""
    n = grid.shape[0]
    if size <= n or n < 2:
        return grid
    coords = np.linspace(0.0, n - 1.0, size)
    i0 = np.clip(np.floor(coords).astype(int), 0, n - 2)
    f = coords - i0
    row_interp = grid[i0, :] * (1.0 - f)[:, None] + grid[i0 + 1, :] * f[:, None]
    return row_interp[:, i0] * (1.0 - f)[None, :] + row_interp[:, i0 + 1] * f[None, :]


def _render_styled_heat_rgba(m: Dict[str, Any], n: int, key: str, style=None) -> Tuple[np.ndarray, float, float, List[str]]:
    """Render one ground heat map with full HeatStyle parity (palette, reverse, range, bands, opacity,
    feathered edges, iso-lines / footprint contours and cyan I/N protection contour)."""
    import matplotlib
    from matplotlib import colormaps
    from core.heat_style import HeatStyle

    st = (style or HeatStyle()).sanitized()
    cmap_name = st.mpl_cmap(key) if key not in ("sat_gain",) or st.palette != "auto" else ("turbo_r" if st.reverse else "turbo")
    cmap = colormaps[cmap_name]
    lo, hi = (float(m["vmin"]), float(m["vmax"])) if st.auto_range else (float(st.vmin), float(st.vmax))
    if hi <= lo:
        hi = lo + 1.0
    span = hi - lo

    raw = np.asarray(m["values"], float).reshape(n, n)               # row 0 = south
    S = min(512, max(n * 5, 128)) if n >= 16 else max(n * 8, 32)
    level = np.flipud(_upsample_bilinear(raw, S))                    # row 0 = north (top of PNG)
    t = np.clip((level - lo) / span, 0.0, 1.0)
    if st.bands >= 2:
        t_col = np.minimum(st.bands - 1, np.floor(t * st.bands)) / (st.bands - 1)
    else:
        t_col = t
    rgba = cmap(t_col)

    alpha = st.opacity * (0.62 + 0.38 * t)
    feather = max(1.0, S * 0.06)
    idx = np.arange(S, dtype=float)
    edge_d = np.minimum(np.minimum(idx[:, None], (S - 1) - idx[:, None]),
                        np.minimum(idx[None, :], (S - 1) - idx[None, :]))
    alpha = alpha * np.clip(edge_d / feather, 0.0, 1.0)
    if m.get("fade_below") is not None:
        alpha = alpha * np.clip((level - float(m["fade_below"])) / max(0.15 * span, 1e-6), 0.0, 1.0)

    right = np.pad(level[:, 1:], ((0, 0), (0, 1)), mode="edge")
    down = np.pad(level[1:, :], ((0, 1), (0, 0)), mode="edge")
    left = np.pad(level[:, :-1], ((0, 0), (1, 0)), mode="edge")
    up = np.pad(level[:-1, :], ((1, 0), (0, 0)), mode="edge")

    levels = m.get("levels")
    if isinstance(levels, list) and levels:
        bold = m.get("bold")
        if bold is not None:
            bval = float(bold)
            b_edge = ((level >= bval) != (right >= bval)) | ((level >= bval) != (down >= bval)) \
                | ((level >= bval) != (left >= bval)) | ((level >= bval) != (up >= bval))
            rgba[b_edge, :3] = 1.0
            alpha[b_edge] = 1.0
        if st.isolines:
            iso = np.zeros_like(level, dtype=bool)
            for lv in levels:
                lval = float(lv)
                if bold is not None and abs(lval - float(bold)) < 1e-6:
                    continue
                iso |= ((level >= lval) != (right >= lval)) | ((level >= lval) != (down >= lval))
            rgba[iso, :3] = rgba[iso, :3] * 0.45 + 0.55
            alpha[iso] = np.maximum(alpha[iso], 0.75)
    elif st.isolines and S >= 32:
        # Trace iso-lines on a lightly smoothed copy: on the raw upsampled grid the many array side-lobe nulls
        # turn every line into a pixel staircase. The colours still come from the unsmoothed field.
        k = max(1, S // 128)
        sm = level
        for _ in range(2):
            pad = np.pad(sm, k, mode="edge")
            sm = sum(pad[k + dy:k + dy + S, k + dx:k + dx + S] for dy in (-k, 0, k) for dx in (-k, 0, k)) / 9.0
        right = np.pad(sm[:, 1:], ((0, 0), (0, 1)), mode="edge")
        down = np.pad(sm[1:, :], ((0, 1), (0, 0)), mode="edge")
        raw_step = max(span / 8.0, 1e-6)
        mag = 10.0 ** math.floor(math.log10(raw_step))
        nice_step = min((k * mag for k in (1.0, 2.0, 5.0, 10.0)), key=lambda v: abs(v - raw_step))
        step = span / st.bands if st.bands >= 2 else nice_step
        origin = lo if st.bands >= 2 else 0.0
        c0 = np.floor((sm - origin) / max(step, 1e-9))
        cr = np.floor((right - origin) / max(step, 1e-9))
        cd = np.floor((down - origin) / max(step, 1e-9))
        iso = (c0 != cr) | (c0 != cd)
        rgba[iso, :3] = rgba[iso, :3] * 0.75 + 0.25
        alpha[iso] = np.minimum(1.0, alpha[iso] + 0.08)
        right = np.pad(level[:, 1:], ((0, 0), (0, 1)), mode="edge")
        down = np.pad(level[1:, :], ((0, 1), (0, 0)), mode="edge")

    if key.endswith("inr") and st.threshold_on:
        thr = float(st.threshold_db)
        t_edge = ((level >= thr) != (right >= thr)) | ((level >= thr) != (down >= thr))
        rgba[t_edge, 0], rgba[t_edge, 1], rgba[t_edge, 2] = 0.0, 229.0 / 255.0, 1.0
        alpha[t_edge] = 1.0

    rgba[..., 3] = np.clip(alpha, 0.0, 1.0)
    if st.bands >= 2:
        stops = [matplotlib.colors.to_hex(cmap((k + 0.5) / max(st.bands, 1))) for k in range(st.bands)]
    else:
        stops = [matplotlib.colors.to_hex(cmap(x)) for x in (0.0, 0.25, 0.5, 0.75, 1.0)]
    return rgba, lo, hi, stops


def heat_layers(heat: Optional[Dict[str, Any]], folder: Path, style=None,
                ref_lat: Optional[float] = None, ref_lon: Optional[float] = None,
                prefix: str = "heat") -> List[Dict[str, Any]]:
    """Ground heat maps as styled transparent PNG textures for the Godot view."""
    if not heat or not heat.get("maps"):
        return []
    import matplotlib.image
    folder.mkdir(parents=True, exist_ok=True)
    n = int(heat["n"])
    south, north = float(heat["south"]), float(heat["north"])
    west, east = float(heat["west"]), float(heat["east"])
    mid_lat = 0.5 * (south + north)
    mid_lon = 0.5 * (west + east)
    r_lat = mid_lat if ref_lat is None else float(ref_lat)
    r_lon = mid_lon if ref_lon is None else float(ref_lon)
    cos_lat = max(math.cos(math.radians(mid_lat)), 0.05)
    half_y = 0.5 * (north - south) * M_PER_DEG
    half_x = 0.5 * (east - west) * M_PER_DEG * cos_lat
    cx_m = (mid_lon - r_lon) * M_PER_DEG * max(math.cos(math.radians(r_lat)), 0.05)
    cy_m = (mid_lat - r_lat) * M_PER_DEG

    model = heat.get("model") or {}
    if model.get("channel"):
        how = f"engine: {model.get('channel')} channel, {str(model.get('link', '')).lower()}"
        if model.get("victim_antenna"):
            how += f", {model['victim_antenna']}"
    else:
        how = f"nominal full power{', ' + str(heat['freq_mhz']) + ' MHz' if heat.get('freq_mhz') else ''}"

    out: List[Dict[str, Any]] = []
    for key, m in heat["maps"].items():
        rgba, lo, hi, stops = _render_styled_heat_rgba(m, n, key, style=style)
        png = folder / f"{prefix}_{key}.png"
        matplotlib.image.imsave(str(png), rgba)
        out.append({
            "key": key, "title": m["title"], "unit": m["unit"], "vmin": lo, "vmax": hi,
            "png": str(png).replace("\\", "/"),
            "half_m": half_y, "size_x_m": 2.0 * half_x, "size_y_m": 2.0 * half_y,
            "cx_m": cx_m, "cy_m": cy_m,
            "west": west, "east": east, "south": south, "north": north, "n": n,
            "values": m["values"], "stops": stops, "how": how,
        })
    return out


def all_heat_layers(payload: Dict[str, Any], folder: Path, ref_lat: float, ref_lon: float,
                    style=None) -> Tuple[List[Dict[str, Any]], int]:
    """Collect every ground map available for `payload` in CesiumJS priority order (`engine_inr`, IMT maps,
    satellite footprint maps), and return `(layers, default_idx)` matching `app.js autoHeat()`."""
    imt = imt_part(payload)
    system = system_part(payload)
    eng = payload.get("engine_result") if isinstance(payload, dict) else None
    layers: List[Dict[str, Any]] = []
    if isinstance(eng, dict) and eng.get("maps"):
        layers.extend(heat_layers(eng, folder, style=style, ref_lat=ref_lat, ref_lon=ref_lon, prefix="heat_eng"))
    imt_heat = imt.get("heat") or ((imt.get("country") or {}).get("heat"))
    if isinstance(imt_heat, dict) and imt_heat.get("maps"):
        layers.extend(heat_layers(imt_heat, folder, style=style, ref_lat=ref_lat, ref_lon=ref_lon, prefix="heat"))
    sat_fp = (system or {}).get("footprint") if system else (imt.get("footprint") if isinstance(imt.get("footprint"), dict) else None)
    if isinstance(sat_fp, dict) and sat_fp.get("maps"):
        layers.extend(heat_layers(sat_fp, folder, style=style, ref_lat=ref_lat, ref_lon=ref_lon, prefix="heat_sat"))

    default_idx = -1
    show_sat = (system or {}).get("show_heat") or imt.get("show_heat")
    for idx, lyr in enumerate(layers):
        if lyr["key"] == "engine_inr":
            default_idx = idx
            break
    if default_idx < 0 and show_sat:
        for idx, lyr in enumerate(layers):
            if lyr["key"] == show_sat:
                default_idx = idx
                break
    return layers, default_idx


def plots_image(result: Optional[Dict[str, Any]], threshold_db: Optional[float], folder: Path) -> Optional[str]:
    """The engine plots (spectrum, interference by base station, I/N against distance) as one wide PNG."""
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
        folder.mkdir(parents=True, exist_ok=True)
        png = folder / "plots.png"
        fig.savefig(str(png), facecolor=fig.get_facecolor())
    except Exception:  # noqa: BLE001 - a plot must never stop the view
        return None
    return str(png).replace("\\", "/")


def ground_topology(imt: Dict[str, Any]) -> Dict[str, Any]:
    """The drawing of the topology on the ground, as in the CesiumJS preview (renderHexSectorScene): hexagonal cell
    outlines and fills, a ring at every base station, the sector wedges. Points are local ENU [m]."""
    hexes = imt.get("hex_centers") or imt.get("anchor_points") or []
    stations = imt.get("base_stations") or []
    if not hexes and not stations:
        return {}
    r = float(imt.get("hex_radius_m") or 0.0)
    h_bs = float(imt.get("bs_height_m") or 0.0)
    arrow = 0.6 * r
    sector_r = max(0.85 * r, arrow)
    hex_pts = [[[float(c["x"]) + r * math.cos(math.radians(30 + 60 * i)),
                 float(c["y"]) + r * math.sin(math.radians(30 + 60 * i)), 0.0]
                for i in range(7)] for c in hexes] if r > 0 else []
    wedges, rings = [], []
    ring_r = max(0.06 * r, 8.0)
    for s in stations:
        if "azimuth_deg" not in s:
            continue
        bx, by = float(s["x"]), float(s["y"])
        sz = float(s.get("z", h_bs))
        az = float(s["azimuth_deg"])
        pts = [[bx, by, sz]]
        for i in range(17):                              # +-30 degrees, 16 segments (app.js sectorWedgePositions)
            a = math.radians(az - 30.0 + 60.0 * i / 16.0)
            pts.append([bx + sector_r * math.cos(a), by + sector_r * math.sin(a), sz])
        wedges.append(pts)
        rings.append([[bx + ring_r * math.cos(2 * math.pi * i / 32),
                       by + ring_r * math.sin(2 * math.pi * i / 32), 0.0]
                      for i in range(33)])
    return {"hex": hex_pts, "wedges": wedges, "rings": rings, "hex_r": r}


def _beam_cone_spec(apex: Sequence[float], az_deg: float, downtilt_deg: float, length_m: float,
                    rgba: Sequence[float], half_angle_deg: float = 12.0,
                    dir_enu: Optional[Sequence[float]] = None) -> Dict[str, Any]:
    """Boresight line and 3D translucent cone (app.js beamConePositions + addBeamCone)."""
    if dir_enu is not None:
        u = np.asarray(dir_enu, float)
        un = float(np.linalg.norm(u))
        u = u / un if un > 1e-9 else np.array([1.0, 0.0, 0.0])
    else:
        az, dt = math.radians(az_deg), math.radians(downtilt_deg)
        u = np.array([math.cos(dt) * math.cos(az), math.cos(dt) * math.sin(az), -math.sin(dt)])
    a = np.asarray(apex, float)
    end = a + float(length_m) * u
    base_r = float(length_m) * math.tan(math.radians(max(1.0, min(75.0, half_angle_deg))))
    return {"a": a.tolist(), "b": end.tolist(), "base_r": base_r, "rgba": [float(c) for c in rgba]}


def link_cards(imt: Dict[str, Any], ref_ecef: Optional[np.ndarray] = None,
               ref_basis: Optional[np.ndarray] = None) -> List[Dict[str, Any]]:
    """Every sampled link with its 3D endpoints, SNR colour and link-budget card rows."""
    raw_links = imt.get("links") or ((imt.get("country") or {}).get("links") or [])
    cards = []
    for lk in raw_links:
        try:
            if "bs_xyz" in lk and "ue_xyz" in lk:
                a_pt = [float(v) for v in lk["bs_xyz"]]
                b_pt = [float(v) for v in lk["ue_xyz"]]
            elif "bs_lla" in lk and "ue_lla" in lk and ref_ecef is not None and ref_basis is not None:
                a_pt = lla_to_enu(lk["bs_lla"][0], lk["bs_lla"][1], lk["bs_lla"][2], ref_ecef, ref_basis)
                b_pt = lla_to_enu(lk["ue_lla"][0], lk["ue_lla"][1], lk["ue_lla"][2], ref_ecef, ref_basis)
            else:
                continue
            snr = float(lk["snr_db"])
            rgba = jet((snr + 10.0) / 50.0) + [0.92]
            cards.append({
                "name": f"BS {lk['bs']} to UE {lk['ue']}",
                "bs": int(lk["bs"]), "ue": int(lk["ue"]),
                "a": a_pt, "b": b_pt, "snr_db": snr, "rgba": rgba,
                "rows": [
                    ["Distance", f"{float(lk['dist_m']):.0f} m"],
                    ["Free-space loss", f"{float(lk['fspl_db']):.1f} dB"],
                    ["BS gain toward UE", f"{float(lk['g_tx_dbi']):.1f} dBi"],
                    ["UE gain", f"{float(lk['g_rx_dbi']):.1f} dBi"],
                    ["Received power", f"{float(lk['rx_power_dbm']):.1f} dBm"],
                    ["SNR", f"{snr:.1f} dB"],
                ],
            })
        except (KeyError, TypeError, ValueError):
            continue
    return cards


def contribution_bars(imt: Dict[str, Any], top: int = 8,
                      engine_result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Share of each base station in the interference at the victim, from the engine."""
    eng_contrib = ((engine_result or {}).get("plots") or {}).get("contrib")
    if eng_contrib:
        vals = np.asarray([float(r["i_dbm"]) for r in eng_contrib], float)
        lin = 10.0 ** (vals / 10.0)
        share = 100.0 * lin / max(float(lin.sum()), 1e-30)
        order = np.argsort(-share)[:top]
        inr = ((engine_result or {}).get("victim") or {}).get("inr_db")
        return {
            "title": "Interference by base station (engine)",
            "rows": [[f"BS {int(eng_contrib[i]['bs'])}", float(share[i]), float(vals[i])] for i in order],
            "inr_db": inr,
        }
    inter = imt.get("interference") or {}
    contrib = inter.get("contrib")
    if not contrib:
        return {}
    c = np.asarray(contrib, float)
    lin = 10.0 ** (c / 10.0)
    share = 100.0 * lin / max(float(lin.sum()), 1e-30)
    order = np.argsort(-share)[:top]
    return {"title": "Interference by base station",
            "rows": [[f"BS {int(i)}", float(share[i]), float(c[i])] for i in order],
            "total_psd_dbm_mhz": inter.get("psd_dbm_mhz"), "inr_db": inter.get("inr_db")}


def _resolve_reference(imt: Dict[str, Any], system: Optional[Dict[str, Any]]) -> Optional[Dict[str, float]]:
    """Reference geodetic origin for the scene: local IMT reference, country BS centroid, victim station, or nadir."""
    for holder in (imt, system or {}):
        ref = holder.get("reference")
        if isinstance(ref, dict) and "lat_deg" in ref and "lon_deg" in ref:
            return {"lat_deg": float(ref["lat_deg"]), "lon_deg": float(ref["lon_deg"]),
                    "alt_m": float(ref.get("alt_m") or 0.0)}
    for holder in (imt, system or {}):
        cent = holder.get("bs_centroid")
        if isinstance(cent, dict) and "lat_deg" in cent and "lon_deg" in cent:
            return {"lat_deg": float(cent["lat_deg"]), "lon_deg": float(cent["lon_deg"]), "alt_m": 0.0}
        c_sites = ((holder.get("country") or {}).get("sites")) or holder.get("country_bs") or []
        if c_sites:
            return {"lat_deg": float(np.mean([s["lat_deg"] for s in c_sites])),
                    "lon_deg": float(np.mean([s["lon_deg"] for s in c_sites])), "alt_m": 0.0}
        es = holder.get("earth_station")
        if isinstance(es, dict) and "lat_deg" in es and "lon_deg" in es:
            return {"lat_deg": float(es["lat_deg"]), "lon_deg": float(es["lon_deg"]),
                    "alt_m": float(es.get("alt_m") or 0.0)}
        sat = holder.get("satellite")
        if isinstance(sat, dict) and "lat_deg" in sat and "lon_deg" in sat:
            return {"lat_deg": float(sat["lat_deg"]), "lon_deg": float(sat["lon_deg"]), "alt_m": 0.0}
    return None


def _has_drawable_geometry(imt: Dict[str, Any], system: Optional[Dict[str, Any]]) -> bool:
    keys = ("base_stations", "station", "satellite", "constellation", "buildings",
            "anchor_points", "devices", "country", "country_bs")
    for part in (imt, system):
        if isinstance(part, dict) and any(bool(part.get(k)) for k in keys):
            return True
    return False


def _build_earth_station_block(part: Dict[str, Any], files: _GlbFiles, ref_ecef: np.ndarray,
                               ref_basis: np.ndarray, scene_ref: Dict[str, float]) -> Dict[str, Any]:
    """Earth-station pedestal, dish reflector, mast, reception ring, pointing cone, 3D gain lobe and role labels."""
    part_ref = part.get("reference") or scene_ref
    off = lla_to_enu(part_ref["lat_deg"], part_ref["lon_deg"], part_ref.get("alt_m") or 0.0, ref_ecef, ref_basis)
    s = part["station"]
    sx, sy, sz = float(s["x"]) + off[0], float(s["y"]) + off[1], float(s.get("z", part.get("bs_height_m") or 15.0)) + off[2]
    gnd_z = off[2]
    az = float(part.get("antenna_azimuth_deg") or 0.0)
    el = float(part.get("antenna_elevation_deg") or 0.0)
    cov_r = max(50.0, (sz - gnd_z) * 3.0)
    es_models: List[Dict[str, Any]] = []
    esm = (part.get("models") or {}).get("es")
    if esm:
        m1 = _model("Earth-station pedestal", files.path(esm["pedestal"]["uri"]), (sx, sy, gnd_z), az, 0.0, group="lyr_victim")
        m2 = _model(f"Reflector {esm['reflector']['diameter_m']} m", files.path(esm["reflector"]["uri"]),
                    (sx, sy, gnd_z + float(esm["hinge_m"])), az, el, group="lyr_victim")
        es_models.extend([m for m in (m1, m2) if m is not None])
    else:
        fb = _model("Earth station", files.path("/models/earth_station.glb"), (sx, sy, gnd_z), az, el, group="lyr_victim")
        if fb is not None:
            es_models.append(fb)
    lobe_m = None
    if part.get("lobe"):
        lobe_m = _model("Earth station antenna lobe", files.path(part["lobe"]["uri"]),
                        (sx, sy, sz), az, el, cov_r * 1.3, group="lyr_lobes")
    ring = [[sx + cov_r * math.cos(2.0 * math.pi * i / 36), sy + cov_r * math.sin(2.0 * math.pi * i / 36), gnd_z]
            for i in range(37)]
    role = ((part.get("roles") or {}).get("system")) or ""
    labels = [{"text": "ES", "enu": [sx, sy, sz + 4.0], "rgba": [0.0, 0.898, 1.0, 1.0]}]
    if role:
        r_col = [1.0, 0.439, 0.263, 1.0] if role == "interferer" else [0.0, 0.898, 1.0, 1.0]
        labels.append({"text": f"{role.upper()}  ·  earth station", "enu": [sx, sy, sz + 12.0], "rgba": r_col})
    cone = _beam_cone_spec((sx, sy, sz), az, -el, cov_r * 1.5, [0.302, 0.816, 0.882, 0.8], half_angle_deg=10.0)
    return {
        "kind": "earth_station",
        "victim_enu": [sx, sy, sz],
        "mast": [[sx, sy, gnd_z], [sx, sy, sz]],
        "marker": {"enu": [sx, sy, sz], "rgba": [0.0, 0.898, 1.0, 1.0], "radius_m": max(2.2, cov_r * 0.03)},
        "ring": ring,
        "cone": cone,
        "models": es_models,
        "lobe": lobe_m,
        "labels": labels,
    }


def _build_space_station_block(part: Dict[str, Any], files: _GlbFiles, ref_ecef: np.ndarray,
                               ref_basis: np.ndarray, is_macro_countries: bool = False) -> Dict[str, Any]:
    """Single space station: satellite model, nadir line, ES link, boresight, 3D footprint shells and lobe."""
    sat = part["satellite"]
    sat_enu = lla_to_enu(sat["lat_deg"], sat["lon_deg"], sat["alt_m"], ref_ecef, ref_basis)
    nadir_enu = ground_enu(sat["lat_deg"], sat["lon_deg"], 0.0, ref_ecef, ref_basis)
    fp = part.get("footprint") if isinstance(part.get("footprint"), dict) else None
    pointing = (fp or {}).get("pointing")
    aim_enu = (ground_enu(pointing["target_lat_deg"], pointing["target_lon_deg"], 0.0, ref_ecef, ref_basis)
               if pointing else nadir_enu)
    radial_up = np.subtract(sat_enu, nadir_enu)
    sat_basis = orient_toward_axes(sat_enu, aim_enu, radial_up=radial_up)
    sat_dist = max(float(np.linalg.norm(sat_enu)), 20_000.0)
    sat_scale = max(120.0, min(sat_dist * 0.02, 250_000.0))
    sat_model = _model("Satellite model", files.path("/models/satellite.glb"), sat_enu,
                       scale=sat_scale, basis=sat_basis, group="lyr_sat")
    lobe_m = None
    if part.get("lobe"):
        lobe_scale = float(np.linalg.norm(np.subtract(aim_enu, sat_enu))) if pointing else max(float(sat["alt_m"]), 20_000.0)
        lobe_m = _model("Satellite antenna lobe", files.path(part["lobe"]["uri"]), sat_enu,
                        scale=lobe_scale, basis=sat_basis, group="lyr_lobes")

    role = ((part.get("roles") or {}).get("system")) or ""
    labels = [
        {"text": f"SAT  alt {float(sat['alt_m']) / 1000.0:.0f} km\nsub-sat {float(sat['lat_deg']):.2f}°, {float(sat['lon_deg']):.2f}°",
         "enu": sat_enu, "rgba": [1.0, 0.09, 0.267, 1.0]},
        {"text": f"nadir {float(sat['lat_deg']):.2f}°, {float(sat['lon_deg']):.2f}°",
         "enu": nadir_enu, "rgba": [1.0, 0.09, 0.267, 0.95], "offset_y": -26},
    ]
    if role:
        r_col = [1.0, 0.439, 0.263, 1.0] if role == "interferer" else [0.0, 0.898, 1.0, 1.0]
        labels.append({"text": f"{role.upper()}  ·  satellite", "enu": sat_enu, "rgba": r_col, "offset_y": 44})

    es_link = None
    es = part.get("earth_station")
    if isinstance(es, dict) and not is_macro_countries:
        es_enu = lla_to_enu(es["lat_deg"], es["lon_deg"], es.get("alt_m") or 0.0, ref_ecef, ref_basis)
        es_link = {"es_enu": es_enu, "a": sat_enu, "b": es_enu}
        labels.append({"text": "ES", "enu": es_enu, "rgba": [0.0, 0.898, 1.0, 1.0]})

    # Footprint rings & translucent 3D volume cones (-20 .. -1 dB from engine gain grid, or -3 dB boundary)
    boundary = part.get("footprint_boundary") if isinstance(part.get("footprint_boundary"), list) else (
        part.get("footprint") if isinstance(part.get("footprint"), list) else [])
    rings_dict = (fp or {}).get("rings") if fp and isinstance((fp or {}).get("rings"), dict) and "-3" in fp["rings"] else None
    levels_db = sorted(rings_dict.keys(), key=lambda k: float(k)) if rings_dict else ["-3"]
    shells = []
    for k in levels_db:
        raw_ring = rings_dict[k] if rings_dict else boundary
        if not raw_ring or len(raw_ring) < 3:
            continue
        if rings_dict:
            t = 0.12 + 0.83 * max(0.0, min(1.0, 1.0 + float(k) / 20.0))
            rgb = turbo(t)
        else:
            rgb = [0.878, 0.251, 0.984]
        pts = [ground_enu(p["lat_deg"], p["lon_deg"], 0.0, ref_ecef, ref_basis) for p in raw_ring]
        pts.append(pts[0])
        shells.append({"level_db": k, "main": k == "-3", "rgb": rgb, "ring": pts,
                       "fill_alpha": 0.20 if rings_dict else 0.12,
                       "cone_alpha": 0.045 if rings_dict else 0.06})

    boresight = {"a": sat_enu, "b": aim_enu} if pointing else None
    centroid_line = None
    if isinstance(part.get("bs_centroid"), dict):
        c_enu = ground_enu(part["bs_centroid"]["lat_deg"], part["bs_centroid"]["lon_deg"], 0.0, ref_ecef, ref_basis)
        n_bs = len(part.get("country_bs") or ((part.get("country") or {}).get("sites") or []))
        centroid_line = {"a": sat_enu, "b": c_enu, "label": f"boresight target: centroid of {n_bs} BS"}

    return {
        "kind": "space_station",
        "victim_enu": sat_enu,
        "sat_enu": sat_enu,
        "nadir_enu": nadir_enu,
        "aim_enu": aim_enu,
        "sat_radius_m": max(80.0, sat_dist * 0.008),
        "models": [m for m in (sat_model,) if m is not None],
        "lobe": lobe_m,
        "es_link": es_link,
        "boresight": boresight,
        "centroid": centroid_line,
        "shells": shells,
        "labels": labels,
    }


def _build_constellation_block(part: Dict[str, Any], files: _GlbFiles, ref_ecef: np.ndarray,
                               ref_basis: np.ndarray) -> Optional[Dict[str, Any]]:
    c = part.get("constellation")
    if not isinstance(c, dict):
        return None
    sat_glb = files.path("/models/satellite.glb")
    sats_out, models_out, beams_out, ues_out, links_out, labels_out = [], [], [], [], [], []
    sat_enus: List[List[float]] = []
    for k, s in enumerate(c.get("satellites") or []):
        rgb = hsl_rgb((k * 0.618033988) % 1.0, 0.65, 0.55)
        pos = lla_to_enu(s["lat_deg"], s["lon_deg"], s["alt_m"], ref_ecef, ref_basis)
        nadir = ground_enu(s["lat_deg"], s["lon_deg"], 0.0, ref_ecef, ref_basis)
        sat_enus.append(pos)
        dist = max(float(np.linalg.norm(pos)), 20_000.0)
        m = _model(f"Constellation SAT {k + 1}", sat_glb, pos, scale=max(100.0, min(dist * 0.015, 180_000.0)),
                   basis=orient_toward_axes(pos, nadir), group="lyr_sat")
        if m is not None:
            models_out.append(m)
        sats_out.append({"sat": k, "enu": pos, "rgba": rgb + [1.0], "radius_m": max(60.0, dist * 0.006),
                         "alt_km": round(float(s["alt_m"]) / 1000.0, 1), "beams": int(s.get("beams", 0))})
        labels_out.append({"text": f"SAT {k + 1} · {s.get('beams', 0)} beams", "enu": pos, "rgba": rgb + [1.0]})

    br = float(c.get("beam_radius_m") or 25_000.0)
    for b in c.get("beams") or []:
        k = int(b.get("sat", 0))
        rgb = hsl_rgb((k * 0.618033988) % 1.0, 0.65, 0.55)
        b_lat, b_lon = float(b["lat_deg"]), float(b["lon_deg"])
        site_b = enu_basis(b_lat, b_lon)
        ctr_ecef = geodetic_to_ecef(b_lat, b_lon, 0.0)
        ring = []
        for i in range(25):
            ang = 2.0 * math.pi * i / 24.0
            pt_ecef = ctr_ecef + br * (math.cos(ang) * site_b[:, 0] + math.sin(ang) * site_b[:, 1])
            enu = (pt_ecef - ref_ecef) @ ref_basis
            ring.append([float(enu[0]), float(enu[1]), float(enu[2])])
        beams_out.append({"sat": k, "rgb": rgb, "ring": ring})

    for u in c.get("ues") or []:
        ues_out.append(ground_enu(u["lat_deg"], u["lon_deg"], 1.5, ref_ecef, ref_basis))

    for lk in c.get("links") or []:
        k = int(lk.get("sat", 0))
        if 0 <= k < len(sat_enus):
            rgb = hsl_rgb((k * 0.618033988) % 1.0, 0.65, 0.55)
            u_pos = ground_enu(lk["ue_lat_deg"], lk["ue_lon_deg"], 1.5, ref_ecef, ref_basis)
            links_out.append({"sat": k, "a": u_pos, "b": sat_enus[k], "rgba": rgb + [0.6]})

    return {"models": models_out, "satellites": sats_out, "beams": beams_out,
            "ues": ues_out, "links": links_out, "labels": labels_out, "beam_radius_m": br}


def _build_country_block(part: Dict[str, Any], files: _GlbFiles, ref_ecef: np.ndarray,
                         ref_basis: np.ndarray) -> Optional[Dict[str, Any]]:
    c = part.get("country")
    raw_bs = part.get("country_bs") or []
    if not isinstance(c, dict) and not raw_bs:
        return None
    if not isinstance(c, dict):
        pts = [lla_to_enu(b["lat_deg"], b["lon_deg"], float(b.get("ground_m") or 0.0) + 25.0, ref_ecef, ref_basis)
               for b in raw_bs]
        return {"sites": pts, "cells": [], "wedges": [], "cones": [], "ues": [], "models": [], "cell_r": 1000.0}

    sites = c.get("sites") or []
    R = max(float(c.get("cell_radius_m") or 1000.0), 200.0)
    detailed = len(sites) <= 300
    tower_glb = files.path("/models/tower.glb") if detailed else None
    lobe_glb = files.path(c["lobe"]["uri"]) if (detailed and c.get("lobe")) else None
    site_pts, cells, wedges, cones, models_out = [], [], [], [], []
    for s in sites:
        la, lo = float(s["lat_deg"]), float(s["lon_deg"])
        h = max(float(s.get("height_m") or 20.0), 5.0)
        az = float(s.get("azimuth_deg") or 0.0)
        dt = float(s.get("downtilt_deg") or 0.0)
        sb = enu_basis(la, lo)
        g_ecef = geodetic_to_ecef(la, lo, 0.0)
        top_ecef = g_ecef + h * sb[:, 2]
        g_enu = ((g_ecef - ref_ecef) @ ref_basis).tolist()
        top_enu = ((top_ecef - ref_ecef) @ ref_basis).tolist()
        site_pts.append(top_enu)
        cell_ring = []
        for i in range(25):
            ang = 2.0 * math.pi * i / 24.0
            p = ((g_ecef + R * (math.cos(ang) * sb[:, 0] + math.sin(ang) * sb[:, 1]) - ref_ecef) @ ref_basis).tolist()
            cell_ring.append(p)
        cells.append(cell_ring)
        wedge = [top_enu]
        for i in range(13):
            ang = math.radians(az - 30.0 + 60.0 * i / 12.0)
            p = ((top_ecef + 0.9 * R * (math.cos(ang) * sb[:, 0] + math.sin(ang) * sb[:, 1]) - ref_ecef) @ ref_basis).tolist()
            wedge.append(p)
        wedges.append(wedge)
        if detailed:
            a_r, d_r = math.radians(az), math.radians(dt)
            u_site = math.cos(d_r) * (math.cos(a_r) * sb[:, 0] + math.sin(a_r) * sb[:, 1]) - math.sin(d_r) * sb[:, 2]
            u_ref = (ref_basis.T @ u_site).tolist()
            cones.append(_beam_cone_spec(top_enu, az, dt, R * 0.6, [1.0, 0.835, 0.31, 0.75], dir_enu=u_ref))
            if tower_glb:
                tm = _model("Country BS tower", tower_glb, g_enu, scale=max(1.0, h / 30.0),
                            basis=site_axes_in_ref(la, lo, az, 0.0, ref_basis), group="lyr_bs")
                if tm:
                    models_out.append(tm)
            if lobe_glb:
                lm = _model("Gain lobe (country BS)", lobe_glb, top_enu, scale=R * 0.9,
                            basis=site_axes_in_ref(la, lo, az, 0.0, ref_basis), group="lyr_lobes")
                if lm:
                    models_out.append(lm)

    ues = [ground_enu(u["lat_deg"], u["lon_deg"], 1.5, ref_ecef, ref_basis) for u in (c.get("ues") or [])]
    return {"sites": site_pts, "cells": cells, "wedges": wedges, "cones": cones,
            "ues": ues, "models": models_out, "cell_r": R}


def _build_interf_overlay(imt: Dict[str, Any], engine_result: Optional[Dict[str, Any]],
                          victim_enu: Optional[List[float]]) -> Optional[Dict[str, Any]]:
    """Per-BS coloured interference paths to the victim and BS highlight markers (`app.js setInterf`)."""
    stations = imt.get("base_stations") or []
    if not stations or victim_enu is None:
        return None
    h_bs = float(imt.get("bs_height_m") or 25.0)
    bs_pts = [[float(s["x"]), float(s["y"]), float(s.get("z", h_bs))] for s in stations]

    eng_contrib = ((engine_result or {}).get("plots") or {}).get("contrib")
    values: Optional[List[Optional[float]]] = None
    unit = "dBm/MHz"
    title = "BS contribution to the victim interference"
    if eng_contrib:
        by_bs = {int(r["bs"]): float(r["i_dbm"]) for r in eng_contrib if "bs" in r and "i_dbm" in r}
        if by_bs:
            values = [by_bs.get(i) for i in range(len(stations))]
            unit = "dBm"
            title = "BS interference at victim (engine)"
    if values is None:
        inter = imt.get("interference") or {}
        raw = inter.get("contrib")
        if isinstance(raw, list) and len(raw) == len(stations):
            values = [float(v) for v in raw]
    if not values:
        return None
    finite = [v for v in values if v is not None and math.isfinite(v)]
    if not finite:
        return None
    cmin, cmax = min(finite), max(finite)
    flat = (cmax - cmin) < 0.5
    span = max(cmax - cmin, 1.0)
    paths = []
    for i, pos in enumerate(bs_pts):
        val = values[i]
        if val is None or not math.isfinite(val):
            continue
        t = 0.5 if flat else (val - cmin) / span
        rgb = jet(t)
        paths.append({"bs": i, "a": pos, "b": victim_enu, "val": round(val, 2), "rgba": rgb + [0.78]})
    stops = [f"#{int(round(r * 255)):02x}{int(round(g * 255)):02x}{int(round(b * 255)):02x}"
             for r, g, b in (jet(x) for x in (0.0, 0.25, 0.5, 0.75, 1.0))]
    return {"title": title, "unit": unit, "vmin": round(cmin, 1), "vmax": round(cmax, 1),
            "stops": stops, "paths": paths}


def _build_borders(borders_raw: Sequence[Dict[str, Any]], ref_ecef: np.ndarray, ref_basis: np.ndarray,
                   ref_lat: float, ref_lon: float, max_deg: float = 35.0) -> List[Dict[str, Any]]:
    out = []
    for b in borders_raw or []:
        lats, lons = b.get("lat_deg") or [], b.get("lon_deg") or []
        if len(lats) < 2:
            continue
        sel = bool(b.get("selected"))
        if not sel and (min(abs(la - ref_lat) for la in lats[::max(1, len(lats) // 8)]) > max_deg
                        or min(abs(lo - ref_lon) for lo in lons[::max(1, len(lons) // 8)]) > max_deg):
            continue
        step = 1 if sel or len(lats) <= 120 else max(1, len(lats) // 120)
        pts = [ground_enu(lats[i], lons[i], 15.0, ref_ecef, ref_basis) for i in range(0, len(lats), step)]
        if pts[-1] != ground_enu(lats[-1], lons[-1], 15.0, ref_ecef, ref_basis):
            pts.append(ground_enu(lats[-1], lons[-1], 15.0, ref_ecef, ref_basis))
        out.append({"selected": sel, "pts": pts})
    return out


def _build_graticule_and_cities(ref_ecef: np.ndarray, ref_basis: np.ndarray) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    lines = []
    for lat in range(-60, 61, 30):
        pts = [ground_enu(lat, lon, 100.0, ref_ecef, ref_basis) for lon in range(-180, 181, 5)]
        lines.append({"major": lat == 0, "pts": pts})
    for lon in range(-180, 180, 30):
        pts = [ground_enu(lat, lon, 100.0, ref_ecef, ref_basis) for lat in range(-85, 86, 5)]
        lines.append({"major": lon == 0, "pts": pts})
    cities = [{"name": name, "enu": ground_enu(la, lo, 50.0, ref_ecef, ref_basis)}
              for name, la, lo in WORLD_CITIES]
    return lines, cities


def contour_to_enu(contour: Optional[Dict[str, Any]], ref_ecef: np.ndarray,
                   ref_basis: np.ndarray) -> Optional[Dict[str, Any]]:
    """Convert a `core.contour_scene.payload` dict into ENU coordinates of the active Godot scene."""
    if not isinstance(contour, dict) or not contour.get("station"):
        return None
    curves = []
    for i, c in enumerate(contour.get("curves") or []):
        pts = [ground_enu(p[1], p[0], 6.0, ref_ecef, ref_basis) for p in (c.get("points") or [])]
        if len(pts) >= 2:
            curves.append({"label": c.get("label", ""), "color": c.get("color", "#00e5ff"),
                           "fill": i == 0 and len(pts) > 3, "pts": pts})
    ray_ends = [ground_enu(p[1], p[0], 6.0, ref_ecef, ref_basis) for p in (contour.get("ray_ends") or [])]
    violated = [{"enu": ground_enu(v["lat"], v["lon"], 10.0, ref_ecef, ref_basis),
                 "color": v.get("color", "#ff5252"), "off_axis_deg": v.get("off_axis_deg", 0)}
                for v in (contour.get("violated") or [])]
    st = contour["station"]
    st_enu = ground_enu(st["lat"], st["lon"], 10.0, ref_ecef, ref_basis)
    all_pts = [p for c in curves for p in c["pts"]] + [st_enu]
    radius = max([float(np.linalg.norm(np.subtract(p, st_enu))) for p in all_pts] + [500.0])
    return {"station": {"name": st.get("name", "Station"), "enu": st_enu},
            "curves": curves, "ray_ends": ray_ends, "violated": violated, "radius_m": radius}


def water_to_enu(warning: Optional[Dict[str, Any]], ref_ecef: np.ndarray,
                 ref_basis: np.ndarray) -> List[Dict[str, Any]]:
    if not isinstance(warning, dict):
        return []
    return [{"index": int(s.get("index", i)),
             "enu": ground_enu(s["lat"], s["lon"], 30.0, ref_ecef, ref_basis)}
            for i, s in enumerate(warning.get("sites") or [])]


def _build_osm_and_hydro(terrain_cfg: Optional[Dict[str, Any]], ref_lat: float, ref_lon: float,
                         extent_m: float, ref_ecef: np.ndarray, ref_basis: np.ndarray) -> Dict[str, Any]:
    """Cached OpenStreetMap buildings, trees and roads plus cached Natural Earth rivers and lakes around `ref`."""
    out: Dict[str, Any] = {"buildings": [], "trees": [], "roads": [], "rivers": [], "lakes": []}
    if not isinstance(terrain_cfg, dict):
        return out
    want_bld = bool(terrain_cfg.get("buildings"))
    want_trees = bool(terrain_cfg.get("trees"))
    want_roads = bool(terrain_cfg.get("clean"))
    want_hydro = bool(terrain_cfg.get("hydro"))
    if not (want_bld or want_trees or want_roads or want_hydro):
        return out

    cos_l = max(math.cos(math.radians(ref_lat)), 0.05)
    half_deg = min(0.025, max(0.004, (extent_m * 1.1) / M_PER_DEG))
    w, e = ref_lon - half_deg / cos_l, ref_lon + half_deg / cos_l
    s, n = ref_lat - half_deg, ref_lat + half_deg

    if want_bld or want_trees or want_roads:
        try:
            from core import buildings_service, terrain_service
            if buildings_service._cache is None:
                buildings_service.set_cache_dir(terrain_service.cache_root() / "buildings")
            gj = buildings_service.query(w, s, e, n, want_trees=want_trees,
                                         tree_limit=int(terrain_cfg.get("trees_max") or 1500),
                                         want_roads=want_roads)
            if want_bld:
                min_h = float(terrain_cfg.get("buildings_min_height") or 0.0)
                bmax = min(int(terrain_cfg.get("buildings_max") or 1500), 1500)
                feats = [f for f in (gj.get("features") or []) if float(f.get("h", 0)) >= min_h][:bmax]
                for f in feats:
                    ring = [ground_enu(pt[1], pt[0], 0.0, ref_ecef, ref_basis) for pt in (f.get("ring") or [])]
                    if len(ring) >= 3:
                        out["buildings"].append({"id": int(f.get("id", 0)), "h": float(f.get("h", 8.0)),
                                                 "clean": want_roads, "ring": ring})
            if want_trees:
                for tr in (gj.get("trees") or [])[:1500]:
                    pos = ground_enu(tr[1], tr[0], 0.0, ref_ecef, ref_basis)
                    out["trees"].append([pos[0], pos[1], pos[2], max(3.0, float(tr[2] or 8.0))])
            if want_roads:
                for rw, rpts in (gj.get("roads") or [])[:1500]:
                    pts = [ground_enu(pt[1], pt[0], 0.35, ref_ecef, ref_basis) for pt in rpts]
                    if len(pts) >= 2:
                        out["roads"].append({"w": float(rw), "pts": pts})
        except Exception:  # noqa: BLE001 - optional map decoration
            pass

    if want_hydro:
        try:
            from core import hydro_service, terrain_service
            hdir = terrain_service.cache_root() / "hydro"
            if hydro_service._cache is None:
                hydro_service.set_cache_dir(hdir)
            # Only query synchronously when the cached GeoPackage files already sit on disk (never block on HTTP).
            cached = any((hdir / f"{name}.gpkg").is_file() for name in hydro_service.LAYERS.values()) \
                or bool(hydro_service._data)
            if cached:
                hw = max(0.15, half_deg * 4.0)
                hgj = hydro_service.query(ref_lon - hw / cos_l, ref_lat - hw, ref_lon + hw / cos_l, ref_lat + hw)
                for feat in hgj.get("features") or []:
                    g = feat.get("geometry") or {}
                    gtype, coords = g.get("type"), g.get("coordinates") or []
                    lines = [coords] if gtype == "LineString" else (coords if gtype == "MultiLineString" else [])
                    for ln in lines:
                        pts = [ground_enu(c[1], c[0], 0.8, ref_ecef, ref_basis) for c in ln]
                        if len(pts) >= 2:
                            out["rivers"].append(pts)
                    polys = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
                    for poly in polys:
                        if poly and len(poly[0]) >= 3:
                            pts = [ground_enu(c[1], c[0], 0.6, ref_ecef, ref_basis) for c in poly[0]]
                            out["lakes"].append(pts)
        except Exception:  # noqa: BLE001
            pass
    return out


def godot_scene(payload: Dict[str, Any], folder: Path, style=None) -> Dict[str, Any]:
    """Write the scene file of main.gd (and the GLB and PNG files it names) for any SHARC preview payload."""
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError(str((payload or {}).get("error") or "Invalid preview scene."))
    imt = imt_part(payload)
    system = system_part(payload)
    ref = _resolve_reference(imt, system)
    if not ref or not _has_drawable_geometry(imt, system):
        raise ValueError("The preview scene has no stations, satellite or topology to draw.")

    folder.mkdir(parents=True, exist_ok=True)
    lat, lon, alt = float(ref["lat_deg"]), float(ref["lon_deg"]), float(ref.get("alt_m") or 0.0)
    ref_ecef = geodetic_to_ecef(lat, lon, alt)
    ref_basis = enu_basis(lat, lon)                          # columns East, North, Up in ECEF
    stations = imt.get("base_stations") or []
    radius = float(imt.get("hex_radius_m") or 50.0)
    files = _GlbFiles(folder)
    models: List[Optional[Dict[str, Any]]] = []
    segments: List[Dict[str, Any]] = []
    points: List[Dict[str, Any]] = []
    cones: List[Dict[str, Any]] = []
    buildings_out: List[Dict[str, Any]] = []
    ntn_block: Optional[Dict[str, Any]] = None
    d2d_block: Optional[Dict[str, Any]] = None

    # 1. Terrestrial / Indoor base stations & masts
    is_indoor = bool(imt.get("buildings"))
    h_bs_default = float(imt.get("bs_height_m") or 25.0)
    dt_default = float(imt.get("downtilt_deg") or 0.0)
    arrow_len = radius * 0.6
    lobe_scale = (max(2.5, float(imt["buildings"][0]["floor_height"]) * 1.2)
                  if is_indoor else LOBE_SCALE_OF_RADIUS * radius)
    has_beam_lobes = bool((imt.get("beams") or {}).get("n_lobes"))

    bsm = (imt.get("models") or {}).get("bs")
    if stations and not is_indoor:
        sites: Dict[Tuple[float, float], List[int]] = {}
        for i, s in enumerate(stations):
            sites.setdefault((round(float(s["x"]), 1), round(float(s["y"]), 1)), []).append(i)
        if bsm:                                    # app.js addSiteModels: one mast per site, one panel per sector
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
                    sz = float(s.get("z", h_bs_default))
                    models.append(_model(f"Sector antenna {float(s['azimuth_deg']):.0f} deg",
                                         files.path(bsm["panel"]["uri"]),
                                         (float(s["x"]) + arm * math.cos(a), float(s["y"]) + arm * math.sin(a), sz),
                                         float(s["azimuth_deg"]), -float(s.get("downtilt_deg") or dt_default)))
        else:
            tower_glb = files.path("/models/tower.glb")
            for idx in sites.values():
                s0 = stations[idx[0]]
                models.append(_model("Base-station mast", tower_glb, (s0["x"], s0["y"], 0.0),
                                     float(s0.get("azimuth_deg") or 0.0), 0.0, max(1.0, h_bs_default / 30.0)))
        for s in stations:
            bx, by, bz = float(s["x"]), float(s["y"]), float(s.get("z", h_bs_default))
            az = float(s.get("azimuth_deg") or 0.0)
            dt = float(s.get("downtilt_deg") or dt_default)
            cones.append(_beam_cone_spec((bx, by, bz), az, dt, arrow_len, [1.0, 0.835, 0.31, 0.75]))
            if imt.get("lobe") and not has_beam_lobes:
                models.append(_model("Gain lobe (sector)", files.path(imt["lobe"]["uri"]),
                                     (bx, by, bz), az, 0.0, lobe_scale))
    elif stations and is_indoor:
        for b in imt.get("buildings") or []:
            w, d = float(b["width"]), float(b["depth"])
            fh, nf = float(b["floor_height"]), int(b["num_floors"])
            th = fh * nf
            x0, y0 = float(b["x0"]), float(b["y0"])
            buildings_out.append({
                "center": [x0 + 0.5 * w, y0 + 0.5 * d, 0.5 * th],
                "size": [w, d, th],
                "floors": [fh * f for f in range(1, nf)],
                "corners": [[x0, y0], [x0 + w, y0], [x0 + w, y0 + d], [x0, y0 + d], [x0, y0]],
            })
        for i, s in enumerate(stations):
            bx, by, bz = float(s["x"]), float(s["y"]), float(s.get("z", 3.0))
            if imt.get("lobe") and not has_beam_lobes:
                models.append(_model("Gain lobe (indoor BS)", files.path(imt["lobe"]["uri"]),
                                     (bx, by, bz), 0.0, 0.0, lobe_scale))

    indoor_bs_pts = ([{"name": f"Indoor BS {i}", "enu": [float(s["x"]), float(s["y"]), float(s.get("z", 3.0))],
                       "rgba": [0.31, 0.765, 0.969, 1.0], "radius_m": 0.65}
                      for i, s in enumerate(stations)] if is_indoor else [])

    # 2. UEs (warm red #ef5350, matching CesiumJS C.ue)
    ue_r = 0.55 if is_indoor else max(1.5, 0.006 * radius)
    h_ue = float(imt.get("ue_height_m") or 1.5)
    for i, u in enumerate(imt.get("ue_positions") or []):
        uz = float(u["z"]) if "z" in u else (0.0 if imt.get("anchor_points") else h_ue)
        points.append({"name": f"UE {i}", "enu": [float(u["x"]), float(u["y"]), uz],
                       "rgba": [0.937, 0.325, 0.314, 0.95], "radius_m": 0.6 * ue_r})

    # 3. Snapshot beams & steered 3D gain lobes
    beams = (imt.get("beams") or {}).get("beams") or []
    gv = [float(b["g_victim_dbi"]) for b in beams if b.get("g_victim_dbi") is not None]
    lo, hi = (min(gv), max(gv)) if gv else (0.0, 0.0)
    tube = max(0.2, 0.0015 * radius) if not is_indoor else 0.12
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

    # 4. NTN topology
    if imt.get("anchor_points") and isinstance(imt.get("satellite"), dict) and "x" in imt["satellite"]:
        sl = imt["satellite"]
        sat_enu = [float(sl["x"]), float(sl["y"]), float(sl["z"])]
        gnd_below = [float(sl["x"]), float(sl["y"]), 0.0]
        el_deg = float(imt.get("elevation_deg") or 0.0)
        s_dist = max(float(np.linalg.norm(sat_enu)), 10_000.0)
        sm = _model("NTN satellite", files.path("/models/satellite.glb"), sat_enu,
                    scale=max(80.0, min(s_dist * 0.018, 180_000.0)),
                    basis=orient_toward_axes(sat_enu, [0.0, 0.0, 0.0]), group="lyr_sat")
        if sm:
            models.append(sm)
        ntn_block = {
            "anchors": [[float(ap["x"]), float(ap["y"]), 0.0] for ap in imt["anchor_points"]],
            "sat_enu": sat_enu, "ground_below": gnd_below,
            "sat_radius_m": max(50.0, s_dist * 0.008),
            "label": f"SAT  el={el_deg:.0f}°",
        }

    # 5. MSS-D2D local devices (IMT or victim part)
    for part in (imt, system):
        if isinstance(part, dict) and part.get("devices"):
            dz = float(part.get("ue_height_m") or 1.5)
            cols = ([0.4, 0.733, 0.416, 1.0], [0.671, 0.278, 0.737, 1.0])
            devs = [{"label": f"D{i + 1}", "enu": [float(d["x"]), float(d["y"]), dz], "rgba": cols[i % 2]}
                    for i, d in enumerate(part["devices"])]
            d2d_block = {"devices": devs}

    # 6. Constellations (MSS_DC or constellation MSS_D2D) & Country networks (Macro_countries)
    const_blocks = [b for p in (imt, system) if isinstance(p, dict)
                    for b in (_build_constellation_block(p, files, ref_ecef, ref_basis),) if b is not None]
    for cb in const_blocks:
        models.extend(cb.pop("models", []))

    country_block = None
    for p in (imt, system):
        if isinstance(p, dict):
            cb = _build_country_block(p, files, ref_ecef, ref_basis)
            if cb is not None:
                models.extend(cb.pop("models", []))
                cones.extend(cb.pop("cones", []))
                country_block = cb
                break

    # 7. Single Earth Station / Single Space Station (standalone or composite victim/system)
    system_blocks: List[Dict[str, Any]] = []
    victim_enu: Optional[List[float]] = None
    is_macro_c = str(imt.get("topology_type", "")) == "Macro_countries" or country_block is not None
    for p in (imt, system):
        if not isinstance(p, dict):
            continue
        if isinstance(p.get("station"), dict):
            eb = _build_earth_station_block(p, files, ref_ecef, ref_basis, ref)
            models.extend(eb.pop("models", []))
            if eb.get("lobe"):
                models.append(eb.pop("lobe"))
            else:
                eb.pop("lobe", None)
            victim_enu = eb["victim_enu"]
            system_blocks.append(eb)
        elif isinstance(p.get("satellite"), dict) and "lat_deg" in p["satellite"]:
            sb = _build_space_station_block(p, files, ref_ecef, ref_basis, is_macro_countries=is_macro_c)
            models.extend(sb.pop("models", []))
            if sb.get("lobe"):
                models.append(sb.pop("lobe"))
            else:
                sb.pop("lobe", None)
            victim_enu = sb["victim_enu"]
            system_blocks.append(sb)

    # 8. Links (all sampled SNR serving links) & First Fresnel zones (top 12 longest local links)
    cards = link_cards(imt, ref_ecef=ref_ecef, ref_basis=ref_basis)
    fresnel: List[Dict[str, Any]] = []
    local_links = sorted(imt.get("links") or [], key=lambda lk: -float(lk.get("dist_m") or 0.0))[:FRESNEL_MAX_ZONES]
    for lk in local_links:
        a, b = [float(v) for v in lk["bs_xyz"]], [float(v) for v in lk["ue_xyz"]]
        d = math.dist(a, b)
        if d < 1.0 or not lk.get("freq_mhz"):
            continue
        t = (float(lk.get("snr_db", 0.0)) + 10.0) / 50.0
        semi_major, semi_minor = first_fresnel_semi_axes_m(d, float(lk["freq_mhz"]))
        fresnel.append({"name": f"Link BS {lk['bs']} to UE {lk['ue']}: {lk['snr_db']} dB SNR", "a": a, "b": b,
                        "radius_m": semi_minor, "half_m": semi_major, "dist_m": d,
                        "lambda_m": 299.792458 / float(lk["freq_mhz"]), "rgba": jet(t) + [0.9]})

    # 9. Interference paths coloured by BS contribution
    eng_res = payload.get("engine_result") if isinstance(payload, dict) else None
    interf_overlay = _build_interf_overlay(imt, eng_res, victim_enu)

    # 10. Snapshots playback sequence
    raw_snaps = imt.get("snapshots") or []
    snapshots_block = None
    if raw_snaps and stations:
        snapshots_block = {
            "frames": raw_snaps,
            "bs_xyz": [[float(s["x"]), float(s["y"]), float(s.get("z", h_bs_default))] for s in stations],
            "ue_h": h_ue,
        }

    # 11. Borders, graticule & cities, water warnings, protection contour, OSM/hydro
    raw_borders = payload.get("borders") or imt.get("borders") or ((system or {}).get("borders") or [])
    borders_out = _build_borders(raw_borders, ref_ecef, ref_basis, lat, lon)
    graticule_out, cities_out = _build_graticule_and_cities(ref_ecef, ref_basis)
    water_out = water_to_enu(payload.get("site_warning"), ref_ecef, ref_basis)
    contour_out = contour_to_enu(payload.get("contour"), ref_ecef, ref_basis)

    # Camera framing extent
    ground_pts: List[Tuple[float, float]] = [(float(s["x"]), float(s["y"])) for s in stations if "x" in s]
    if is_indoor and imt.get("buildings"):
        for b in imt["buildings"]:
            ground_pts.append((float(b["x0"]) + float(b["width"]), float(b["y0"]) + float(b["depth"])))
    if ntn_block:
        ground_pts.extend((p[0], p[1]) for p in ntn_block["anchors"])
    if d2d_block:
        ground_pts.extend((d["enu"][0], d["enu"][1]) for d in d2d_block["devices"])
    if country_block:
        ground_pts.extend((p[0], p[1]) for p in country_block["sites"])
    for sb in system_blocks:
        if sb["kind"] == "earth_station":
            ground_pts.append((sb["victim_enu"][0], sb["victim_enu"][1]))
        elif sb["kind"] == "space_station":
            # Frame what lies on the ground: nadir, aim point, earth station and the main (-3 dB) footprint ring.
            ground_pts.append((sb["nadir_enu"][0], sb["nadir_enu"][1]))
            ground_pts.append((sb["aim_enu"][0], sb["aim_enu"][1]))
            if sb.get("es_link"):
                ground_pts.append((sb["es_link"]["es_enu"][0], sb["es_link"]["es_enu"][1]))
            for sh in sb.get("shells", []):
                if sh.get("main"):
                    ground_pts.extend((p[0], p[1]) for p in sh["ring"][::4])
    for cb in const_blocks:
        for bm in cb["beams"][:60]:
            if bm["ring"]:
                ground_pts.append((bm["ring"][0][0], bm["ring"][0][1]))

    extent = max([math.hypot(x, y) for x, y in ground_pts] + [0.0]) + radius
    if is_indoor:
        cam_range = max(2.8 * extent, 90.0)
    elif country_block or const_blocks:
        # Frame the network itself; the old 80 km floor left a one-site country scene as a dot on the map.
        cam_range = max(2.2 * extent, 6_000.0)
    else:
        cam_range = max(2.6 * extent, 400.0)
    pitch = -60.0 if extent > 50_000.0 else -45.0
    sat_pts = [sb["sat_enu"] for sb in system_blocks if sb["kind"] == "space_station"]
    sat_pts += [s["enu"] for cb in const_blocks for s in cb.get("satellites", [])]
    if ntn_block and ntn_block.get("sat_enu"):
        sat_pts.append(ntn_block["sat_enu"])
    sat_view = satellite_view(sat_pts, extent)

    # Sun hour from terrain settings (matches CesiumJS applyRealism)
    terrain_cfg = payload.get("terrain") if isinstance(payload.get("terrain"), dict) else None
    sun_hour = float((terrain_cfg or {}).get("sun_hour", 15.5))
    sun_el = max(6.0, 58.0 * math.cos((sun_hour - 12.5) / 12.0 * math.pi))
    sun_az = 90.0 - (sun_hour - 12.0) * 15.0

    osm_hydro = _build_osm_and_hydro(terrain_cfg, lat, lon, min(extent, 4500.0), ref_ecef, ref_basis)
    heat_layers_, default_heat = all_heat_layers(payload, folder, lat, lon, style=style)
    thr_db = payload.get("threshold_db")
    if thr_db is None and style is not None and getattr(style, "threshold_on", False):
        thr_db = getattr(style, "threshold_db", None)

    lobe_meta = None
    bmeta = imt.get("beams") or {}
    if bmeta.get("lobe_peak_dbi") is not None and bmeta.get("lobe_floor_dbi") is not None:
        lobe_meta = {"title": "Antenna gain", "unit": "dBi",
                     "vmin": float(bmeta["lobe_floor_dbi"]), "vmax": float(bmeta["lobe_peak_dbi"])}
    elif imt.get("lobe"):
        lobe_meta = {"title": "Antenna gain", "unit": "dBi",
                     "vmin": float(imt["lobe"]["floor_dbi"]), "vmax": float(imt["lobe"]["peak_dbi"])}
    elif (system or {}).get("lobe"):
        lobe_meta = {"title": "Victim antenna gain", "unit": "dBi",
                     "vmin": float(system["lobe"]["floor_dbi"]), "vmax": float(system["lobe"]["peak_dbi"])}

    scene = {
        "source": "engine",
        "topology_type": payload.get("topology_type") or imt.get("topology_type") or "Scene",
        "reference": {"lat_deg": lat, "lon_deg": lon, "alt_m": alt},
        "reference_ecef": ref_ecef.tolist(),
        "enu_to_ecef": ref_basis.T.tolist(),          # columns East, North, Up
        "ion_asset": ION_ASSET_PHOTOREALISTIC,
        "max_sse": float((terrain_cfg or {}).get("sse") or 3.2) * 2.5 if terrain_cfg else 8.0,
        "sun": {"az_deg": sun_az, "el_deg": sun_el, "hour": sun_hour},
        "camera": camera_pose(lat, lon, alt, cam_range, pitch_deg=pitch),
        "sat_view": sat_view,
        "models": [m for m in models if m is not None],
        "segments": segments,
        "points": points,
        "indoor_bs": indoor_bs_pts,
        "cones": cones,
        "buildings": buildings_out,
        "ntn": ntn_block,
        "d2d": d2d_block,
        "constellations": const_blocks,
        "country": country_block,
        "systems": system_blocks,
        "interf": interf_overlay,
        "fresnel": fresnel,
        "specs": build_specs(imt, fresnel, system=system, engine_result=eng_res),
        "heat": heat_layers_,
        "default_heat": default_heat,
        "engine_info": {
            "engine": {"victim": eng_res.get("victim"), "model": eng_res.get("model")} if isinstance(eng_res, dict) and eng_res.get("model") else None,
            "why": eng_res.get("unavailable", "") if isinstance(eng_res, dict) else "",
        },
        "lobe_legend": lobe_meta,
        "ground": ground_topology(imt),
        "links": cards,
        "snapshots": snapshots_block,
        "borders": borders_out,
        "graticule": graticule_out,
        "cities": cities_out,
        "water": water_out,
        "contour": contour_out,
        "osm": osm_hydro,
        "center_pin": bool(imt.get("reference")),
        "contrib": contribution_bars(imt, engine_result=eng_res),
        "plots_png": plots_image(eng_res, thr_db, folder),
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
    """The 3D renderer of the Preview tab, from Settings: "godot" (hybrid, the default) or "cesium"."""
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
    """Godot's window of process `pid`, made a child of `parent_hwnd` (Windows); 0 until Godot has created it."""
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
        user32.EnumChildWindows(wintypes.HWND(parent_hwnd), proc_type(visit), 0)
    if not found:
        return 0
    hwnd = found[0]
    gwl_style, ws_child, ws_visible = -16, 0x40000000, 0x10000000
    ws_frame = 0x80000000 | 0x00C00000 | 0x00040000 | 0x00080000 | 0x00020000 | 0x00010000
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


def make_view(bridge=None, run_js=None, parent=None, embedded: bool = False,
              on_center_picked: Optional[Callable[[float, float], None]] = None,
              on_event: Optional[Callable[[Dict[str, Any]], None]] = None):
    """The hybrid view (Qt is imported here, so the functions above stay usable without it)."""
    from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
    from PySide6.QtNetwork import QHostAddress, QTcpServer
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

    class HybridView(QWidget):
        """Godot runs inside this window (--wid), hot-reloads scenes over TCP and emits user interactions back."""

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
            self._rx_buf = ""
            self._outbox: List[str] = []
            self._proc: Optional[QProcess] = None
            self._importer: Optional[QProcess] = None
            self._child = 0
            self._last_camera: Optional[str] = None
            self._folder: Optional[Path] = None
            self._rev = 0
            self._raw_payload: Optional[Dict[str, Any]] = None
            self._payload: Optional[Dict[str, Any]] = None
            self._fit = QTimer(self, interval=250)
            self._fit.timeout.connect(self._fit_child)
            if bridge is not None and hasattr(bridge, "camera_changed"):
                bridge.camera_changed.connect(self.send_camera)

        # -- start & live hot-reload
        def start(self, payload: Dict[str, Any], style=None) -> str:
            """Open the view on `payload` (a preview scene); return an error message, or "" when it is starting."""
            exe = find_godot()
            if not exe.exists():
                return f"Godot 4.4 was not found at {exe}. Set SHARC_GODOT_EXE or the hybrid/godot_exe setting."
            if not ion_token():
                return ("The hybrid view streams the same photorealistic tiles as the preview: "
                        "enter a Cesium ion access token in the Terrain tab first.")
            problems = ensure_project()
            if problems:
                return " ".join(problems)
            self._folder = Path(tempfile.mkdtemp(prefix="sharc_godot_"))
            self._rev = 0
            try:
                scene = godot_scene(payload, self._folder, style=style)
            except ValueError as exc:
                return str(exc)
            self._raw_payload = dict(payload)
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

        def reload_scene(self, payload: Dict[str, Any], style=None, keep_camera: bool = True) -> str:
            """Hot-reload the engine overlay in the running Godot process without dropping the streamed 3D Tiles."""
            if self._folder is None or self._proc is None or self._proc.state() == QProcess.NotRunning:
                return "not_running"
            self._rev += 1
            sub = self._folder / f"rev_{self._rev}"
            try:
                scene = godot_scene(payload, sub, style=style)
            except ValueError as exc:
                return str(exc)
            self._raw_payload = dict(payload)
            self._payload = scene
            self._send(json.dumps({
                "type": "reload",
                "scene": (sub / "scene.json").as_posix(),
                "keep_camera": bool(keep_camera),
            }))
            return ""

        def update_maps(self, engine_result: Optional[Dict[str, Any]], style=None,
                        threshold_db: Optional[float] = None) -> Optional[Dict[str, Any]]:
            """Rebuild styled heat-map PNGs, interference paths and engine plots PNG in place and push them live."""
            if self._folder is None or self._raw_payload is None or self._payload is None:
                return None
            self._raw_payload["engine_result"] = engine_result
            self._raw_payload["threshold_db"] = threshold_db
            self._rev += 1
            sub = self._folder / f"maps_{self._rev}"
            sub.mkdir(parents=True, exist_ok=True)
            ref = self._payload["reference"]
            layers, def_idx = all_heat_layers(self._raw_payload, sub, ref["lat_deg"], ref["lon_deg"], style=style)
            plots_png = plots_image(engine_result, threshold_db, sub)
            victim_enu = None
            for sb in self._payload.get("systems") or []:
                if sb.get("victim_enu"):
                    victim_enu = sb["victim_enu"]
            interf = _build_interf_overlay(imt_part(self._raw_payload), engine_result, victim_enu)
            contrib = contribution_bars(imt_part(self._raw_payload), engine_result=engine_result)
            self._payload["heat"] = layers
            self._payload["default_heat"] = def_idx
            self._payload["plots_png"] = plots_png
            self._payload["interf"] = interf
            self._payload["contrib"] = contrib
            self._payload["engine_info"] = {
                "engine": {"victim": engine_result.get("victim"), "model": engine_result.get("model")}
                if isinstance(engine_result, dict) and engine_result.get("model") else None,
                "why": engine_result.get("unavailable", "") if isinstance(engine_result, dict) else "",
            }
            self._send(json.dumps({
                "type": "maps_update",
                "heat": layers,
                "default_heat": def_idx,
                "plots_png": plots_png or "",
                "interf": interf,
                "contrib": contrib,
            }))
            return self._payload

        def update_contour(self, contour_data: Optional[Dict[str, Any]], fly: bool = True) -> None:
            if self._payload is None:
                return
            ref = self._payload["reference"]
            ref_ecef = geodetic_to_ecef(ref["lat_deg"], ref["lon_deg"], ref.get("alt_m") or 0.0)
            ref_basis = enu_basis(ref["lat_deg"], ref["lon_deg"])
            c_enu = contour_to_enu(contour_data, ref_ecef, ref_basis)
            self._payload["contour"] = c_enu
            if self._raw_payload is not None:
                self._raw_payload["contour"] = contour_data
            self._send(json.dumps({"type": "contour", "contour": c_enu, "fly": bool(fly)}))

        def update_site_warning(self, warning: Optional[Dict[str, Any]]) -> None:
            if self._payload is None:
                return
            ref = self._payload["reference"]
            ref_ecef = geodetic_to_ecef(ref["lat_deg"], ref["lon_deg"], ref.get("alt_m") or 0.0)
            ref_basis = enu_basis(ref["lat_deg"], ref["lon_deg"])
            w_enu = water_to_enu(warning, ref_ecef, ref_basis)
            self._payload["water"] = w_enu
            if self._raw_payload is not None:
                self._raw_payload["site_warning"] = warning
            self._send(json.dumps({"type": "water", "water": w_enu}))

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
            if run_js is not None and not embedded:
                run_js("window.setCameraSync && setCameraSync(true);")

        # -- bidirectional socket link
        def _accept(self) -> None:
            self._sock = self._server.nextPendingConnection()
            self._sock.readyRead.connect(self._read_socket)
            if self._last_camera:
                self._send(self._last_camera)
            while self._outbox:
                self._send(self._outbox.pop(0))

        def _read_socket(self) -> None:
            if self._sock is None:
                return
            self._rx_buf += bytes(self._sock.readAll()).decode("utf-8", errors="replace")
            while "\n" in self._rx_buf:
                line, self._rx_buf = self._rx_buf.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("type") == "place_center" and on_center_picked is not None:
                    try:
                        on_center_picked(float(msg["lat"]), float(msg["lon"]))
                    except (KeyError, TypeError, ValueError):
                        pass
                if on_event is not None:
                    on_event(msg)

        def send_camera(self, payload: str) -> None:
            try:
                msg = json.loads(payload)
            except ValueError:
                return
            msg["type"] = "camera"
            self._last_camera = json.dumps(msg)
            self._send(self._last_camera)

        def send_ui(self, cmd: str, **fields) -> None:
            """A command of the View tab (layers, overlays, tools, panels, heat map, base map, Fresnel scale ...)."""
            self._send(json.dumps({"type": "ui", "cmd": cmd, **fields}))

        def _send(self, line: str) -> None:
            if self._sock is not None and self._sock.isValid():
                self._sock.write((line + "\n").encode("utf-8", errors="replace"))
                self._sock.flush()
            else:
                if len(self._outbox) < 64:
                    self._outbox.append(line)

        # -- window
        def _fit_child(self) -> None:
            """Size Godot's window to the host (Qt sizes are logical pixels, Windows wants physical ones)."""
            if self._proc is None:
                return
            if not self._child:
                self._child = _child_window(int(self.host.winId()), int(self._proc.processId()))
                if not self._child:
                    return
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
            if self._sock is not None and self._sock.isValid():
                self._sock.write((json.dumps({"type": "quit"}) + "\n").encode("utf-8"))
                self._sock.flush()
            if self._proc is not None and self._proc.state() != QProcess.NotRunning:
                if not self._proc.waitForFinished(1500):
                    self._proc.kill()
                    self._proc.waitForFinished(1000)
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
