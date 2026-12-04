"""Editable-parameter schema of each victim/interfered system, read from the engine's dataclasses.

The GUI has dedicated tabs for SINGLE_EARTH_STATION and SINGLE_SPACE_STATION only. Every other
system (HAPS, MSS_SS, MSS_D2D, FSS_SS, FSS_ES, FS, RNS, RAS, EESS_SS, METSAT_SS) gets a generic tab
generated from `sharc/parameters/parameters_<system>.py`, so the GUI can never drift from the engine.
Only scalar fields (bool/int/float/str) and nested dataclass groups are exposed; lists, tuples and
`None` defaults keep the engine/YAML-builder defaults.
"""
from __future__ import annotations

import dataclasses
import importlib
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

# system -> (module, class)
SYSTEM_CLASSES: Dict[str, Tuple[str, str]] = {
    "HAPS": ("sharc.parameters.parameters_haps", "ParametersHaps"),
    "MSS_SS": ("sharc.parameters.parameters_mss_ss", "ParametersMssSs"),
    "MSS_D2D": ("sharc.parameters.parameters_mss_d2d", "ParametersMssD2d"),
}
# The engine only accepts the systems in `sharc/sharc_definitions.py::SHARC_IMPLEMENTED_SYSTEMS`
# (HAPS, MSS_SS, MSS_D2D, SINGLE_EARTH_STATION, SINGLE_SPACE_STATION); FSS/FS/RNS/RAS/EESS/METSAT
# parameter classes exist but are rejected as "Invalid system name", so they are not offered.

# Systems that already have a dedicated tab (Victim = space station, Station = earth station).
DEDICATED = {"SINGLE_EARTH_STATION", "SINGLE_SPACE_STATION"}


@dataclass(frozen=True)
class FieldSpec:
    path: Tuple[str, ...]      # ("antenna", "gain") -> yaml section[antenna][gain]
    kind: type                 # bool | int | float | str
    default: Any

    @property
    def key(self) -> str:
        return ".".join(self.path)


def has_generic_tab(system: str) -> bool:
    return system in SYSTEM_CLASSES


def _load(system: str):
    mod, name = SYSTEM_CLASSES[system]
    return getattr(importlib.import_module(mod), name)


def section_name(system: str) -> str:
    return str(_load(system)().section_name)


def _walk(obj, prefix: Tuple[str, ...], out: List[FieldSpec], depth: int = 0) -> None:
    for f in dataclasses.fields(obj):
        if f.name in ("section_name", "nested_parameters_enabled"):
            continue
        value = getattr(obj, f.name)
        if isinstance(value, bool):
            out.append(FieldSpec(prefix + (f.name,), bool, value))
        elif isinstance(value, (int, float, str)):
            kind = int if isinstance(value, int) else float if isinstance(value, float) else str
            out.append(FieldSpec(prefix + (f.name,), kind, value))
        elif dataclasses.is_dataclass(value) and depth < 3:
            _walk(value, prefix + (f.name,), out, depth + 1)


def schema(system: str) -> List[FieldSpec]:
    """Fields of `system` in declaration order (empty for systems without a generic tab)."""
    if system not in SYSTEM_CLASSES:
        return []
    out: List[FieldSpec] = []
    _walk(_load(system)(), (), out)
    return out


def coerce(spec: FieldSpec, raw: Any) -> Any:
    """Text from a box -> the field's type; falls back to the engine default on bad input."""
    try:
        if spec.kind is bool:
            return raw if isinstance(raw, bool) else str(raw).strip().lower() in ("1", "true", "yes", "on")
        if spec.kind is int:
            return int(float(raw))
        if spec.kind is float:
            return float(raw)
        return str(raw)
    except (TypeError, ValueError):
        return spec.default


def merge_into(block: Dict[str, Any], specs: List[FieldSpec], values: Dict[str, Any]) -> Dict[str, Any]:
    """Write every edited value of `values` (by FieldSpec.key) into the YAML `block`."""
    for spec in specs:
        if spec.key not in values:
            continue
        node = block
        for part in spec.path[:-1]:
            nxt = node.get(part)
            if not isinstance(nxt, dict):
                nxt = node[part] = {}
            node = nxt
        node[spec.path[-1]] = coerce(spec, values[spec.key])
    return block
