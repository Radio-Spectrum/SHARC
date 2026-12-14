"""Casca estilo estação de trabalho de engenharia (árvore, propriedades, documentos, docks).

Substitui sidebar + header + QStackedWidget por:
  - barra de ferramentas principal;
  - dock "Scenario" (árvore do projeto) à esquerda;
  - área central: abas "3D Scene" (Preview/Cesium) e "Results";
  - dock "Properties" (formulário da página) à direita;
  - docks "Messages" e "Jobs" abaixo;
  - barra de status com mensagem, progresso, ETA, túnel e SSH.

`WorkbenchMixin` define os métodos de layout do `App` (main.py): `_build_layout`,
`_init_pages`, `_switch_page`, `_refresh_sidebar_items` e afins. Os nomes dos
atributos usados pelo resto do código (`stacked_widget`, `lbl_status_msg`,
`sys_meter`, `lbl_hud_snaps`, `lbl_hud_eta`, `tray_*`, `thread_widgets`,
`lbl_tun_status`, `lbl_ssh_status`, `tab_<chave>`) foram mantidos.
"""
from __future__ import annotations

import os

import qtawesome as qta
from PySide6.QtCore import QSettings, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QAction, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDockWidget, QFrame, QHBoxLayout, QLabel, QMainWindow, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStatusBar,
    QTabWidget, QToolBar, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QMenu,
)

LAYOUT_VERSION = 3  # incrementar quando os docks mudarem (invalida layout salvo)
from ui.components.properties import (  # noqa: E402
    restructure_page, section_title, top_level_sections,
)

_SECTION_TITLES = {"configuration": "Project", "operations": "Simulation"}

# First match wins; keywords are tested against the lower-case section title.
_SECTION_GLYPHS = (
    (r"base.?station d|database", "mdi.database-outline"),
    (r"\bbs\b", "mdi.antenna"),
    (r"\bue\b", "mdi.cellphone"),
    (r"interference", "mdi.waveform"),
    (r"offline", "mdi.cloud-off-outline"),
    (r"ul / dl|channel", "mdi.swap-vertical"),
    (r"topology", "mdi.graph-outline"),
    (r"simulation", "mdi.cog-outline"),
    (r"output", "mdi.folder-open-outline"),
    (r"sweep", "mdi.table-large"),
    (r"terrain", "mdi.terrain"),
    (r"layers", "mdi.layers-outline"),
    (r"detail|perf", "mdi.speedometer"),
    (r"download", "mdi.download-outline"),
    (r"\bdata\b", "mdi.database-cog-outline"),
    (r"p619|propagation|p\.452", "mdi.signal-variant"),
    (r"geometry", "mdi.vector-square"),
    (r"antenna", "mdi.antenna"),
    (r"spectrum", "mdi.chart-bell-curve"),
    (r"criterion", "mdi.shield-check-outline"),
    (r"rays", "mdi.vector-line"),
    (r"basic|general|project", "mdi.format-list-bulleted"),
)


def section_glyph(title: str) -> str:
    import re
    low = title.lower()
    for pattern, glyph in _SECTION_GLYPHS:
        if re.search(pattern, low):
            return glyph
    return "mdi.circle-small"


def _find_owner_layout(widget):
    """Layout (em qualquer nível) que contém `widget`."""
    parent = widget.parentWidget()
    if parent is None or parent.layout() is None:
        return None
    stack = [parent.layout()]
    while stack:
        lay = stack.pop()
        for n in range(lay.count()):
            it = lay.itemAt(n)
            if it is None:
                continue
            if it.widget() is widget:
                return lay
            if it.layout() is not None:
                stack.append(it.layout())
    return None


class SectionWindow(QDockWidget):
    """Janela flutuante de parâmetros: leva a seção para fora da página
    e a devolve ao fechar."""

    def __init__(self, title, box, placeholder, owner_layout, parent):
        super().__init__(title, parent)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self._box, self._placeholder, self._layout = box, placeholder, owner_layout
        wrapper = QWidget()
        vl = QVBoxLayout(wrapper)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.addWidget(box)
        vl.addStretch(1)
        scroll = ResponsiveScrollArea()
        scroll.setWidget(wrapper)
        self.setWidget(scroll)
        box.setVisible(True)
        self._restored = False

    def restore(self):
        if self._restored:
            return
        self._restored = True
        try:
            self._layout.replaceWidget(self._placeholder, self._box)
            self._box.setParent(self._placeholder.parentWidget())
            self._box.show()
            self._placeholder.deleteLater()
        except RuntimeError:
            pass

    def closeEvent(self, ev):  # noqa: N802
        self.restore()
        super().closeEvent(ev)


