"""Measure how much of the engine's parameter tree the GUI lets the user edit.

Engine side: every leaf field of the `sharc.parameters` dataclasses, per YAML section.
GUI side: a leaf counts as *editable* when changing some GUI variable (SharcVar) changes that
leaf in the YAML produced by `core/yaml_builder.build_yaml_structure`, or when it is a field of
the generic System Parameters page (`core/system_schema`). Leaves that only change when the
system / topology / link changes count as *chosen* (set by a selector, not typed).
Everything else is *missing*: the GUI cannot set it (engine default or a builder constant).

Run:  SHARC_GUI_NO_RESTORE=1 QT_QPA_PLATFORM=offscreen python sharc/gui/tools/param_coverage.py [--md out.md]
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import os
import sys
from collections import defaultdict

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SHARC_GUI_NO_RESTORE", "1")
os.environ.setdefault("SHARC_GUI_NO_SPLASH", "1")
_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SECTIONS = ["general", "imt", "single_earth_station", "single_space_station",
            "haps", "mss_ss", "mss_d2d", "database"]
SYSTEM_SECTION = {"SINGLE_EARTH_STATION": "single_earth_station",
                  "SINGLE_SPACE_STATION": "single_space_station",
                  "HAPS": "haps", "MSS_SS": "mss_ss", "MSS_D2D": "mss_d2d"}


# ---------------------------------------------------------------- engine tree
def _walk(obj, prefix, out, depth=0):
    for f in dataclasses.fields(obj):
        if f.name in ("section_name", "nested_parameters_enabled"):
            continue
        v = getattr(obj, f.name)
        if dataclasses.is_dataclass(v) and depth < 6:
            _walk(v, prefix + (f.name,), out, depth + 1)
        else:
            out.add(prefix + (f.name,))


def engine_leaves():
    from sharc.parameters.parameters import Parameters
    p = Parameters()
    out = set()
    for sec in SECTIONS:
        _walk(getattr(p, sec), (sec,), out)
    return out


# ---------------------------------------------------------------- yaml side
def _flatten(d, prefix=(), out=None):
    out = {} if out is None else out
    if isinstance(d, dict):
        for k, v in d.items():
            _flatten(v, prefix + (str(k),), out)
    else:
        out[prefix] = repr(d)
    return out


def _to_leaf(path, leaves, prefixes):
    """Map a YAML path to the engine leaf that owns it (deeper YAML keys under dict/list leaves)."""
    for n in range(len(path), 0, -1):
        if path[:n] in leaves:
            return path[:n]
    return None


def _perturb(var):
    v = var.get()
    if isinstance(v, bool):
        return [not v]
    if isinstance(v, (int, float)):
        return [v + 3 if isinstance(v, int) else v * 1.37 + 1.234]
    s = str(v)
    try:
        f = float(s)
        return [str(f * 1.37 + 1.234)]
    except ValueError:
        pass
    low = s.strip().lower()
    if low in ("true", "false"):
        return ["false" if low == "true" else "true"]
    return [s + "_x", "1.234"]


def gui_coverage(win):
    from core.yaml_builder import build_yaml_structure
    sys.path.insert(0, os.path.join(_REPO, "tests", "gui"))
    from conftest import _all_vars

    leaves = engine_leaves()
    editable = defaultdict(set)      # leaf -> {var names}
    chosen = set()
    emitted = set()
    systems = [win.tab_general.cb_sys.itemText(i) for i in range(win.tab_general.cb_sys.count())]
    topos = ["MACROCELL", "HOTSPOT", "SINGLE_BS", "INDOOR", "NTN", "Macro_countries", "MSS_DC"]
    combos = [(s, "MACROCELL", "DOWNLINK") for s in systems]
    combos += [("SINGLE_SPACE_STATION", t, l) for t in topos for l in ("DOWNLINK", "UPLINK")]

    allvars = _all_vars(win)
    selectors = {id(win.var_system), id(win.var_imt_link), id(win.tab_imt.state.get("topo_type"))}
    snapshots = []
    for system, topo, link in combos:
        win.var_system.set(system)
        win.tab_imt.state.get("topo_type").set(topo)
        win.var_imt_link.set(link)
        try:
            base = _flatten(build_yaml_structure(win))
        except Exception:
            continue
        snapshots.append(base)
        for p in base:
            leaf = _to_leaf(p, leaves, None)
            if leaf:
                emitted.add(leaf)
        for key, var in allvars.items():
            if id(var) in selectors:
                continue
            old = var.get()
            for nv in _perturb(var):
                try:
                    var.set(nv)
                    new = _flatten(build_yaml_structure(win))
                except Exception:
                    new = None
                finally:
                    var.set(old)
                if new is None:
                    continue
                changed = {p for p in set(base) | set(new) if base.get(p) != new.get(p)}
                for p in changed:
                    leaf = _to_leaf(p, leaves, None)
                    if leaf:
                        editable[leaf].add(f"{key[0]}.{key[1]}")
                if changed:
                    break
    # leaves that differ between combos but no free var touches them
    for i, a in enumerate(snapshots):
        for b in snapshots[i + 1:]:
            for p in set(a) | set(b):
                if a.get(p) != b.get(p):
                    leaf = _to_leaf(p, leaves, None)
                    if leaf and leaf not in editable:
                        chosen.add(leaf)
    # generic System Parameters page
    from core.system_schema import SYSTEM_CLASSES, schema, section_name
    for system in SYSTEM_CLASSES:
        sec = section_name(system)
        for spec in schema(system):
            leaf = _to_leaf((sec,) + spec.path, leaves, None)
            if leaf:
                editable[leaf].add(f"system_params.{system}")
    return leaves, editable, chosen, emitted


def report(leaves, editable, chosen, emitted):
    rows = []
    per = defaultdict(lambda: [0, 0, 0, 0])
    for leaf in sorted(leaves):
        sec = leaf[0]
        per[sec][0] += 1
        if leaf in editable:
            per[sec][1] += 1
            state = "editable"
        elif leaf in chosen:
            per[sec][2] += 1
            state = "chosen"
        else:
            per[sec][3] += 1
            state = "missing" + (" (fixed by builder)" if leaf in emitted else "")
        rows.append((".".join(leaf), state))
    lines = ["# GUI parameter coverage", "",
             "| Section | Engine leaves | Editable | Selector only | Missing |", "|---|---|---|---|---|"]
    tot = [0, 0, 0, 0]
    for sec in SECTIONS:
        n, e, c, m = per[sec]
        tot = [a + b for a, b in zip(tot, (n, e, c, m))]
        lines.append(f"| {sec} | {n} | {e} | {c} | {m} |")
    lines.append(f"| **total** | {tot[0]} | {tot[1]} ({100*tot[1]/max(tot[0],1):.0f}%) | {tot[2]} | {tot[3]} |")
    lines += ["", "## Missing leaves", ""]
    lines += [f"- `{k}` {s[7:]}" for k, s in rows if s.startswith("missing")]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", help="write the report to this Markdown file")
    args = ap.parse_args()
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    import main as gui_main
    win = gui_main.App()
    text = report(*gui_coverage(win))
    if args.md:
        with open(args.md, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text.split("## Missing")[0])
    os._exit(0)


if __name__ == "__main__":
    main()
