"""Map catalog keys to the legacy GUI variables (SharcVar) that already feed them.

While the old tabs still drive `core/yaml_builder`, an edit in the catalog tree is written to
the legacy variable when one exists, so old tabs, projects, sweeps and the preview stay
consistent. A key maps to the variable whose change makes that YAML leaf take exactly the typed value,
preferring the variable that touches the fewest other leaves (coupled leaves, such as a
frequency copied into an antenna block, keep following it). Same perturbation technique as
param_coverage.

Output: core/params/legacy_vars.json  {"imt.frequency": "tab_imt.imt_freq", "general.system": "app.var_system", ...}
Run:    python sharc/gui/tools/legacy_map.py
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import param_coverage as pc  # noqa: E402  (sets sys.path and Qt env)

OUT = os.path.join(pc._REPO, "sharc", "gui", "core", "params", "legacy_vars.json")


def _same(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-9 * max(1.0, abs(float(a)))
    except (TypeError, ValueError):
        return str(a).strip().lower() == str(b).strip().lower()


def build_map(win) -> dict:
    import ast
    from core.yaml_builder import _build_from_tabs
    sys.path.insert(0, os.path.join(pc._REPO, "tests", "gui"))
    from conftest import _all_vars
    leaves = pc.engine_leaves()
    systems = [win.tab_general.cb_sys.itemText(i) for i in range(win.tab_general.cb_sys.count())]
    topos = ["MACROCELL", "HOTSPOT", "SINGLE_BS", "INDOOR", "NTN", "Macro_countries", "MSS_DC"]
    combos = [(s, "MACROCELL", "DOWNLINK") for s in systems]
    combos += [("SINGLE_SPACE_STATION", t, "DOWNLINK") for t in topos]
    allvars = _all_vars(win)
    found = {}
    for system, topo, link in combos:
        win.var_system.set(system)
        win.tab_imt.state.get("topo_type").set(topo)
        win.var_imt_link.set(link)
        try:
            base = pc._flatten(_build_from_tabs(win))
        except Exception:  # noqa: BLE001
            continue
        for (owner, name), var in allvars.items():
            old = var.get()
            for nv in pc._perturb(var):
                try:
                    var.set(nv)
                    new = pc._flatten(_build_from_tabs(win))
                except Exception:  # noqa: BLE001
                    new = None
                finally:
                    var.set(old)
                if new is None:
                    continue
                changed = [p for p in set(base) | set(new) if base.get(p) != new.get(p)]
                if not changed:
                    continue
                for p in changed:
                    leaf = pc._to_leaf(p, leaves, None)
                    if not leaf or leaf != p or p not in new:
                        continue
                    try:
                        got = ast.literal_eval(new[p])
                    except (ValueError, SyntaxError):
                        got = new[p]
                    key = ".".join(leaf)
                    if _same(got, nv) and len(changed) < found.get(key, ("", 10**9))[1]:
                        found[key] = (f"{owner}.{name}", len(changed))
                break
    found = {k: v[0] for k, v in found.items()}
    # the three selectors are perturbed above only through free text; add them explicitly
    found["general.system"] = "app.var_system"
    found["general.imt_link"] = "app.var_imt_link"
    found["imt.topology.type"] = "tab_imt.topo_type"
    return found


def main():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import main as gui_main
    win = gui_main.App()
    mapping = build_map(win)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(dict(sorted(mapping.items())), fh, indent=1)
    print(f"{len(mapping)} keys mapped -> {OUT}", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
