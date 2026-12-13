"""Raw parameter tree read from the engine's dataclasses (`sharc/parameters`).

Every leaf the engine can read from YAML becomes one `EngineField`: its dotted YAML path, value
kind, engine default and, when the engine restricts it, the allowed choices. Choices come from
`typing.Literal` annotations and from `self.<field> not in [...]` checks in the class's own
validation code, so the GUI offers exactly what the engine accepts.
"""
from __future__ import annotations

import ast
import sys
import dataclasses
import inspect
import pathlib
import textwrap
import typing
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, List, Tuple

# YAML sections the GUI edits, in workflow order.
SECTIONS: Tuple[str, ...] = (
    "general", "imt", "single_earth_station", "single_space_station",
    "haps", "mss_ss", "mss_d2d", "database",
)
# String fields whose accepted values are fixed by engine code outside the parameter class
# (checked 2026-12-12): simulation_downlink.py / simulation_uplink.py (adjacent channel modes),
# antenna_beamforming_imt.py:95-99 (element pattern), station_factory.py:364-402 (UE drop),
# parameters_single_*_station.py validate() (season).
KNOWN_CHOICES: Dict[str, Tuple[str, ...]] = {
    "adjacent_ch_emissions": ("OFF", "SPECTRAL_MASK", "ACLR"),
    "adjacent_ch_reception": ("OFF", "ACS"),
    "element_pattern": ("M2101", "F1336", "FIXED"),
    "season": ("SUMMER", "WINTER"),
    "distribution_type": ("ANGLE_AND_DISTANCE", "UNIFORM", "UNIFORM_IN_CELL", "CELL"),
    "distribution_distance": ("RAYLEIGH", "UNIFORM", "SQRT(UNIFORM)"),
    "distribution_azimuth": ("NORMAL", "UNIFORM"),
}
# Internal flags the engine sets itself; never shown.
HIDDEN_FIELDS = {"section_name", "nested_parameters_enabled", "is_space_to_earth"}


@dataclass(frozen=True)
class EngineField:
    path: Tuple[str, ...]
    kind: str            # bool | int | float | str | enum | list | path
    default: Any
    choices: Tuple[Any, ...] = ()
    optional: bool = False   # engine default is None (blank means "not set")
    owner: str = ""          # engine class that declares the field (key of the catalog text)

    @property
    def key(self) -> str:
        return ".".join(self.path)


def _literal_choices(tp) -> Tuple[Any, ...]:
    if typing.get_origin(tp) is typing.Literal:
        return tuple(a for a in typing.get_args(tp) if a is not None)
    for arg in typing.get_args(tp) or ():
        found = _literal_choices(arg)
        if found:
            return found
    return ()


def _scalar_type(tp):
    """float for `float | None`, else the bare class; None for non-scalar annotations."""
    if tp in (bool, int, float, str):
        return tp
    for arg in typing.get_args(tp) or ():
        if arg in (bool, int, float, str):
            return arg
    return None


def _constant_lists(tree) -> Dict[str, Tuple[Any, ...]]:
    """Class-level constant lists such as `__SUPPORTED_ANTENNA_PATTERNS = [...]`."""
    consts: Dict[str, Tuple[Any, ...]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, (ast.List, ast.Tuple)):
            vals = [e.value for e in node.value.elts if isinstance(e, ast.Constant)]
            if vals and len(vals) == len(node.value.elts):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        consts[t.id] = tuple(vals)
    return consts


@lru_cache(maxsize=None)
def _validated_choices(cls) -> Dict[str, Tuple[Any, ...]]:
    """`if self.x not in [..]` (or a class constant list) found in the class's own code."""
    out: Dict[str, Tuple[Any, ...]] = {}
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(cls)))
    except (OSError, TypeError, SyntaxError):
        return out
    consts = _constant_lists(tree)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.NotIn)):
            continue
        left, right = node.left, node.comparators[0]
        # `self.x.upper() not in [...]` checks the same field as `self.x not in [...]`
        if (isinstance(left, ast.Call) and isinstance(left.func, ast.Attribute)
                and left.func.attr in ("upper", "lower", "strip") and not left.args):
            left = left.func.value
        if not (isinstance(left, ast.Attribute) and isinstance(left.value, ast.Name) and left.value.id == "self"):
            continue
        vals: Tuple[Any, ...] = ()
        if isinstance(right, (ast.List, ast.Tuple, ast.Set)):
            elts = [e.value for e in right.elts if isinstance(e, ast.Constant)]
            if len(elts) == len(right.elts):
                vals = tuple(elts)
        elif isinstance(right, ast.Attribute) and isinstance(right.value, ast.Name) and right.value.id == "self":
            vals = consts.get(right.attr, ())
        elif isinstance(right, ast.Name):                 # module-level constant, e.g. SHARC_IMPLEMENTED_SYSTEMS
            glob = getattr(sys.modules.get(cls.__module__), right.id, None)
            if isinstance(glob, (list, tuple, set, frozenset)) and glob and all(isinstance(v, str) for v in glob):
                vals = tuple(glob) if not isinstance(glob, (set, frozenset)) else tuple(sorted(glob))
        if vals:
            out.setdefault(left.attr, vals)
    return out


