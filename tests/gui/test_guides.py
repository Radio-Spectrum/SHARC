"""Getting Started guides (core/guides.py): content checked against the engine catalogue, and a guide played as an
interactive tour over the real window."""
import os
import sys

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SHARC_GUI_NO_RESTORE", "1")

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_REPO, "sharc", "gui"), _REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def test_every_key_page_and_option_exists_in_the_engine_catalogue():
    from core.guides import ALL_GUIDES
    from core.params.catalog import by_key, nodes
    from core.params.model import parse
    specs, tree = by_key(), set(nodes())
    for g in ALL_GUIDES:
        assert g.steps, g.key
        for s in g.steps:
            where = f"{g.key}/{s.key}"
            if s.page and s.page.startswith("param:"):
                assert s.page[len("param:"):] in tree, f"{where}: no tree node {s.page}"
            for k in s.keys:
                assert k in specs, f"{where}: unknown parameter {k}"
            for k, v in s.apply:
                assert k in specs, f"{where}: unknown parameter {k}"
                parse(specs[k], v)                                   # raises if the engine would refuse it
                if specs[k].choices:
                    assert v in specs[k].choices, f"{where}: {k}={v!r} not in {specs[k].choices}"


def test_every_system_type_the_engine_accepts_has_a_guide():
    from core.guides import SERVICE_GUIDES
    from core.params.catalog import by_key
    systems = set(by_key()["general.system"].choices)
    covered = {v for g in SERVICE_GUIDES for s in g.steps for k, v in s.apply if k == "general.system"}
    assert systems <= covered, systems - covered
    keys = [g.key for g in SERVICE_GUIDES]
    for service in ("fss_es", "fss_ss", "fs", "metsat_es", "eess_es", "eess_ss", "ras", "rnss", "haps", "mss_ss",
                    "mss_d2d", "mss_dc"):
        assert service in keys
    assert len(keys) == len(set(keys))


def test_interferer_only_systems_make_imt_the_victim():
    """HAPS, MSS_SS and MSS_D2D only transmit in the engine: their guides must set imt.interfered_with."""
    from core.guides import INTO_IMT_GUIDES
    for g in INTO_IMT_GUIDES:
        applied = {k: v for s in g.steps for k, v in s.apply}
        assert applied.get("imt.interfered_with") is True, g.key


def test_pages_and_targets_exist_in_the_window(win):
    from core.guides import ALL_GUIDES
    from ui.shell.guide_page import tour_steps
    from ui.shell.tour import _resolve
    pages = set(win._page_widgets) | set(win._doc_pages) | {k for k, *_ in win.pages_config}
    for g in ALL_GUIDES:
        for s in tour_steps(g):
            if s.page:
                assert s.page in pages, f"{g.key}/{s.key}: unknown page {s.page}"
            if s.target:
                assert _resolve(win, s.target) is not None, f"{g.key}/{s.key}: no widget {s.target}"


def test_menu_opens_from_the_start_page_and_lists_every_guide(win):
    from core.guides import ALL_GUIDES
    from ui.shell.start_page import find_learn_link
    assert find_learn_link("guides").kind == "guides"
    win._open_learn("guides")
    page = win._doc_pages["guides"]
    assert win.doc_tabs.currentWidget() is page
    assert {c.guide.key for c in page._cards} == {g.key for g in ALL_GUIDES}
    assert page.select("fs") and page.btn_start.isEnabled()
    assert "Antenna pattern" in page.lbl_steps.text()


def test_guide_plays_as_an_interactive_tour_on_the_real_rows(win):
    win.resize(1500, 950)
    win.show()
    model = win.param_binding.model
    touched = ("general.system", "single_earth_station.frequency", "single_earth_station.antenna.pattern")
    before = {k: (model.get(k), model.is_pinned(k)) for k in touched}
    try:
        _play_fss_guide(win)
    finally:                                                         # the window is shared by the whole session
        for k, (v, pinned) in before.items():
            if v is None:
                win.param_binding.reset(k)
            else:
                win.param_binding.commit(k, v)
            if not pinned:
                model.unpin(k)


def _play_fss_guide(win):
    page = win.open_getting_started()
    t = page.start("fss_es")
    assert t.isVisible() and t.steps[0].key == "intro"
    assert "FSS earth station" in t.lbl_step.text()
    assert t._hole.isNull()                                          # the introduction is a centred card
    model = win.param_binding.model

    t.go([s.key for s in t.steps].index("system"))
    t.apply_suggested()                                              # system type
    assert model.get("general.system") == "SINGLE_EARTH_STATION"
    assert t.lbl_done.isVisible()

    t.go([s.key for s in t.steps].index("band"))
    assert win.current_key == "param:Other system/Earth station"
    ppage = win._param_pages[win.current_key]
    lbl = ppage._rows["single_earth_station.frequency"].widgets[0]
    assert lbl.property("guided") is True
    t._place()
    hole = t._hole
    assert not hole.isNull()
    top_left = lbl.mapTo(win, lbl.rect().topLeft())
    assert hole.contains(top_left)                                    # the cut-out is the parameter row
    assert not t.lbl_try.text().startswith("Done")
    win.param_binding.commit("single_earth_station.frequency", "3700")   # the user does the step
    assert t.lbl_try.text().startswith("Done")

    t.go([s.key for s in t.steps].index("antenna"))
    t.apply_suggested()
    assert model.get("single_earth_station.antenna.pattern") == "ITU-R S.465"
    apage = win._param_pages["param:Other system/Earth station/Antenna"]
    row = apage._rows["single_earth_station.antenna.itu_r_s_465.diameter"].widgets[0]
    assert row.property("guided") is True and not row.isHidden()

    t.finish()
    assert row.property("guided") is False                           # highlights are cleared
