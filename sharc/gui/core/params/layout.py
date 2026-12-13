"""Where each engine parameter lives in the GUI tree and when it is shown.

Pure data plus two small functions, so the tree and the visibility rules can be read (and
reviewed) in one place. Paths are dotted YAML paths; `*` in a pattern matches one or more
path segments (fnmatch semantics on the dotted string).

Visibility follows the engine: a field is shown only when the current choices make the engine
read it (antenna sub-parameters only for the selected pattern, topology blocks only for the
selected topology, system sections only for the selected system, and so on).
"""
from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Callable, Dict, List, Optional, Sequence, Tuple

# ----------------------------------------------------------------------------- tree
# (pattern, node). First match wins, so specific patterns come first. A node is a "/" path in
# the scenario tree; the workflow order of the tree is NODE_ORDER.
SYSTEM_TITLES = {
    "single_earth_station": "Earth station",
    "single_space_station": "Space station",
    "haps": "HAPS",
    "mss_ss": "MSS space station",
    "mss_d2d": "MSS direct-to-device",
}
_PROPAGATION_KEYS = ("channel_model", "param_p619", "param_p452", "param_hdfss", "season",
                     "polarization_loss", "los_adjustment_factor", "shadowing")

NODE_RULES: List[Tuple[str, str]] = [
    ("general.*", "Simulation"),
    ("database.terrain.*", "Data/Terrain mesh"),
    ("database.*", "Data/Station database"),
    ("imt.topology.*", "IMT network/Topology"),
    ("imt.bs.antenna.*", "IMT network/Base station/Antenna"),
    ("imt.bs.*", "IMT network/Base station"),
    ("imt.ue.antenna.*", "IMT network/User equipment/Antenna"),
    ("imt.ue.*", "IMT network/User equipment"),
    ("imt.uplink.*", "IMT network/Link adaptation"),
    ("imt.downlink.*", "IMT network/Link adaptation"),
    ("imt.channel_model", "Propagation/IMT links"),
    ("imt.param_p619.*", "Propagation/IMT links"),
    ("imt.los_adjustment_factor", "Propagation/IMT links"),
    ("imt.shadowing", "Propagation/IMT links"),
    ("imt.*", "IMT network/Spectrum"),
]
for _sec, _title in SYSTEM_TITLES.items():
    NODE_RULES += [(f"{_sec}.antenna.*", f"Other system/{_title}/Antenna")]
    NODE_RULES += [(f"{_sec}.{k}*", f"Propagation/{_title} links") for k in _PROPAGATION_KEYS]
    NODE_RULES += [(f"{_sec}.*", f"Other system/{_title}")]

NODE_ORDER = ["Simulation", "IMT network", "Other system", "Propagation", "Data"]


def node_of(key: str) -> Tuple[str, int]:
    """(tree node, number of path segments the node itself stands for)."""
    for pattern, node in NODE_RULES:
        if fnmatchcase(key, pattern):
            return node, pattern.count(".")
    return "Other", 1


# ----------------------------------------------------------------------------- visibility
# A condition is (absolute dotted path, allowed values): the field is shown only when the value
# at that path is one of the allowed values.
Condition = Tuple[str, Tuple[object, ...]]

ANTENNA_PATTERNS: Dict[str, Tuple[str, ...]] = {
    "array": ("ARRAY", "ARRAY2"),
    "hibleo_x": ("HibleoX",),
    "itu_r_f_699": ("ITU-R F.699",),
    "itu_r_s_465": ("ITU-R S.465",),
    "itu_r_s_465_modified": ("MODIFIED ITU-R S.465",),
    "itu_r_s_580": ("ITU-R S.580",),
    "itu_r_s_672": ("ITU-R S.672",),
    "itu_r_s_1855": ("ITU-R S.1855",),
    "itu_r_s_1528": ("ITU-R-S.1528-Taylor", "ITU-R-S.1528-Section1.2", "ITU-R-S.1528-LEO"),
    "itu_reg_rr_a7_3": ("ITU-R Reg. RR. Appendice 7 Annex 3",),
    "itu_r_f_1245_fs": ("ITU-R F.1245_fs",),
    "itu_r_sa_509": ("ITU-R SA.509",),
    "mss_adjacent": ("MSS Adjacent",),
}
NON_ARRAY_PATTERNS = ("OMNI",) + tuple(v for k, vs in ANTENNA_PATTERNS.items() if k != "array" for v in vs)

