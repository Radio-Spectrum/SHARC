"""Hybrid view (core/godot_view.py): frames, scene file for main.gd, install helpers and token handling."""
import json
import math

import numpy as np
import pytest


def _ses_yaml(win):
    from core.yaml_builder import build_yaml_structure
    win.var_system.set("SINGLE_EARTH_STATION")
    for key, raw in {"single_earth_station.frequency": "3500", "single_earth_station.polarization_loss": "3"}.items():
        win.param_binding.commit(key, raw)
    win.param_binding.sync()
    return build_yaml_structure(win)


def test_geodetic_to_ecef_on_the_wgs84_axes():
    from core.godot_view import geodetic_to_ecef, WGS84_A, WGS84_F
    assert np.allclose(geodetic_to_ecef(0, 0, 0), [WGS84_A, 0, 0], atol=1e-6)
    assert np.allclose(geodetic_to_ecef(0, 90, 100), [0, WGS84_A + 100, 0], atol=1e-6)
    assert np.allclose(geodetic_to_ecef(90, 0, 0), [0, 0, WGS84_A * (1 - WGS84_F)], atol=1e-6)


@pytest.mark.parametrize("lat, lon", [(-3.73, -38.52), (45.0, 10.0), (-60.0, 170.0)])
def test_enu_basis_is_the_local_east_north_up(lat, lon):
    """Columns equal the directions of +longitude, +latitude and +height (finite differences of the WGS84 point)."""
    from core.godot_view import enu_basis, geodetic_to_ecef
    r = enu_basis(lat, lon)
    p = geodetic_to_ecef(lat, lon, 50.0)
    e = geodetic_to_ecef(lat, lon + 1e-6, 50.0) - p
    n = geodetic_to_ecef(lat + 1e-6, lon, 50.0) - p
    u = geodetic_to_ecef(lat, lon, 51.0) - p
    for col, d in zip(r.T, (e, n, u)):
        assert np.allclose(col, d / np.linalg.norm(d), atol=1e-7)
    assert np.allclose(r.T @ r, np.eye(3), atol=1e-12)


