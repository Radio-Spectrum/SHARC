"""Interactive tour: steps resolve to real widgets, the overlay walks the pages and detects the user's action."""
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


def test_every_step_target_exists_in_the_window(win):
    from ui.shell.tour import _resolve, build_steps
    keys = {k for k, *_ in win.pages_config} | set(win._page_widgets) | set(win._doc_pages)
    for step in build_steps():
        if step.target:
            assert _resolve(win, step.target) is not None, f"{step.key}: no widget for {step.target}"
        if step.page:
            assert step.page in keys, f"{step.key}: unknown page {step.page}"
        if step.watch:
            assert hasattr(_resolve(win, step.watch), "value_changed")


def test_tour_walks_and_detects_the_system_choice(win):
    from ui.shell import tour
    before = tour.tour_done()
    win.resize(1500, 900)
    win.show()
    t = win.start_interactive_tour()
    assert t.index == 0 and t.isVisible()
    for _ in range(2):
        t._next()
    assert t.steps[t.index].key == "system" and win.current_key == "param:Simulation"
    other = "HAPS" if win.param_binding.model.get("general.system") != "HAPS" else "MSS_SS"
    win.param_binding.commit("general.system", other)  # the user does the step
    assert t.lbl_try.text().startswith("Done")
    while t.index < len(t.steps) - 1:
        t._next()
    assert t.btn_next.text() == "Finish"
    t.chk_never.setChecked(False)                      # "do not offer again" unticked: nothing is stored
    t.finish()
    assert tour.tour_done() == before                  # unticked: the setting is left as it was