def _class_choices(cls) -> Dict[str, Tuple[Any, ...]]:
    merged: Dict[str, Tuple[Any, ...]] = {}
    for base in reversed(cls.__mro__):
        if dataclasses.is_dataclass(base):
            merged.update(_validated_choices(base))
    return merged


def _leaf(path, value, tp, choices) -> EngineField | None:
    if isinstance(value, pathlib.PurePath):
        return EngineField(path, "path", str(value))
    if isinstance(value, (list, tuple, dict)):
        return EngineField(path, "list", value)
    if choices and not isinstance(value, bool):
        return EngineField(path, "enum", value, tuple(choices), value is None)
    if isinstance(value, bool):
        return EngineField(path, "bool", value)
    if isinstance(value, int):
        return EngineField(path, "int", value)
    if isinstance(value, float) or type(value).__name__.startswith("float"):
        return EngineField(path, "float", float(value))
    if isinstance(value, str):
        return EngineField(path, "str", value)
    if value is None:
        st = _scalar_type(tp)
        if st is not None:  # computed objects (polygons, arrays) are not user input
            kind = {bool: "bool", int: "int", float: "float", str: "str"}[st]
            return EngineField(path, kind, None, optional=True)
    return None


def _yaml_attributes(obj) -> List[str]:
    """The keys the engine accepts from YAML, as `ParametersBase.load_subparameters` lists them
    (`dir()` minus private, callable and bookkeeping names; plain class attributes such as
    `imt.bs.conducted_power` count too). Dataclass declaration order first, then the rest."""
    cls = type(obj)
    allowed = []
    for a in dir(obj):
        if a.startswith("_") or a in HIDDEN_FIELDS or isinstance(getattr(cls, a, None), property):
            continue
        try:
            if callable(getattr(obj, a)):
                continue
        except Exception:  # noqa: BLE001 - attribute that cannot be read is not user input
            continue
        allowed.append(a)
    ordered = [f.name for f in dataclasses.fields(obj) if f.name in allowed] if dataclasses.is_dataclass(obj) else []
    return ordered + [a for a in allowed if a not in ordered]


def _walk(obj, prefix: Tuple[str, ...], out: List[EngineField], depth: int = 0) -> None:
    cls = type(obj)
    try:
        hints = typing.get_type_hints(cls)
    except Exception:  # noqa: BLE001 - forward refs to optional libs
        hints = {}
    checked = _class_choices(cls)
    for name in _yaml_attributes(obj):
        value = getattr(obj, name)
        path = prefix + (name,)
        if dataclasses.is_dataclass(value):
            if depth < 8:
                _walk(value, path, out, depth + 1)
            continue
        tp = hints.get(name, type(value))
        # the type hint and validate() can disagree (validate() is what the engine enforces): accept both
        choices = tuple(dict.fromkeys(tuple(_literal_choices(tp) or ()) + tuple(checked.get(name, ()))))
        if not choices and isinstance(value, str) and name in KNOWN_CHOICES:
            choices = KNOWN_CHOICES[name] if value in KNOWN_CHOICES[name] else ()
        leaf = _leaf(path, value, tp, choices)
        if leaf is not None:
            out.append(dataclasses.replace(leaf, owner=cls.__name__))


@lru_cache(maxsize=1)
def engine_fields() -> Tuple[EngineField, ...]:
    from sharc.parameters.parameters import Parameters
    params = Parameters()
    out: List[EngineField] = []
    for sec in SECTIONS:
        _walk(getattr(params, sec), (sec,), out)
    return tuple(out)