@pytest.mark.parametrize("az, el", [(0, 0), (90, 0), (30, -10), (-150, 25)])
def test_model_axes_follow_the_preview_model_convention(az, el):
    """glTF +Z on the boresight (engine azimuth CCW from East, elevation up), +X to its left, right-handed."""
    from core.godot_view import model_axes
    x, y, z = (np.array(c) for c in model_axes(az, el))
    a, e = math.radians(az), math.radians(el)
    assert np.allclose(z, [math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
    assert np.allclose(x, [-math.sin(a), math.cos(a), 0.0])
    assert np.allclose(np.cross(x, y), z)
    assert y[2] > 0


def test_camera_pose_looks_at_the_point_from_the_south_and_above():
    from core.godot_view import camera_pose, enu_basis, geodetic_to_ecef
    pose = camera_pose(-3.73, -38.52, 20.0, 1000.0)
    o, d, u, r = (np.array(pose[k]) for k in "odur")
    target = geodetic_to_ecef(-3.73, -38.52, 20.0)
    assert np.allclose(o + 1000.0 * d, target, atol=1e-6)
    assert abs(d @ u) < 1e-12 and np.allclose(r, np.cross(d, u))
    local = enu_basis(-3.73, -38.52).T @ (o - target)
    assert local[1] < 0 and local[2] > 0 and abs(local[0]) < 1e-6
    assert math.isclose(math.degrees(math.atan2(local[2], -local[1])), 45.0, abs_tol=1e-9)


@pytest.mark.parametrize("d, f_mhz", [(1000.0, 3500.0), (350.0, 26000.0), (12000.0, 900.0)])
def test_first_fresnel_zone_agrees_with_the_textbook_radius(d, f_mhz):
    """Independent check: the textbook radius sqrt(lambda d1 d2 / (d1 + d2)) (ITU-R P.526 Fresnel ellipsoid, the
    d >> lambda form) at the midpoint is within lambda / (8 d) of the exact semi-minor axis."""
    from core.godot_view import first_fresnel_semi_axes_m
    lam = 299.792458 / f_mhz
    a, b = first_fresnel_semi_axes_m(d, f_mhz)
    textbook = math.sqrt(lam * (d / 2) * (d / 2) / d)
    assert abs(b - textbook) / textbook <= lam / (8 * d) * 1.01
    assert math.isclose(a, (d + lam / 2) / 2, rel_tol=1e-15)


@pytest.mark.parametrize("d, f_mhz", [(1000.0, 3500.0), (350.0, 26000.0), (12000.0, 900.0)])
def test_first_fresnel_zone_surface_has_half_wavelength_path_excess(d, f_mhz):
    """Definition of the first zone, on the whole surface: |AP| + |PB| - |AB| = lambda / 2 (A and B are the foci)."""
    from core.godot_view import first_fresnel_semi_axes_m
    lam = 299.792458 / f_mhz
    a, b = first_fresnel_semi_axes_m(d, f_mhz)
    a_pt, b_pt = np.array([0.0, 0.0, -d / 2]), np.array([0.0, 0.0, d / 2])
    for theta in np.linspace(0.0, math.pi, 13):
        for phi in np.linspace(0.0, 2 * math.pi, 5):
            p = np.array([b * math.sin(theta) * math.cos(phi), b * math.sin(theta) * math.sin(phi),
                          a * math.cos(theta)])
            excess = np.linalg.norm(p - a_pt) + np.linalg.norm(p - b_pt) - d
            assert math.isclose(excess, lam / 2, rel_tol=1e-6)
    tip = np.array([0.0, 0.0, a])                                   # the tips lie lambda / 4 beyond A and B
    assert math.isclose(np.linalg.norm(tip - b_pt), lam / 4, rel_tol=1e-6)


def test_godot_args_orbit_flag(tmp_path):
    from core.godot_view import godot_args
    assert "--orbit" not in godot_args(tmp_path, tmp_path / "s.json")
    assert "--orbit" in godot_args(tmp_path, tmp_path / "s.json", orbit=True)


@pytest.mark.parametrize("t", [0.0, 0.1, 0.37, 0.5, 0.82, 1.0])
def test_jet_is_the_preview_colour_scale(t):
    """Same values as app.js jetRGB (which rounds 255 x the channel)."""
    from core.godot_view import jet
    js = [round(255 * min(1, max(0, 1.5 - abs(4 * t - c)))) for c in (3, 2, 1)]
    assert [round(255 * v) for v in jet(t)] == js


def test_scene_file_is_the_preview_scene(win, tmp_path):
    """Masts, panels, beams, lobes and UEs of the hybrid view are those of the preview payload."""
    from core import godot_view
    from core.engine_scene import build_engine_scene, hex_sector_scene
    es = build_engine_scene(_ses_yaml(win))
    payload = json.loads(json.dumps(hex_sector_scene("MACROCELL", es)))      # what the page receives
    scene = godot_view.godot_scene({"composite": True, "imt": payload, "system": None}, tmp_path)

    assert json.loads((tmp_path / "scene.json").read_text(encoding="utf-8")) == scene
    for m in scene["models"]:
        with open(m["glb"], "rb") as fh:
            assert fh.read(4) == b"glTF"
    stations = payload["base_stations"]
    sites = {(round(s["x"], 1), round(s["y"], 1)) for s in stations}
    names = [m["name"] for m in scene["models"]]
    assert names.count("Base-station mast") == len(sites)
    panels = [m for m in scene["models"] if m["name"].startswith("Sector antenna")]
    assert len(panels) == len(stations)
    for m, s in zip(panels, stations):
        a, e = math.radians(s["azimuth_deg"]), math.radians(-s["downtilt_deg"])
        assert np.allclose(m["basis"][2], [math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
        assert math.isclose(m["enu"][2], s["z"])

    beams = payload["beams"]["beams"]
    assert len(scene["segments"]) == len(beams) > 0
    for seg, b in zip(scene["segments"], beams):
        assert seg["a"] == b["bs_xyz"]
        assert math.isclose(np.linalg.norm(np.subtract(seg["b"], seg["a"])), b["dist_m"], rel_tol=1e-9)
        assert seg["dashed"] == bool(b["clipped"])
        if not b["clipped"]:                               # an unclipped beam ends on its UE (payload: 0.1 m, 0.001 deg)
            miss = np.linalg.norm(np.subtract(seg["b"], b["ue_xyz"]))
            assert miss <= 0.051 + 2e-5 * b["dist_m"]
    lobes = [m for m in scene["models"] if m["name"].startswith("Gain lobe")]
    assert len(lobes) == payload["beams"]["n_lobes"]
    assert all(math.isclose(m["scale"], 0.54 * payload["hex_radius_m"]) for m in lobes)
    scheduled = [p for p in scene["points"] if p["name"].startswith("Scheduled UE")]
    assert [p["enu"] for p in scheduled] == [b["ue_xyz"] for b in beams]
    assert len(scene["points"]) == len(beams) + len(payload["ue_positions"])
    assert scene["missing_models"] == 0
    assert np.allclose(scene["reference_ecef"], godot_view.geodetic_to_ecef(**{
        k: payload["reference"][k] for k in ("lat_deg", "lon_deg", "alt_m")}))


def test_scene_without_base_stations_is_refused(tmp_path):
    from core.godot_view import godot_scene
    with pytest.raises(ValueError):
        godot_scene({"topology_type": "SINGLE_EARTH_STATION", "reference": {"lat_deg": 0, "lon_deg": 0}}, tmp_path)


def test_command_line_has_the_view_options_after_the_separator(tmp_path):
    from core.godot_view import godot_args
    args = godot_args(tmp_path, tmp_path / "scene.json", port=5123, wid=777, size=(800, 600))
    cut = args.index("--")
    assert args[:2] == ["--path", str(tmp_path)]
    assert args[args.index("--wid") + 1] == "777" and args.index("--wid") < cut
    assert args[cut + 1:] == ["--scene", (tmp_path / "scene.json").as_posix(), "--port", "5123"]


def test_extension_is_copied_into_the_project_once(tmp_path):
    from core.godot_view import PLUGIN_DLL, PLUGIN_GDEXTENSION, ensure_project
    plugin, project = tmp_path / "plugin", tmp_path / "project"
    (plugin / "addons" / "cesium_godot").mkdir(parents=True)
    (plugin / "addons" / "cesium_godot" / "plugin.cfg").write_text("[plugin]\n")
    (plugin / "bin").mkdir()
    for name in (PLUGIN_GDEXTENSION, PLUGIN_DLL):
        (plugin / "bin" / name).write_bytes(b"x")
    assert ensure_project(project, plugin) == []
    assert (project / "addons" / "cesium_godot" / "plugin.cfg").exists()
    assert (project / "bin" / PLUGIN_DLL).read_bytes() == b"x"
    problems = ensure_project(tmp_path / "other", tmp_path / "nowhere")
    assert len(problems) == 3


def test_forget_token_deletes_the_plain_text_copy(tmp_path, monkeypatch):
    from core import godot_view
    monkeypatch.setattr(godot_view, "user_dir", lambda: tmp_path)
    cache = tmp_path / "cache" / "ion_session.dat"
    cache.parent.mkdir()
    cache.write_text("not-a-real-token")
    assert godot_view.forget_token() is True
    assert not cache.exists()
    assert godot_view.forget_token() is False


def test_contribution_bars_shares_sum_to_100():
    from core import godot_view
    out = godot_view.contribution_bars({"interference": {"contrib": [-60.0, -63.0, -70.0], "inr_db": 3.0}}, top=3)
    shares = [r[1] for r in out["rows"]]
    assert abs(sum(shares) - 100.0) < 1e-9
    assert out["rows"][0][0] == "BS 0" and shares == sorted(shares, reverse=True)
    assert godot_view.contribution_bars({}) == {}


def test_link_cards_keep_the_engine_numbers():
    from core import godot_view
    lk = {"bs": 1, "ue": 2, "bs_xyz": [0, 0, 30], "ue_xyz": [100, 0, 1.5], "dist_m": 100.0, "fspl_db": 83.3,
          "g_tx_dbi": 20.0, "g_rx_dbi": 0.0, "rx_power_dbm": -40.0, "snr_db": 30.0}
    cards = godot_view.link_cards({"links": [lk, {"bs": 3}]})            # the incomplete link is skipped
    assert len(cards) == 1 and ["SNR", "30.0 dB"] in cards[0]["rows"]


def test_heat_layers_write_a_png_per_quantity(tmp_path):
    from core import godot_view
    from pathlib import Path

    n = 4
    heat = {"n": n, "south": -0.01, "north": 0.01, "west": -0.01, "east": 0.01,
            "maps": {"psd": {"values": list(range(n * n)), "vmin": 0.0, "vmax": 15.0, "unit": "dBm/MHz", "title": "PSD"}}}
    layers = godot_view.heat_layers(heat, tmp_path)
    assert layers[0]["key"] == "psd" and Path(layers[0]["png"]).exists()
    assert abs(layers[0]["half_m"] - 0.01 * godot_view.M_PER_DEG) < 1e-6
    assert godot_view.heat_layers(None, tmp_path) == []


@pytest.mark.parametrize("lat, lon, alt", [(-15.79, -47.88, 1050.0), (0.0, 0.0, 0.0), (59.9, 10.7, 35786000.0)])
def test_ecef_to_geodetic_inverts_geodetic_to_ecef(lat, lon, alt):
    from core.godot_view import ecef_to_geodetic, geodetic_to_ecef
    x, y, z = geodetic_to_ecef(lat, lon, alt)
    la, lo, al = ecef_to_geodetic(float(x), float(y), float(z))
    assert math.isclose(la, lat, abs_tol=1e-6)
    assert math.isclose(lo, lon, abs_tol=1e-6)
    assert math.isclose(al, alt, abs_tol=2e-2)


def test_heat_style_isolines_bands_and_protection_contour(tmp_path):
    import matplotlib.image as mpimg
    from core import godot_view
    from core.heat_style import HeatStyle

    n = 16
    vals = np.linspace(-20.0, 10.0, n * n).tolist()
    eng = {"n": n, "south": -0.02, "north": 0.02, "west": -0.02, "east": 0.02,
           "maps": {"engine_inr": {"values": vals, "vmin": -20.0, "vmax": 10.0, "unit": "dB",
                                   "title": "Victim I/N (engine, one snapshot)"}}}
    l_default = godot_view.heat_layers(eng, tmp_path / "a", style=HeatStyle(threshold_on=True, threshold_db=-6.0))[0]
    l_banded = godot_view.heat_layers(eng, tmp_path / "b",
                                      style=HeatStyle(palette="viridis", bands=4, reverse=True, threshold_on=False))[0]
    img_a = mpimg.imread(l_default["png"])
    img_b = mpimg.imread(l_banded["png"])
    assert img_a.shape == img_b.shape and not np.allclose(img_a, img_b)
    assert len(l_banded["stops"]) == 4


def test_composite_earth_station_victim_cones_and_engine_inr(win, tmp_path):
    from core import godot_view
    _ses_yaml(win)
    raw = json.loads(win.tab_preview._cesium_scene_provider("SCENARIO"))
    n = 8
    raw["engine_result"] = {
        "n": n, "west": -47.90, "east": -47.86, "south": -15.81, "north": -15.77,
        "maps": {"engine_inr": {"values": np.linspace(-12.0, 18.0, n * n).tolist(),
                                "vmin": -12.0, "vmax": 18.0, "unit": "dB", "title": "Victim I/N"}},
        "victim": {"inr_db": 12.4, "inr_map_db": 12.3},
        "model": {"channel": "FSPL", "link": "DOWNLINK", "system": "SINGLE_EARTH_STATION", "victim_antenna": "OMNI"},
        "plots": {"contrib": [{"bs": i, "i_dbm": -80.0 - i, "dist_km": 1.2} for i in range(5)]},
    }
    raw["site_warning"] = {"message": "1 site on water", "sites": [{"lat": -15.79, "lon": -47.88, "index": 0}]}
    raw["contour"] = {
        "station": {"name": "RAS", "lat": -15.79, "lon": -47.88},
        "curves": [{"label": "0 deg", "color": "#00e5ff",
                    "points": [[-47.89, -15.79], [-47.88, -15.78], [-47.87, -15.79], [-47.89, -15.79]]}],
        "ray_ends": [[-47.90, -15.79], [-47.86, -15.79], [-47.90, -15.79]],
        "violated": [{"lat": -15.785, "lon": -47.875, "color": "#ff5252", "off_axis_deg": 0}],
    }
    scene = godot_view.godot_scene(raw, tmp_path)
    assert scene["default_heat"] == 0 and scene["heat"][0]["key"] == "engine_inr"
    assert len(scene["cones"]) == len(raw["imt"]["base_stations"])
    assert any(s["kind"] == "earth_station" for s in scene["systems"])
    es_sys = next(s for s in scene["systems"] if s["kind"] == "earth_station")
    assert any("VICTIM" in lb["text"] for lb in es_sys["labels"])
    assert scene["interf"] and len(scene["interf"]["paths"]) > 0
    assert scene["snapshots"] and len(scene["snapshots"]["frames"]) > 0
    assert len(scene["water"]) == 1 and scene["contour"]["curves"]


def test_all_other_topologies_build_in_godot_scene(tmp_path):
    from core import godot_view

    ref = {"lat_deg": -15.79, "lon_deg": -47.88, "alt_m": 1000.0}
    # 1. Space station with footprint rings
    sss = {
        "topology_type": "SINGLE_SPACE_STATION",
        "satellite": {"lat_deg": -15.0, "lon_deg": -47.5, "alt_m": 600_000.0},
        "earth_station": {"lat_deg": -15.79, "lon_deg": -47.88, "alt_m": 1000.0},
        "footprint": {
            "pointing": {"target_lat_deg": -15.79, "target_lon_deg": -47.88},
            "rings": {"-3": [{"lat_deg": -15.9, "lon_deg": -47.9}, {"lat_deg": -15.7, "lon_deg": -47.9},
                             {"lat_deg": -15.8, "lon_deg": -47.7}]},
            "n": 4, "west": -48.5, "east": -47.0, "south": -16.5, "north": -15.0,
            "maps": {"sat_gain": {"values": [20.0] * 16, "vmin": 0.0, "vmax": 30.0, "unit": "dBi", "title": "Sat gain"}},
        },
        "show_heat": "sat_gain",
        "borders": [{"lat_deg": [-16.0, -15.5], "lon_deg": [-48.0, -47.5], "selected": True}],
    }
    sc_sat = godot_view.godot_scene(sss, tmp_path / "sat")
    assert sc_sat["systems"][0]["kind"] == "space_station" and sc_sat["systems"][0]["shells"]
    assert sc_sat["default_heat"] == 0 and sc_sat["borders"]

    # 2. Constellation (MSS_DC)
    mss_dc = {
        "topology_type": "MSS_DC", "reference": ref,
        "constellation": {
            "beam_radius_m": 20_000.0,
            "satellites": [{"lat_deg": -15.5, "lon_deg": -47.8, "alt_m": 550_000.0, "beams": 7}],
            "beams": [{"sat": 0, "lat_deg": -15.79, "lon_deg": -47.88}],
            "ues": [{"lat_deg": -15.80, "lon_deg": -47.87}],
            "links": [{"sat": 0, "ue_lat_deg": -15.80, "ue_lon_deg": -47.87, "dist_km": 555, "elev_deg": 78}],
        },
    }
    sc_dc = godot_view.godot_scene(mss_dc, tmp_path / "dc")
    assert len(sc_dc["constellations"]) == 1 and len(sc_dc["constellations"][0]["beams"]) == 1

    # 3. Indoor
    indoor = {
        "topology_type": "INDOOR", "reference": ref,
        "buildings": [{"x0": 0.0, "y0": 0.0, "width": 120.0, "depth": 50.0, "floor_height": 3.0, "num_floors": 3}],
        "base_stations": [{"x": 30.0, "y": 25.0, "z": 3.0}],
        "ue_positions": [{"x": 20.0, "y": 15.0, "z": 1.5}],
    }
    sc_in = godot_view.godot_scene(indoor, tmp_path / "in")
    assert len(sc_in["buildings"]) == 1 and len(sc_in["indoor_bs"]) == 1

    # 4. NTN
    ntn = {
        "topology_type": "NTN", "reference": ref, "hex_radius_m": 15_000.0,
        "anchor_points": [{"x": 0.0, "y": 0.0}, {"x": 25_000.0, "y": 0.0}],
        "satellite": {"x": 10_000.0, "y": -50_000.0, "z": 600_000.0},
        "elevation_deg": 65.0, "slant_range_m": 602_000.0,
        "ue_positions": [{"x": 1000.0, "y": 500.0}],
    }
    sc_ntn = godot_view.godot_scene(ntn, tmp_path / "ntn")
    assert sc_ntn["ntn"] and len(sc_ntn["ntn"]["anchors"]) == 2 and sc_ntn["ground"]["hex"]

    # 5. MSS_D2D devices
    d2d = {"topology_type": "MSS_D2D", "reference": ref, "ue_height_m": 1.5,
           "devices": [{"x": -50.0, "y": 0.0}, {"x": 50.0, "y": 0.0}]}
    sc_d2d = godot_view.godot_scene(d2d, tmp_path / "d2d")
    assert len(sc_d2d["d2d"]["devices"]) == 2

    # 6. Macro_countries
    country = {
        "topology_type": "Macro_countries",
        "bs_centroid": {"lat_deg": -15.79, "lon_deg": -47.88},
        "country": {
            "cell_radius_m": 2000.0,
            "sites": [{"lat_deg": -15.79, "lon_deg": -47.88, "height_m": 30.0, "azimuth_deg": 60.0, "downtilt_deg": 6.0}],
            "ues": [{"lat_deg": -15.795, "lon_deg": -47.885}],
            "links": [{"ue": 0, "bs": 0, "ue_lla": [-15.795, -47.885, 1.5], "bs_lla": [-15.79, -47.88, 30.0],
                       "dist_m": 780.0, "fspl_db": 101.2, "g_tx_dbi": 15.0, "g_rx_dbi": 0.0,
                       "rx_power_dbm": -45.0, "snr_db": 22.0}],
        },
    }
    sc_c = godot_view.godot_scene(country, tmp_path / "country")
    assert sc_c["country"] and len(sc_c["country"]["sites"]) == 1 and len(sc_c["links"]) == 1


def test_scene_panel_godot_mode_exposes_capability_controls(win, tmp_path):
    from core import godot_view

    class DummyView:
        def __init__(self):
            self.cmds = []

        def send_ui(self, cmd, **kw):
            self.cmds.append((cmd, kw))

    _ses_yaml(win)
    raw = json.loads(win.tab_preview._cesium_scene_provider("SCENARIO"))
    raw["engine_result"] = {
        "n": 4, "west": -47.90, "east": -47.86, "south": -15.81, "north": -15.77,
        "maps": {"engine_inr": {"values": [5.0] * 16, "vmin": 0.0, "vmax": 10.0, "unit": "dB", "title": "Victim I/N"}},
        "victim": {"inr_db": 5.0, "inr_map_db": 5.0},
        "model": {"channel": "FSPL", "link": "DOWNLINK", "system": "SINGLE_EARTH_STATION", "victim_antenna": "OMNI"},
    }
    scene = godot_view.godot_scene(raw, tmp_path)
    panel = win.tab_preview.scene_panel
    dummy = DummyView()
    panel.set_godot(dummy, scene)
    assert panel._godot_heat_combo is not None
    assert "Victim I/N" in panel._godot_heat_combo.currentText()
    assert not panel.sec_style.box.isHidden()
    assert {"place", "street", "play"}.issubset(set(panel._godot_tool_checks))
    panel.sync_godot_tool_state("street", True)
    assert panel._godot_tool_checks["street"].isChecked()
    panel.clear_godot()
    assert panel._godot_view is None


def test_satellite_view_frames_ground_and_satellite():
    """Satellite view looks North at the middle of the ground-satellite segment and fits both in a 40 deg frustum."""
    import math
    from core import godot_view
    assert godot_view.satellite_view([], 1000.0) is None
    sv = godot_view.satellite_view([[0.0, 0.0, 600_000.0]], 2000.0)
    assert sv["target"] == [0.0, 0.0, 300_000.0]
    assert sv["heading_deg"] == 0.0 and sv["pitch_deg"] == 20.0
    half = math.radians(20.0)
    # both ends (300 km from the target) sit inside the vertical half-angle seen from the camera distance
    assert math.atan(300_000.0 / sv["range"]) < half


def test_space_station_scene_has_satellite_view_and_frames_footprint(tmp_path):
    """A single-space-station scene exports sat_view and the home camera frames the ground (not the whole globe)."""
    from core import godot_view
    payload = {"topology_type": "SINGLE_SPACE_STATION",
               "satellite": {"lat_deg": -15.0, "lon_deg": -47.5, "alt_m": 600_000.0},
               "earth_station": {"lat_deg": -15.79, "lon_deg": -47.88, "alt_m": 1000.0}}
    scene = godot_view.godot_scene(payload, tmp_path)
    assert scene["sat_view"] is not None and scene["sat_view"]["range"] > 600_000.0
    o = scene["camera"]["o"]
    ref = scene["reference_ecef"]
    home_dist = sum((a - b) ** 2 for a, b in zip(o, ref)) ** 0.5
    assert home_dist < 2.0e6          # nadir is ~95 km away: framed at regional scale, not the whole globe


def test_stratified_rng_gives_fixed_quantile():
    """Heat-map channel draws use a fixed uniform quantile so the LoS fraction per pixel has no speckle."""
    import numpy as np
    from core.heatmap import _StratifiedRNG
    r = _StratifiedRNG(0.25, 1)
    assert np.all(r.random_sample((3, 4)) == 0.25)
    assert r.random_sample() == 0.25
    assert r.normal(0.0, 1.0, 5).shape == (5,)      # other draws are untouched