class ResponsiveScrollArea(QScrollArea):
    """Área rolável que acompanha a largura do viewport (páginas de formulário)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)


# Legacy pages still built (the YAML builder reads their variables) but edited through the tree.
# Tool pages that stay as pages (file loading, station table, map layers), shown under the engine node they feed
DATA_TOOL_PAGES = {
    "database": ("Data/Station database", "Database explorer"),
    "terrain": ("Data/Terrain mesh", "Terrain and map layers"),
}
_DATA_TOOL_NODES = {node for node, _ in DATA_TOOL_PAGES.values()}
LEGACY_PARAM_PAGES = {"general", "imt", "victim", "station", "system"}

_PARAM_ICONS = {
    "Simulation": "mdi.cog-outline", "IMT network": "mdi.access-point-network",
    "Topology": "mdi.hexagon-multiple-outline", "Base station": "mdi.radio-tower",
    "User equipment": "mdi.cellphone", "Antenna": "mdi.antenna", "Spectrum": "mdi.sine-wave",
    "Link adaptation": "mdi.tune-vertical", "Other system": "mdi.satellite-variant",
    "Earth station": "mdi.satellite-uplink", "Space station": "mdi.satellite", "HAPS": "mdi.airballoon",
    "MSS space station": "mdi.satellite-variant", "MSS direct-to-device": "mdi.cellphone-wireless",
    "Propagation": "mdi.signal-distance-variant", "Data": "mdi.database",
    "Station database": "mdi.table-cog", "Terrain mesh": "mdi.terrain",
}


def param_node_icon(node: str) -> str:
    last = node.split("/")[-1]
    if last.endswith(" links"):
        return "mdi.chart-timeline-variant"
    return _PARAM_ICONS.get(last, "mdi.tune-variant")


class WorkbenchMixin:
    # ------------------------------------------------------------------
    # Layout principal
    # ------------------------------------------------------------------
    def _build_layout(self):
        self.setDockNestingEnabled(True)
        self.setTabPosition(Qt.AllDockWidgetAreas, QTabWidget.North)

        # --- Área central: documentos (3D Scene, Results) ---
        self.doc_tabs = QTabWidget()
        self.doc_tabs.setObjectName("DocTabs")
        self.doc_tabs.setDocumentMode(True)
        self.doc_tabs.setTabsClosable(False)
        self.setCentralWidget(self.doc_tabs)

        # --- Painel Properties: formulário da página selecionada ---
        self.stacked_widget = QStackedWidget()
        self.stacked_widget.setObjectName("PageStack")
        self.lbl_page_title = QLabel("General")  # legado: título mostrado no dock
        self.lbl_page_icon = QLabel()
        self.dock_properties = QDockWidget("Properties", self)
        self.dock_properties.setObjectName("DockProperties")
        props_host = QWidget()
        pl = QVBoxLayout(props_host)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        from PySide6.QtWidgets import QLineEdit
        self.prop_search = QLineEdit()
        self.prop_search.setObjectName("PropSearch")
        self.prop_search.setPlaceholderText("Search parameter…  (name, key or unit)")
        self.prop_search.setClearButtonEnabled(True)
        self.prop_search.textChanged.connect(self._on_prop_search)
        # The dock title stays "Properties" (short tab); the page context goes here.
        self.prop_crumb = QLabel("")
        self.prop_crumb.setObjectName("PropCrumb")
        self.prop_crumb.setContentsMargins(8, 4, 8, 4)
        self.prop_crumb.setStyleSheet("font-weight: 600;")
        pl.addWidget(self.prop_crumb)
        pl.addWidget(self.prop_search)
        pl.addWidget(self.stacked_widget, 1)
        self.dock_properties.setWidget(props_host)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_properties)

        self._page_widgets = {}
        self._doc_pages = {}
        self._page_sections = {}
        self._section_filter = {}
        self._section_windows = {}
        self._nav_items = {}
        self._section_icon_items = []
        self.nav_buttons = {}  # legado: mantido vazio

        self._build_toolbar()
        self._build_scenario_dock()
        self._build_bottom_docks()
        self._build_status_bar()
        self._build_ribbon_layout()
        self._refresh_chrome_icons()

    # ------------------------------------------------------------------
    # Barra de ferramentas
    # ------------------------------------------------------------------
    def _build_toolbar(self):
        tb = QToolBar("Main", self)
        tb.setObjectName("MainToolBar")
        tb.setMovable(False)
        tb.setIconSize(QSize(20, 20))
        self.addToolBar(Qt.TopToolBarArea, tb)
        self.main_toolbar = tb
        self._tb_actions = []  # (QAction, glifo, papel-de-cor)

        def add(text, glyph, slot, tip=None, role="icon"):
            act = QAction(text, self)
            act.setToolTip(tip or text)
            act.triggered.connect(slot)
            tb.addAction(act)
            self._tb_actions.append((act, glyph, role))
            return act

        add("Run", "mdi.play", self.run_simulation, "Run simulation (Ctrl+R)", "success").setShortcut("Ctrl+R")
        add("Run later", "mdi.calendar-clock", self.run_simulation_later, "Schedule the simulation for a later time")
        add("Stop", "mdi.stop", self.stop_simulation, "Stop running simulations", "danger")
        add("Validate", "mdi.check-circle-outline", self.check_scenario,
            "Check the scenario for problems before running (Ctrl+Shift+V)").setShortcut("Ctrl+Shift+V")
        tb.addSeparator()
        add("Refresh preview", "mdi.refresh", self._refresh_preview, "Refresh scene preview")
        add("Parameter sweep", "mdi.table-large", self._proxy_batch_generate,
            "Generate the parameter sweep configurations without running")
        tb.addSeparator()
        add("Results", "mdi.chart-bell-curve-cumulative",
            lambda: self._switch_page("results", "Analysis & Results"), "Go to Analysis & Results")
        add("Plot last results", "mdi.chart-timeline-variant", self.plot_last_results,
            "Plot the results of the latest finished simulation, or detect them (Ctrl+Shift+P)"
            ).setShortcut("Ctrl+Shift+P")

        # Workflow strip in the middle: Setup > Validate > Run > Results (state-aware, click to jump)
        from ui.shell.workflow_strip import WorkflowStrip
        tb.addWidget(self._stretch())
        self.workflow_strip = WorkflowStrip()
        self.workflow_strip.stage_clicked.connect(self._on_stage_clicked)
        tb.addWidget(self.workflow_strip)
        tb.addWidget(self._stretch())
        self._validated = False
        add("Theme", "mdi.theme-light-dark", self._toggle_theme_safely, "Toggle graphite / light theme")

        self.btn_help = QToolButton()
        self.btn_help.setObjectName("HelpButton")
        self.btn_help.setToolTip("Help: explains the current page and its parameters, and opens the handbook (F1)")
        self.btn_help.setFixedSize(26, 26)
        self.btn_help.setIconSize(QSize(16, 16))
        self.btn_help.setCursor(Qt.PointingHandCursor)
        self.btn_help.clicked.connect(self._toggle_help)
        tb.addWidget(self.btn_help)
        self._help_shortcut = QShortcut(QKeySequence("F1"), self)
        self._help_shortcut.activated.connect(self._toggle_help)
        self._style_help_button()

    @staticmethod
    def _stretch():
        w = QWidget()
        w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        return w

    # ------------------------------------------------------------------
    # Workflow strip (Setup > Validate > Run > Results)
    # ------------------------------------------------------------------
    def _workflow_facts(self):
        from core.workflow_status import WorkflowFacts
        from core import job_scheduler as js
        sched = getattr(self, "scheduler", None)
        jobs = list(sched.jobs) if sched is not None else []
        errors, warnings = self.problems_panel.counts()
        results = getattr(self, "tab_results", None)
        loaded = results.loaded_count() if results is not None else 0
        return WorkflowFacts(
            validated=self._validated, errors=errors, warnings=warnings,
            running=sum(1 for j in jobs if j.status == js.RUNNING),
            queued=sum(1 for j in jobs if j.status in (js.QUEUED, js.SCHEDULED)),
            completed=sum(1 for j in jobs if j.status == js.COMPLETED),
            results_loaded=loaded,
        )

    def _reset_validation(self):
        """A different scenario is now loaded (new, template, opened project): forget the previous validation."""
        self._validated = False
        if getattr(self, "problems_panel", None) is not None:
            self.problems_panel.set_issues([])
            self.dock_problems.setWindowTitle("Problems")
        self._refresh_workflow()

    def _refresh_workflow(self, *_):
        from core.workflow_status import stage_states
        strip = getattr(self, "workflow_strip", None)
        if strip is None:
            return
        strip.set_states(stage_states(self._workflow_facts()))

    def _on_stage_clicked(self, stage: str):
        from core import workflow_status as ws
        if stage == ws.VALIDATE:
            self.check_scenario()
        elif stage == ws.RUN:
            self._switch_page("runner", "Execution Engine")
        elif stage == ws.RESULTS:
            self._switch_page("results", "Analysis & Results")
        else:
            self._open_param_home()

    # ------------------------------------------------------------------
    # Start Page
    # ------------------------------------------------------------------
    def _build_start_page(self):
        from ui.shell.start_page import StartPage, start_page_enabled
        page = StartPage(recent_provider=lambda: self.projects.recent() if hasattr(self, "projects") else [])
        page.template_chosen.connect(self._on_template_chosen)
        page.blank_requested.connect(self._on_blank_scenario)
        page.open_requested.connect(lambda: self.open_project_dialog() and self._leave_start_page())
        page.recent_chosen.connect(lambda p: self.open_project(p) and self._leave_start_page())
        page.learn_requested.connect(self._open_learn)
        page.close_requested.connect(self._leave_start_page)
        self.start_page = page
        page.refresh_icons(self.tk)
        self.doc_tabs.insertTab(0, page, qta.icon("mdi.home-outline", color=self.tk["icon"]), "Start")
        self._doc_pages["start"] = page
        if start_page_enabled() and not os.environ.get("SHARC_GUI_NO_RESTORE"):
            self.doc_tabs.setCurrentWidget(page)
        else:
            self._leave_start_page()

    def open_getting_started(self, guide_key: str = ""):
        """Getting started tab: the menu of guides (one per service, plus lessons); opened on demand."""
        page = self._doc_pages.get("guides")
        if page is None:
            from ui.shell.guide_page import GettingStartedPage
            page = GettingStartedPage(self)
            self.guide_page = page
            at = self.doc_tabs.indexOf(self.start_page) + 1 if getattr(self, "start_page", None) else 0
            self.doc_tabs.insertTab(at, page, qta.icon("mdi.school-outline", color=self.tk["icon"]),
                                    "Getting started")
            self._doc_pages["guides"] = page
        self.doc_tabs.setCurrentWidget(page)
        if guide_key:
            page.select(guide_key)
        return page

    def show_start_page(self):
        self.start_page.refresh_recent()
        self.doc_tabs.setCurrentWidget(self.start_page)

    def _leave_start_page(self):
        preview = self._doc_pages.get("preview")
        if preview is not None and self.doc_tabs.currentWidget() is self.start_page:
            self.doc_tabs.setCurrentWidget(preview)

    def _on_template_chosen(self, key: str):
        from core.scenario_templates import apply_template, find_template
        tpl = find_template(key)
        if tpl is None or not self.new_project():      # asks about unsaved changes, resets the project
            return
        apply_template(tpl, system_var=self.state_model.var_system, link_var=self.state_model.var_imt_link,
                       imt_state=self.tab_imt.state)
        detail = ", ".join(f"{k}={v}" for k, v in tpl.imt.items())
        self._append_message(f"[TEMPLATE] {tpl.title}: {tpl.system}, {tpl.link}, {detail}")
        self._switch_page("preview", "Topology Preview")
        self._refresh_preview()

    def _on_blank_scenario(self):
        if self.new_project():
            self._open_param_home()
            self._leave_start_page()

    def _open_learn(self, key: str):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from ui.shell.start_page import find_learn_link
        link = find_learn_link(key)
        if link is None:
            return
        if link.kind == "guides":
            self.open_getting_started()
        elif link.kind == "tour":
            self.start_interactive_tour()
        elif link.kind == "help":
            self._toggle_help()
        elif link.kind == "handbook":
            self._open_handbook()
        elif link.kind == "url":
            QDesktopServices.openUrl(QUrl(link.target))
        elif link.kind == "manual":
            path = self._manual_path(link.target)
            if path:
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            else:
                self._append_message("[LEARN] The PDF manuals are not installed with this copy; "
                                     "see docs/manual in the repository.")
                self._open_handbook()

    @staticmethod
    def _manual_path(volume: str) -> "str | None":
        here = os.path.dirname(os.path.abspath(__file__))
        gui = os.path.dirname(os.path.dirname(os.path.dirname(here)))        # sharc/gui
        repo = os.path.dirname(os.path.dirname(gui))
        for base in (os.path.join(gui, "docs"), os.path.join(repo, "docs", "manual")):
            p = os.path.join(base, f"{volume}.pdf")
            if os.path.isfile(p):
                return p
        return None

    def _style_help_button(self):
        t = self.tk
        self.btn_help.setIcon(qta.icon("mdi.help", color=t["accent"]))
        self.btn_help.setStyleSheet(
            f"QToolButton#HelpButton {{ border: 1.5px solid {t['accent']}; border-radius: 13px; background: transparent; }}"
            f"QToolButton#HelpButton:hover {{ background: {t['accent']}33; }}")

    # ------------------------------------------------------------------
    # Painel Help (botao "?" e F1)
    # ------------------------------------------------------------------
    def _ensure_help_dock(self):
        if getattr(self, "dock_help", None) is None:
            from ui.shell.help_panel import HelpDock
            self.dock_help = HelpDock(self)
            self.addDockWidget(Qt.RightDockWidgetArea, self.dock_help)
            self.tabifyDockWidget(self.dock_properties, self.dock_help)
            self.dock_properties.raise_()
            self.dock_help.visibilityChanged.connect(lambda vis: vis and self._update_help())
        return self.dock_help

    # ------------------------------------------------------------------
    # Layout opcional em ribbon (+ Model Status)
    # ------------------------------------------------------------------
    def _build_ribbon_layout(self):
        from ui.shell.ribbon_layout import ModelStatusDock, build_ribbon_toolbar
        self.dock_model_status = ModelStatusDock(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_model_status)
        self.splitDockWidget(self.dock_properties, self.dock_model_status, Qt.Vertical)
        self.dock_model_status.hide()
        self.ribbon_toolbar, self.ribbon = build_ribbon_toolbar(self)
        self.addToolBarBreak(Qt.TopToolBarArea)
        self.addToolBar(Qt.TopToolBarArea, self.ribbon_toolbar)
        self.ribbon_toolbar.hide()
        self._layout_mode = "classic"
        if not os.environ.get("SHARC_GUI_NO_RESTORE"):
            saved = QSettings("SHARC", "GUI").value("appearance/layout", "classic")
            saved = "ribbon" if saved == "feko" else saved   # value written by older versions
            self._layout_mode = saved if saved in ("classic", "ribbon") else "classic"
        self._set_layout_mode(self._layout_mode, persist=False)

    def _set_layout_mode(self, mode, persist=True):
        ribbon = mode in ("ribbon", "feko")
        self._layout_mode = "ribbon" if ribbon else "classic"
        self.main_toolbar.setVisible(not ribbon)
        self.ribbon_toolbar.setVisible(ribbon)
        self.dock_model_status.setVisible(ribbon)
        self.dock_scenario.setWindowTitle("Items" if ribbon else "Scenario")
        self._refresh_workbench_icons()
        if persist and not os.environ.get("SHARC_GUI_NO_RESTORE"):
            QSettings("SHARC", "GUI").setValue("appearance/layout", self._layout_mode)

    def _refresh_model_status(self):
        from PySide6.QtWidgets import QApplication
        dock = self.dock_model_status
        dock.show()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            data = self.tab_preview._current_yaml()
            if not data:
                raise ValueError("No configuration generated.")
            from core.engine_scene import build_engine_scene
            build_engine_scene(data)
            ok, summary, detail = True, "Model is valid", "The engine built the scenario without errors."
        except Exception as exc:  # the engine reports what it rejected in the message
            ok, summary, detail = False, "Model has errors", f"{type(exc).__name__}: {exc}"
        finally:
            QApplication.restoreOverrideCursor()
        lines = self.messages_view.toPlainText().splitlines()[-40:]
        dock.show_result(ok, summary, detail, lines, self.tk)
        return ok

    def _hide_stale_dock_tabbars(self):
        """Qt can leave the tab bar of an earlier layout of a dock group on screen (a second 'Properties | View'
        row over the toolbar). Keep, for each set of tabs, only the bar that sits on top of its docks."""
        from PySide6.QtWidgets import QDockWidget, QTabBar
        docks = {d.windowTitle(): d for d in self.findChildren(QDockWidget) if d.isVisible() and not d.isFloating()}
        groups = {}
        for bar in self.findChildren(QTabBar):
            if bar.parent() is self and bar.isVisible() and bar.count():
                groups.setdefault(tuple(bar.tabText(i) for i in range(bar.count())), []).append(bar)
        for texts, bars in groups.items():
            if len(bars) < 2:
                continue
            tops = [docks[t].geometry().top() for t in texts if t in docks]

            def gap(bar):
                bottom = bar.geometry().bottom()
                return min((abs(top - bottom) for top in tops), default=10 ** 6)
            keep = min(bars, key=gap)
            for bar in bars:
                if bar is not keep:
                    bar.hide()

    def showEvent(self, ev):                       # noqa: N802 (Qt API)
        super().showEvent(ev)
        QTimer.singleShot(0, self._hide_stale_dock_tabbars)

    def _dock_tab(self, dock):
        """(QTabBar, index) of a tabbed dock, or (None, -1) when it is not in a tab group."""
        from PySide6.QtWidgets import QTabBar
        for bar in self.findChildren(QTabBar):
            for i in range(bar.count()):
                if bar.tabText(i) == dock.windowTitle() and bar.isVisible():
                    return bar, i
        return None, -1

    def _dock_on_top(self, dock):
        # a dock behind another tab still reports isVisible() == True
        bar, i = self._dock_tab(dock)
        return dock.isVisible() and (bar is None or bar.currentIndex() == i)

    def _raise_dock(self, dock):
        dock.show()
        bar, i = self._dock_tab(dock)
        if bar is not None:
            bar.setCurrentIndex(i)
        dock.raise_()

    def _toggle_help(self):
        dock = self._ensure_help_dock()
        if self._dock_on_top(dock):
            dock.hide()
            return
        self._raise_dock(dock)
        dock.tabs.setCurrentIndex(0)
        self._update_help()

    def _open_handbook(self, topic=None):
        dock = self._ensure_help_dock()
        self._raise_dock(dock)
        dock.open_topic(topic or "What SHARC does")

    def _update_help(self):
        dock = getattr(self, "dock_help", None)
        key = getattr(self, "current_key", None)
        if dock is None or not self._dock_on_top(dock) or key is None:
            return
        entry = self._nav_items.get(key)
        page_label = entry[0].text(0) if entry else key
        boxes = self._page_sections.get(key, [])
        idx = self._section_filter.get(key)
        shown = [boxes[idx]] if idx is not None and idx < len(boxes) else boxes
        title = section_title(boxes[idx]) if idx is not None and idx < len(boxes) else ""
        rows = []
        for box in shown:
            rows += [lbl.text() for lbl in box.findChildren(QLabel) if lbl.objectName() == "PropLabel"]
        dock.show_context(key, page_label, title, rows)

    def _apply_param_tooltips(self):
        """Hovering a parameter name shows what it means (descriptions in ui/shell/help_content.py)."""
        from ui.shell import help_content as hc
        for key, boxes in self._page_sections.items():
            for box in boxes:
                for lbl in box.findChildren(QLabel):
                    if lbl.objectName() != "PropLabel":
                        continue
                    text = hc.lookup(key, lbl.text())
                    if text:
                        raw = lbl.toolTip()
                        tip = f"{text}\n({raw})" if raw else text
                        lbl.setToolTip(tip)
                        self._tip_row_neighbours(lbl, tip)

    @staticmethod
    def _tip_row_neighbours(lbl, tip):
        """Same description over the value editor and the unit of the row, not only over the name."""
        from PySide6.QtWidgets import QGridLayout
        grid = lbl.parentWidget().layout() if lbl.parentWidget() is not None else None
        if not isinstance(grid, QGridLayout):
            return
        idx = grid.indexOf(lbl)
        if idx < 0:
            return
        row = grid.getItemPosition(idx)[0]
        for col in (1, 2):
            item = grid.itemAtPosition(row, col)
            w = item.widget() if item is not None else None
            if w is None:
                continue
            for target in [w] + w.findChildren(QWidget):
                if not target.toolTip():
                    target.setToolTip(tip)

    # ------------------------------------------------------------------
    # Árvore do cenário (dock esquerdo)
    # ------------------------------------------------------------------
    def _build_scenario_dock(self):
        self.scenario_tree = QTreeWidget()
        self.scenario_tree.setObjectName("ScenarioTree")
        self.scenario_tree.setHeaderHidden(True)
        self.scenario_tree.setIndentation(14)
        self.scenario_tree.setIconSize(QSize(16, 16))
        self.scenario_tree.setUniformRowHeights(True)
        self.scenario_tree.setMinimumWidth(220)     # node names must not be cut ("Link adapt...")
        self.scenario_tree.itemClicked.connect(self._on_tree_clicked)
        self.scenario_tree.itemDoubleClicked.connect(self._on_tree_double_clicked)
        self.scenario_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.scenario_tree.customContextMenuRequested.connect(self._on_tree_menu)
        self.scenario_tree.currentItemChanged.connect(
            lambda cur, _prev: self._on_tree_clicked(cur, 0))

        dock = QDockWidget("Scenario", self)
        dock.setObjectName("DockScenario")
        dock.setWidget(self.scenario_tree)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
                         | QDockWidget.DockWidgetClosable)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.dock_scenario = dock

    def _on_tree_double_clicked(self, item, _col):
        key, idx = item.data(0, Qt.UserRole), item.data(0, Qt.UserRole + 1)
        if key and idx is not None:
            self._open_section_window(key, idx)

    def _on_tree_menu(self, pos):
        item = self.scenario_tree.itemAt(pos)
        if item is None:
            return
        key, idx = item.data(0, Qt.UserRole), item.data(0, Qt.UserRole + 1)
        if key and idx is not None:
            menu = QMenu(self)
            menu.addAction("Open in window", lambda: self._open_section_window(key, idx))
            menu.exec(self.scenario_tree.viewport().mapToGlobal(pos))

    def _open_section_window(self, key, idx):
        """Abre os parâmetros do nó em uma janela própria."""
        boxes = self._page_sections.get(key, [])
        if idx >= len(boxes):
            return
        box = boxes[idx]
        existing = self._section_windows.get((key, idx))
        if existing is not None:
            existing.show()
            existing.raise_()
            return
        lay = _find_owner_layout(box)
        if lay is None:
            return
        placeholder = QWidget()
        lay.replaceWidget(box, placeholder)
        page_label = self._nav_items[key][0].text(0)
        title = f"{page_label} · {section_title(box)}"
        win = SectionWindow(title, box, placeholder, lay, self)
        win.setObjectName(f"SectionWindow_{key}_{idx}")
        self.addDockWidget(Qt.RightDockWidgetArea, win)
        win.setFloating(True)
        win.resize(480, 560)
        win.move(self.geometry().center().x() - 240 + 30 * len(self._section_windows),
                 self.geometry().top() + 120 + 30 * len(self._section_windows))
        win.destroyed.connect(lambda _=None, k=(key, idx): self._section_windows.pop(k, None))
        self._section_windows[(key, idx)] = win
        win.show()

    def _on_tree_clicked(self, item, _col):
        if item is None:
            return
        key = item.data(0, Qt.UserRole)
        if key:
            idx = item.data(0, Qt.UserRole + 1)
            label = item.text(0)
            if idx is not None:
                self._show_sections(key, idx, label)
            elif key != getattr(self, "current_key", None) or self._section_filter.get(key) is not None:
                self._section_filter[key] = None
                self._switch_page(key, label)
                self._show_sections(key, None, label)
            elif key in self._doc_pages:
                self.doc_tabs.setCurrentWidget(self._doc_pages[key])

    # ------------------------------------------------------------------
    # Docks inferiores: mensagens e jobs
    # ------------------------------------------------------------------
    def _build_bottom_docks(self):
        self.messages_view = QPlainTextEdit()
        self.messages_view.setObjectName("MessagesView")
        self.messages_view.setReadOnly(True)
        self.messages_view.setMaximumBlockCount(5000)
        mono = QFont("Cascadia Mono", 9)
        mono.setStyleHint(QFont.Monospace)
        self.messages_view.setFont(mono)
        from ui.shell.app_art import attach_backdrop
        attach_backdrop(self.messages_view)             # subtle Cerrado / UnB watermark

        self.dock_messages = QDockWidget("Messages", self)
        self.dock_messages.setObjectName("DockMessages")
        self.dock_messages.setWidget(self.messages_view)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.dock_messages)

        # Jobs: the simulation queue (order, parallel limit, scheduled start)
        from ui.components.jobs_panel import JobsPanel
        self.jobs_panel = JobsPanel()
        # legacy HUD tray attributes still used by monitor_simulation_status(); kept off screen
        self.tray_button = QPushButton(self)
        self.tray_button.setVisible(False)
        self.tray_frame = QFrame(self)
        self.tray_frame.setVisible(False)
        self.tray_layout = QVBoxLayout(self.tray_frame)
        self.thread_widgets = {}
        jobs = self.jobs_panel
        attach_backdrop(jobs.tree)

        self.dock_jobs = QDockWidget("Jobs", self)
        self.dock_jobs.setObjectName("DockJobs")
        self.dock_jobs.setWidget(jobs)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.dock_jobs)
        self.tabifyDockWidget(self.dock_messages, self.dock_jobs)

        # Problems: validation issues of the scenario (Validate action and the Run gate fill it)
        from ui.components.problems_panel import ProblemsPanel
        self.problems_panel = ProblemsPanel()
        self.problems_panel.jump_requested.connect(self._jump_to_issue)
        self.dock_problems = QDockWidget("Problems", self)
        self.dock_problems.setObjectName("DockProblems")
        self.dock_problems.setWidget(self.problems_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.dock_problems)
        self.tabifyDockWidget(self.dock_messages, self.dock_problems)
        self.dock_messages.raise_()

    def check_scenario(self, show: bool = True):
        """Validate the scenario now. Fills the Problems dock and returns the list of issues."""
        from core.validation import validate
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            issues = validate(self.tab_preview._current_yaml())
        finally:
            QGuiApplication.restoreOverrideCursor()
        self.problems_panel.set_issues(issues)
        errors, warnings = self.problems_panel.counts()
        self.dock_problems.setWindowTitle(f"Problems ({errors} errors, {warnings} warnings)" if issues else "Problems")
        self._validated = True
        self._refresh_workflow()
        if issues:
            from core import sound_fx
            sound_fx.play("blocked" if errors else "warning")
            self._append_message(f"[VALIDATE] {errors} error(s), {warnings} warning(s). See the Problems tab.")
            if show:
                self.dock_problems.show()
                self.dock_problems.raise_()
        else:
            self._append_message("[VALIDATE] No problems found.")
        return issues

    def plot_job_results(self, job_id: int, switch: bool = True) -> bool:
        """Locate the result folder of a job, list it in Results and (optionally) open that page."""
        from core.results_locator import find_job_results
        job = self.scheduler.job(job_id)
        if job is None:
            return False
        folder = find_job_results(job.path)
        if folder is None:
            self._append_message(f"[RESULTS] No result files found yet for {job.name}. "
                                 "If the simulator wrote them elsewhere, use Add Folder... in Results.")
            return False
        added = self.tab_results.add_result_dir(folder)
        if not added:                      # same folder as a previous run (overwrite mode): drop the cached data
            self.tab_results._schedule_update(force_refresh=True)
        self._append_message(f"[RESULTS] {job.name}: {'added' if added else 'already listed, refreshed'} {folder}")
        if switch:
            self._switch_page("results", "Analysis & Results")
        return True

    def _on_job_completed(self, job_id: int):
        """A simulation finished: its results show up in Results without the user looking for them."""
        self.plot_job_results(job_id, switch=False)

    def plot_last_results(self):
        """Ctrl+Shift+P: plot the latest finished job; with none, scan the output folders instead."""
        from core import job_scheduler as js
        done = [j for j in self.scheduler.jobs if j.status == js.COMPLETED]
        if done and self.plot_job_results(max(done, key=lambda j: j.finished or 0).id):
            return
        self.tab_results.detect_results()
        self._switch_page("results", "Analysis & Results")

    def _jump_to_issue(self, page: str, field: str):
        entry = self._nav_items.get(page)
        if entry is None:
            return
        self._switch_page(page, entry[0].text(0))

    def _append_message(self, text: str):
        if hasattr(self, "messages_view") and text:
            self.messages_view.appendPlainText(text)

    # ------------------------------------------------------------------
    # Barra de status
    # ------------------------------------------------------------------
    def _build_status_bar(self):
        sb = QStatusBar()
        sb.setObjectName("WorkbenchStatusBar")
        sb.setSizeGripEnabled(True)
        self.setStatusBar(sb)
        self.status_bar = sb

        self.lbl_status_icon = QLabel()
        self.lbl_status_icon.setFixedSize(14, 14)
        sb.addWidget(self.lbl_status_icon)
        self.lbl_status_msg = QLabel("Ready.")
        self.lbl_status_msg.setObjectName("StatusMsg")
        sb.addWidget(self.lbl_status_msg, 1)

        self.lbl_scenario = QLabel("")
        self.lbl_scenario.setObjectName("StatusPill")
        sb.addPermanentWidget(self.lbl_scenario)

        self.sys_meter = QProgressBar()
        self.sys_meter.setObjectName("HUDProgress")
        self.sys_meter.setRange(0, 100)
        self.sys_meter.setValue(0)
        self.sys_meter.setFixedSize(140, 14)
        self.sys_meter.setTextVisible(True)
        sb.addPermanentWidget(self.sys_meter)
        self.lbl_hud_snaps = QLabel("SNAPS 0/0")
        self.lbl_hud_snaps.setObjectName("HUDStat")
        self.lbl_hud_eta = QLabel("ETA --:--:--")
        self.lbl_hud_eta.setObjectName("HUDStat")
        sb.addPermanentWidget(self.lbl_hud_snaps)
        sb.addPermanentWidget(self.lbl_hud_eta)

        self.lbl_tun_status = QLabel("TUNNEL · INACTIVE")
        self.lbl_tun_status.setObjectName("StatusPill")
        self.lbl_ssh_status = QLabel("SSH · DISCONNECTED")
        self.lbl_ssh_status.setObjectName("StatusPill")
        sb.addPermanentWidget(self.lbl_tun_status)
        sb.addPermanentWidget(self.lbl_ssh_status)

    # ------------------------------------------------------------------
    # Páginas
    # ------------------------------------------------------------------
    def _init_pages(self):
        """Cria cada página e a registra na árvore do cenário."""
        section_items = {}
        deferred = []
        for key, label, Cls, icon, section in self.pages_config:
            try:
                page = Cls(self)
            except TypeError:
                page = QWidget()
                QVBoxLayout(page).addWidget(QLabel(f"Placeholder para {label}"))
            setattr(self, f"tab_{key}", page)
            if key not in ("preview", "results", "contour"):
                try:
                    restructure_page(page)
                except Exception as exc:  # a conversão nunca pode impedir a abertura
                    print(f"[workbench] restructure_page({key}) falhou: {exc}")

            if key == "preview":
                self.doc_tabs.insertTab(0, page, qta.icon(icon, color=self.tk["icon"]), "3D Scene")
                self._doc_pages[key] = page
                spec = getattr(page, "spectrum_widget", None)
                if spec is not None:
                    self.doc_tabs.insertTab(1, spec, qta.icon("mdi.chart-bell-curve", color=self.tk["icon"]),
                                            "Spectrum && Link Budget")
                self._build_legend_dock(page)
                ctl = getattr(page, "controls_panel", None)
                if ctl is not None:
                    self.dock_view = QDockWidget("View", self)
                    self.dock_view.setObjectName("DockView")
                    self.dock_view.setWidget(ctl)
                    self.addDockWidget(Qt.RightDockWidgetArea, self.dock_view)
                    self.tabifyDockWidget(self.dock_properties, self.dock_view)
                    self.dock_properties.raise_()
                    QTimer.singleShot(0, self._hide_stale_dock_tabbars)
            elif key == "results":
                self.doc_tabs.addTab(page, qta.icon(icon, color=self.tk["icon"]), "Results")
                self._doc_pages[key] = page
            elif key == "contour":
                self.doc_tabs.addTab(page, qta.icon(icon, color=self.tk["icon"]), "Protection Contour")
                self._doc_pages[key] = page
            else:
                scroll = ResponsiveScrollArea()
                scroll.setWidget(page)
                self.stacked_widget.addWidget(scroll)
                self._page_widgets[key] = scroll

            if key in self._page_widgets and key not in ("runner", "ssh"):
                self._page_sections[key] = top_level_sections(page)
            deferred.append((key, label, icon, section))

        def header(section):
            if section not in section_items:
                top = QTreeWidgetItem(self.scenario_tree, [_SECTION_TITLES.get(section, section)])
                top.setFlags(Qt.ItemIsEnabled)
                top.setExpanded(True)
                section_items[section] = top
            return section_items[section]

        # Scenario parameters: the catalog tree (every engine parameter, workflow order)
        self._build_param_tree(header("configuration"))
        for key, label, icon, section in deferred:
            if key in LEGACY_PARAM_PAGES:
                continue          # built for the YAML builder only; edited through the parameter tree
            if key in DATA_TOOL_PAGES:
                node, label = DATA_TOOL_PAGES[key]
                parent = self._param_items.get(node) or self._param_items.get("Data") or header(section)
            else:
                parent = header(section)
            item = QTreeWidgetItem(parent, [label])
            item.setData(0, Qt.UserRole, key)
            item.setIcon(0, qta.icon(icon, color=self.tk["icon"]))
            self._nav_items[key] = (item, icon)
            if key in self._page_sections:
                secs = self._page_sections[key]
                if len(secs) > 1:
                    for idx, box in enumerate(secs):
                        full = section_title(box)
                        short = full.split(" (")[0] if len(full) > 24 else full
                        child = QTreeWidgetItem(item, [short])
                        child.setToolTip(0, full)
                        glyph = section_glyph(full)
                        child.setIcon(0, qta.icon(glyph, color=self.tk["icon"]))
                        self._section_icon_items.append((child, glyph))
                        child.setData(0, Qt.UserRole, key)
                        child.setData(0, Qt.UserRole + 1, idx)

        self._add_sweep_item()
        self._apply_param_tooltips()
        self.scenario_tree.expandAll()
        for key in DATA_TOOL_PAGES:            # long tool pages: sections listed on demand, not on startup
            if key in self._nav_items:
                self._nav_items[key][0].setExpanded(False)
        self._refresh_param_tree()
        self._build_start_page()
        self._refresh_workflow()
        self.doc_tabs.currentChanged.connect(self._on_doc_tab_changed)
        self._resize_default_docks()
        self._default_dock_state = self.saveState(LAYOUT_VERSION)
        self._restore_workbench_layout()
        QTimer.singleShot(0, self._resize_default_docks)

    def _build_legend_dock(self, preview):
        """Detached window with the colour scales the 3D view is showing (gain lobes, heat maps)."""
        from ui.components.legend_panel import LegendPanel
        self.legend_panel = LegendPanel()
        self.dock_legend = QDockWidget("Legend", self)
        self.dock_legend.setObjectName("DockLegend")
        self.dock_legend.setWidget(self.legend_panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_legend)
        self.dock_legend.setFloating(True)
        self.dock_legend.hide()
        self._legend_placed = False
        self._legends_hidden = False        # user hid the legends (toolbar, K key or the dock's own close button)
        self._legend_auto = False           # True while the code itself shows or hides the dock
        embed = getattr(preview, "_cesium_embed", None)
        if embed is not None:
            embed.bridge.legend_changed.connect(self._on_legend_changed)
            embed.bridge.legends_visible_changed.connect(self._on_legends_visible)
            self.dock_legend.visibilityChanged.connect(self._on_legend_dock_visibility)
            self._build_preview_panels(embed.bridge, preview)

    def _build_preview_panels(self, bridge, preview=None):
        """PSD / CDF plots (tab next to Messages and Jobs) and the link-budget window of the clicked link."""
        from ui.components.preview_panels import LinkBudgetPanel, PlotsPanel
        self.plots_panel = PlotsPanel()
        self.dock_plots = QDockWidget("Plots", self)
        self.dock_plots.setObjectName("DockPlots")
        self.dock_plots.setWidget(self.plots_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.dock_plots)
        self.tabifyDockWidget(self.dock_messages, self.dock_plots)
        bridge.screenshot_saved.connect(self._on_screenshot_saved)
        # the plots come from the engine snapshot of the scene (core/engine_maps), not from the 3D view
        runner = getattr(preview, "engine_maps", None)
        if runner is not None:
            runner.result_ready.connect(self.plots_panel.set_engine)
            runner.state_changed.connect(self.plots_panel.set_state)
            if runner.result is not None:
                self.plots_panel.set_engine(runner.result)
        style = getattr(preview, "heat_style", None)
        if style is not None:
            self.plots_panel.set_threshold(style.threshold_on, style.threshold_db)
        self.plots_panel.refresh_theme(self.tk)

        self.link_panel = LinkBudgetPanel()
        self.dock_link = QDockWidget("Link budget", self)
        self.dock_link.setObjectName("DockLinkBudget")
        self.dock_link.setWidget(self.link_panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_link)
        self.dock_link.setFloating(True)
        self.dock_link.hide()
        bridge.link_selected.connect(self._on_link_selected)

    def _on_screenshot_saved(self, path):
        """Tell the user where the 3D screenshot went (Messages, status bar and a clickable folder link)."""
        import os
        self._safe_log(f"[3D] Screenshot saved: {path}")
        self.statusBar().showMessage(f"Screenshot saved: {path}", 12000)
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            if not os.environ.get("SHARC_GUI_NO_RESTORE"):          # open the folder in Explorer, selecting nothing
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))
        except Exception:  # noqa: BLE001 - convenience only
            pass

    def _on_link_selected(self, payload):
        self.link_panel.set_payload(payload)
        if self.link_panel.link:
            self.dock_link.show()
            self.dock_link.adjustSize()
            if not getattr(self, "_link_placed", False):
                from PySide6.QtCore import QPoint
                self._link_placed = True
                self.dock_link.move(self.doc_tabs.mapToGlobal(QPoint(70, 120)))

    def _set_legend_dock(self, visible):
        tab = getattr(self, "tab_preview", None)
        if visible and tab is not None and tab.godot_active():
            visible = False                         # the CesiumJS legend never shows over the Godot view
        self._legend_auto = True
        try:
            self.dock_legend.setVisible(visible)
        finally:
            self._legend_auto = False

    def _on_legends_visible(self, on):
        self._legends_hidden = not on
        self._set_legend_dock(bool(on and self.legend_panel.items))

    def _on_legend_dock_visibility(self, visible):
        if not visible and not self._legend_auto and self.legend_panel.items:
            self._legends_hidden = True            # closed with the dock's own button: stay closed until the toolbar shows it again

    def _on_legend_changed(self, payload):
        self.legend_panel.set_payload(payload)
        if not self.legend_panel.items or self._legends_hidden:
            self._set_legend_dock(False)
            return
        # The colour bars are drawn inside the 3D view; this detached window only opens on request
        # (View > Legend), never by itself.
        if not self.dock_legend.isVisible():
            return
        self.dock_legend.adjustSize()
        if not self._legend_placed:                         # first time: bottom-left of the 3D scene
            from PySide6.QtCore import QPoint
            self._legend_placed = True
            self.dock_legend.move(self.doc_tabs.mapToGlobal(QPoint(70, max(60, self.doc_tabs.height() - 330))))

    def _on_doc_tab_changed(self, index):
        page = self.doc_tabs.widget(index)
        # Results needs room for its controls and plot: give the width back to the
        # centre while it is open, and restore the Properties width on leaving.
        on_results = page is getattr(self, "tab_results", None)
        if on_results and not getattr(self, "_props_width_before_results", None):
            self._props_width_before_results = self.dock_properties.width()
            self.resizeDocks([self.dock_properties], [320], Qt.Horizontal)
        elif not on_results and getattr(self, "_props_width_before_results", None):
            self.resizeDocks([self.dock_properties], [self._props_width_before_results], Qt.Horizontal)
            self._props_width_before_results = None
        if page is getattr(self, "tab_preview", None):
            try:
                self.tab_preview.refresh()
            except Exception as exc:  # preview não deve derrubar a casca
                print(f"[workbench] preview refresh falhou: {exc}")

    def _resize_default_docks(self):
        self.resizeDocks([self.dock_scenario], [230], Qt.Horizontal)
        self.resizeDocks([self.dock_properties], [520], Qt.Horizontal)
        self.resizeDocks([self.dock_messages], [230], Qt.Vertical)

    def _on_prop_search(self, text):
        """Filtra as linhas de parâmetros da página atual."""
        from ui.components.properties import filter_sections
        key = getattr(self, "current_key", None)
        page = getattr(self, "_param_pages", {}).get(key)
        if page is not None:
            page.filter(text)
            return
        filter_sections(self._page_sections.get(key, []), text)

    def _show_sections(self, key, idx, label):
        """Mostra só a seção `idx` da página (None = todas), como num painel de propriedades."""
        self._section_filter[key] = idx
        parent_item = self._nav_items.get(key, (None, None))[0]
        page_label = parent_item.text(0) if parent_item is not None else label
        for i, box in enumerate(self._page_sections.get(key, [])):
            box.setVisible(idx is None or i == idx)
        if idx is not None:
            self._switch_page(key, page_label, keep_filter=True)
            self.prop_crumb.setText(f"{page_label}  ›  {label}")

    @Slot(str, str)
    def _switch_page(self, key, label_text, keep_filter=False):
        """Documentos (3D Scene, Results) viram aba central; o resto abre em Properties."""
        self.current_key = key
        self._update_help()
        self.lbl_page_title.setText(label_text)
        if getattr(self, "workflow_strip", None) is not None:
            from ui.shell.workflow_strip import stage_for_page
            self.workflow_strip.set_current(stage_for_page(key))
        if hasattr(self, "prop_search") and self.prop_search.text():
            self.prop_search.clear()
        entry = self._nav_items.get(key)
        if entry:
            item, _icon = entry
            self.scenario_tree.blockSignals(True)
            self.scenario_tree.setCurrentItem(item)
            self.scenario_tree.blockSignals(False)

        doc = self._doc_pages.get(key)
        if doc is not None:
            self.doc_tabs.setCurrentWidget(doc)
            return
        widget = self._page_widgets.get(key)
        if widget is not None:
            self.stacked_widget.setCurrentWidget(widget)
            self.prop_crumb.setText(label_text)
            self.dock_properties.show()
            self.dock_properties.raise_()

    def _refresh_sidebar_items(self):
        visible = self._get_visible_page_keys()
        for key, (item, _icon) in self._nav_items.items():
            if key.startswith("param:") or key in LEGACY_PARAM_PAGES:
                continue          # the parameter tree follows the engine's own visibility rules
            item.setHidden(key not in visible)

    # ------------------------------------------------------------------
    # Parameter tree (core/params): one node per group of engine parameters
    # ------------------------------------------------------------------
    def _build_param_tree(self, header):
        from core.params.binding import ParamBinding
        from core.params.catalog import nodes, specs_of
        from ui.params.param_page import ParamPage
        self.param_binding = ParamBinding(self)
        model = self.param_binding.model
        self._param_items = {}
        self._param_icon_items = []
        self._param_pages = {}
        self._param_node_specs = {}
        for node in nodes():
            parts = node.split("/")
            parent = header
            for depth in range(1, len(parts) + 1):
                sub = "/".join(parts[:depth])
                item = self._param_items.get(sub)
                if item is None:
                    item = QTreeWidgetItem(parent, [parts[depth - 1]])
                    item.setToolTip(0, " › ".join(parts[:depth]))
                    glyph = param_node_icon(sub)
                    item.setIcon(0, qta.icon(glyph, color=self.tk["icon"]))
                    self._param_icon_items.append((item, glyph))
                    item.setFlags(Qt.ItemIsEnabled)       # selectable only when it has a page
                    self._param_items[sub] = item
                parent = item
            key = f"param:{node}"
            page = ParamPage(model, node, commit=self.param_binding.commit)
            page.error.connect(lambda msg: self.statusBar().showMessage(msg, 6000))
            self.stacked_widget.addWidget(page)
            self._page_widgets[key] = page
            self._param_pages[key] = page
            self._param_node_specs[node] = [s.key for s in specs_of(node)]
            item = self._param_items[node]
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            item.setData(0, Qt.UserRole, key)
            self._nav_items[key] = (item, param_node_icon(node))
        self._param_refresh_pending = False
        model.subscribe(self._schedule_param_tree_refresh)

    def _open_param_home(self):
        """First page of the scenario: Simulation in the parameter tree (legacy General page as fallback)."""
        if "param:Simulation" in getattr(self, "_page_widgets", {}):
            self._switch_page("param:Simulation", "Simulation")
        else:
            self._switch_page("general", "General Settings")

    def _schedule_param_tree_refresh(self, *_):
        if not self._param_refresh_pending:
            self._param_refresh_pending = True
            QTimer.singleShot(0, self._refresh_param_tree)

    def _refresh_param_tree(self):
        """Hide nodes whose parameters the engine does not read for the current choices."""
        self._param_refresh_pending = False
        model = self.param_binding.model
        shown = {node: any(model.visible(k) for k in keys) for node, keys in self._param_node_specs.items()}
        for sub, item in self._param_items.items():
            visible = any(v for node, v in shown.items() if node == sub or node.startswith(sub + "/"))
            if sub == "Data" or sub in _DATA_TOOL_NODES:
                visible = True    # also holds the Database and Terrain tool pages
            item.setHidden(not visible)

    def _add_sweep_item(self):
        """Simulation > Parameter sweep: the sweep section of the legacy General page."""
        secs = self._page_sections.get("general", [])
        idx = next((i for i, b in enumerate(secs) if "sweep" in section_title(b).lower()), None)
        parent = self._param_items.get("Simulation")
        if idx is None or parent is None:
            return
        item = QTreeWidgetItem(parent, ["Parameter sweep"])
        item.setIcon(0, qta.icon("mdi.chart-timeline-variant", color=self.tk["icon"]))
        item.setData(0, Qt.UserRole, "general")
        item.setData(0, Qt.UserRole + 1, idx)
        self._nav_items["general"] = (item, "mdi.chart-timeline-variant")

    def _toggle_sidebar(self):
        self.dock_scenario.setVisible(not self.dock_scenario.isVisible())

    def _toggle_simulation_tray(self):
        self.dock_jobs.show()
        self.dock_jobs.raise_()

    # ------------------------------------------------------------------
    # Ícones, menu View e persistência do layout
    # ------------------------------------------------------------------
    def _refresh_workbench_icons(self):
        t = self.tk
        for act, glyph, role in getattr(self, "_tb_actions", []):
            act.setIcon(qta.icon(glyph, color=t.get(role, t["icon"])))
        for key, (item, icon) in getattr(self, "_nav_items", {}).items():
            item.setIcon(0, qta.icon(icon, color=t["icon"]))
        for item, glyph in getattr(self, "_section_icon_items", []) + getattr(self, "_param_icon_items", []):
            item.setIcon(0, qta.icon(glyph, color=t["icon"]))
        if getattr(self, "btn_help", None) is not None:
            self._style_help_button()
        if getattr(self, "ribbon", None) is not None:
            self.ribbon.refresh_icons(t)
            self.ribbon_toolbar.setStyleSheet(self.ribbon.stylesheet(t))
        for themed in (getattr(self, "workflow_strip", None), getattr(self, "start_page", None),
                       getattr(self, "jobs_panel", None), getattr(self, "problems_panel", None),
                       getattr(self, "tab_results", None)):
            refresh = getattr(themed, "refresh_icons", None)
            if refresh is not None:
                refresh(t)

    def _populate_view_menu(self, m_view: QMenu):
        """Adiciona ao menu View os atalhos dos docks e o reset do layout."""
        act_start = QAction("Start Page", self)
        act_start.triggered.connect(self.show_start_page)
        m_view.addAction(act_start)
        m_view.addSeparator()
        for dock in (self.dock_scenario, self.dock_properties, getattr(self, "dock_view", None),
                     self.dock_messages, self.dock_jobs):
            if dock is not None:
                m_view.addAction(dock.toggleViewAction())
        m_view.addSeparator()
        m_layout = m_view.addMenu("Layout")
        for mode, text in (("classic", "Classic"), ("ribbon", "Ribbon")):
            a = QAction(text, self)
            a.triggered.connect(lambda _=False, m=mode: self._set_layout_mode(m))
            m_layout.addAction(a)
        m_view.addSeparator()
        act = QAction("Reset Layout", self)
        act.triggered.connect(self._reset_workbench_layout)
        m_view.addAction(act)

    def _reset_workbench_layout(self):
        state = getattr(self, "_default_dock_state", None)
        if state:
            self.restoreState(state, LAYOUT_VERSION)
            for dock in (self.dock_scenario, self.dock_properties, getattr(self, "dock_view", None),
                         self.dock_messages, self.dock_jobs):
                if dock is not None:
                    dock.show()
            self._resize_default_docks()

    def _restore_workbench_layout(self):
        if os.environ.get("SHARC_GUI_NO_RESTORE"):
            return
        s = QSettings("SHARC", "GUI")
        geo, state = s.value("workbench/geometry"), s.value("workbench/state")
        if geo:
            self.restoreGeometry(geo)
        if state:
            self.restoreState(state, LAYOUT_VERSION)
        self._set_layout_mode(self._layout_mode, persist=False)

    def closeEvent(self, event):  # noqa: N802 (Qt override)
        if not os.environ.get("SHARC_GUI_NO_RESTORE"):
            s = QSettings("SHARC", "GUI")
            s.setValue("workbench/geometry", self.saveGeometry())
            s.setValue("workbench/state", self.saveState(LAYOUT_VERSION))
        tray = getattr(self, "tray", None)
        interactive = not os.environ.get("SHARC_GUI_NO_RESTORE")        # tests and screenshots never prompt
        if tray is not None and interactive and tray.available and not tray._quitting:
            choice = tray.close_choice()
            event.ignore()
            if choice == "minimize":
                tray.hide_to_tray()
            elif choice == "quit":
                tray.quit()                    # asks first when simulations would be interrupted
            return
        if tray is not None and tray.should_hide():
            # Simulations are still running: keep SHARC alive in the system tray.
            event.ignore()
            tray.hide_to_tray()
            return
        super().closeEvent(event)