TOPOLOGY_BLOCKS = {
    "macrocell": "MACROCELL", "hotspot": "HOTSPOT", "indoor": "INDOOR", "single_bs": "SINGLE_BS",
    "ntn": "NTN", "mss_dc": "MSS_DC", "sampling_from_spherical_grid": "SAMPLING_FROM_SPHERICAL_GRID",
    "macrocell_countries": "MACRO_COUNTRIES",
}
SYSTEM_OF_SECTION = {
    "single_earth_station": "SINGLE_EARTH_STATION", "single_space_station": "SINGLE_SPACE_STATION",
    "haps": "HAPS", "mss_ss": "MSS_SS", "mss_d2d": "MSS_D2D",
}
CHANNEL_BLOCKS = {"param_p619": ("P619",), "param_p452": ("P452",), "param_hdfss": ("HDFSS",)}


def conditions_for(path: Tuple[str, ...]) -> List[Condition]:
    conds: List[Condition] = []
    sec = path[0]
    if sec in SYSTEM_OF_SECTION:
        conds.append(("general.system", (SYSTEM_OF_SECTION[sec],)))
    if path[:2] == ("imt", "topology") and len(path) > 3 and path[2] in TOPOLOGY_BLOCKS:
        conds.append(("imt.topology.type", (TOPOLOGY_BLOCKS[path[2]],)))
    for i, part in enumerate(path[:-1]):
        if part != "antenna" or i + 1 >= len(path):
            continue
        prefix = ".".join(path[: i + 1])
        nxt = path[i + 1]
        if nxt in ANTENNA_PATTERNS and i + 2 < len(path):
            conds.append((f"{prefix}.pattern", ANTENNA_PATTERNS[nxt]))
        elif nxt == "gain":
            conds.append((f"{prefix}.pattern", NON_ARRAY_PATTERNS))
    for i, part in enumerate(path[:-1]):
        if part in CHANNEL_BLOCKS:
            owner = ".".join(path[:i])
            conds.append((f"{owner}.channel_model", CHANNEL_BLOCKS[part]))
    conds += _type_choice_conditions(path)
    return conds


def _norm(choice: object) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in str(choice).lower()).strip("_")


def _type_choice_conditions(path: Tuple[str, ...]) -> List[Condition]:
    """A block (or leaf) named after one option of its sibling `type` selector is read only
    for that option: geometry.azimuth.uniform_dist.* when azimuth.type == UNIFORM_DIST,
    geometry.azimuth.fixed when azimuth.type == FIXED, and so on."""
    selectors = _selector_choices()
    conds: List[Condition] = []
    for i in range(1, len(path)):
        owner = ".".join(path[:i])
        choices = selectors.get(f"{owner}.type")
        if not choices or path[i] == "type":
            continue
        hits = tuple(c for c in choices if _norm(c) == path[i])
        if hits:
            conds.append((f"{owner}.type", hits))
    return conds


_SELECTORS: Dict[str, Tuple[object, ...]] = {}


def _selector_choices() -> Dict[str, Tuple[object, ...]]:
    if not _SELECTORS:
        from core.params.engine_schema import engine_fields
        for f in engine_fields():
            if f.path[-1] == "type" and f.choices:
                _SELECTORS[f.key] = f.choices
    return _SELECTORS


def is_visible(path: Tuple[str, ...], value_of: Callable[[str], object],
               extra: Optional[Sequence[Condition]] = None) -> bool:
    for cond_path, allowed in list(conditions_for(path)) + list(extra or ()):
        if value_of(cond_path) not in allowed:
            return False
    return True


BLOCK_TITLES = {
    "array": "Array", "subarray": "Sub-array", "param_p619": "ITU-R P.619", "param_p452": "ITU-R P.452",
    "param_hdfss": "HDFSS", "geometry": "Geometry", "location": "Location", "azimuth": "Azimuth",
    "elevation": "Elevation", "beam_positioning": "Beam positioning", "service_grid": "Service grid",
    "sat_is_active_if": "Active-satellite conditions", "orbits": "Orbits",
    "macrocell": "Macrocell", "hotspot": "Hotspot", "indoor": "Indoor", "single_bs": "Single BS", "ntn": "NTN",
    "mss_dc": "MSS-DC", "sampling_from_spherical_grid": "Spherical-grid sampling",
    "macrocell_countries": "Macrocell over countries", "uniform_dist": "Uniform distribution",
    "lat_long_inside_country": "Inside country", "grid_in_zone": "Grid zone",
    "grid_exclusion_zone": "Exclusion zone", "fixed": "Fixed", "fixed_geo": "Fixed (geographic)",
}
BLOCK_TITLES.update({k: " / ".join(v) for k, v in ANTENNA_PATTERNS.items() if k != "array"})


def block_title(name: str) -> str:
    if name in BLOCK_TITLES:
        return BLOCK_TITLES[name]
    words = name.replace("_", " ").split()
    return " ".join(words).capitalize()


def group_of(path: Sequence[str], node_depth: int) -> str:
    """Collapsible group inside a node: the sub-blocks below the node's own prefix."""
    return " / ".join(block_title(p) for p in path[node_depth:-1])
