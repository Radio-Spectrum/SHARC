"""Table of the base stations of a database: switch each on/off and pick its antenna type.

The table only edits a `DatabaseOverrides` (see core/database_overrides.py); the original file is
never touched. `changed` fires after any edit so the owner can persist the overrides and redraw.
"""
from __future__ import annotations

from typing import List, Optional

import pandas as pd
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from core.database_overrides import (
    ANTENNA_PRESETS, DatabaseOverrides, enabled_count, has_antenna_columns, preset_name_of,
)

COLS = ["On", "#", "Latitude", "Longitude", "Azimuth", "Height", "Antenna type", "Rows", "Cols", "Downtilt"]
_MAX_ROWS = 5000        # a table this long is already unusable for hand editing


class StationTable(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._df: Optional[pd.DataFrame] = None
        self._ov = DatabaseOverrides()
        self._busy = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        bar = QHBoxLayout()
        self.lbl = QLabel("")
        bar.addWidget(self.lbl, 1)
        for text, fn in (("Enable selected", lambda: self._set_selected(True)),
                         ("Disable selected", lambda: self._set_selected(False)),
                         ("Enable all", lambda: self._set_all(True)),
                         ("Disable all", lambda: self._set_all(False))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            bar.addWidget(b)
        lay.addLayout(bar)

        bar2 = QHBoxLayout()
        self.preset_box = QComboBox()
        self.preset_box.addItems([n for n in ANTENNA_PRESETS if n != "From file"])
        self.btn_apply = QPushButton("Apply antenna to selected")
        self.btn_apply.clicked.connect(self._apply_preset_selected)
        self.btn_reset = QPushButton("Reset antenna")
        self.btn_reset.clicked.connect(self._reset_selected)
        bar2.addWidget(QLabel("Antenna type"))
        bar2.addWidget(self.preset_box)
        bar2.addWidget(self.btn_apply)
        bar2.addWidget(self.btn_reset)
        bar2.addStretch(1)
        lay.addLayout(bar2)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(240)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.table)

    # ----------------------------------------------------------------- data
    def set_data(self, df: Optional[pd.DataFrame], overrides: DatabaseOverrides) -> None:
        self._df = df
        self._ov = overrides
        self._rebuild()

    def overrides(self) -> DatabaseOverrides:
        return self._ov

    def _can_edit_antenna(self) -> bool:
        return self._df is not None and has_antenna_columns(self._df)

    def _rebuild(self) -> None:
        self._busy = True
        try:
            df = self._df
            t = self.table
            t.setRowCount(0)
            can = self._can_edit_antenna()
            for w in (self.preset_box, self.btn_apply, self.btn_reset):
                w.setEnabled(can)
                w.setToolTip("" if can else "The database has no antenna columns "
                             "(n_rows, n_columns, beamforming_gain, element_max_g, tx_power, sub_num_rows, downtilt).")
            if df is None or df.empty:
                self.lbl.setText("No stations.")
                return
            shown = df.iloc[:_MAX_ROWS]
            t.setRowCount(len(shown))
            for i in range(len(shown)):
                self._fill_row(i, shown.iloc[i])
            t.resizeColumnsToContents()
            self._update_label()
        finally:
            self._busy = False

    def _fill_row(self, i: int, row: pd.Series) -> None:
        t = self.table
        on = QTableWidgetItem()
        on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        on.setCheckState(Qt.Unchecked if i in self._ov.disabled else Qt.Checked)
        t.setItem(i, 0, on)
        eff = row.copy()
        for col, val in self._ov.antenna.get(i, {}).items():
            eff[col] = val

        def cell(col_idx: int, value, fmt="{}"):
            blank = value is None or (isinstance(value, float) and pd.isna(value))
            it = QTableWidgetItem("" if blank else fmt.format(value))
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            t.setItem(i, col_idx, it)

        cell(1, i + 1)
        cell(2, row.get("latitude"), "{:.5f}")
        cell(3, row.get("longitude"), "{:.5f}")
        cell(4, row.get("azimute"), "{:g}")
        cell(5, row.get("altura"), "{:g}")
        if self._can_edit_antenna():
            cell(6, preset_name_of(eff) if i in self._ov.antenna else "From file")
            cell(7, eff.get("n_rows"), "{:g}")
            cell(8, eff.get("n_columns"), "{:g}")
            cell(9, eff.get("downtilt"), "{:g}")
        else:
            for c in (6, 7, 8, 9):
                cell(c, "-")
        dim = i in self._ov.disabled
        for c in range(1, len(COLS)):
            it = t.item(i, c)
            if it is not None:
                f = it.font()
                f.setStrikeOut(dim)
                it.setFont(f)

    def _update_label(self) -> None:
        total = 0 if self._df is None else len(self._df)
        on = enabled_count(total, self._ov)
        edited = len(self._ov.antenna)
        self.lbl.setText(f"{on} of {total} stations on" + (f", {edited} with edited antenna" if edited else ""))

    # --------------------------------------------------------------- edits
    def _row_ids(self, selected_only: bool) -> List[int]:
        if self._df is None:
            return []
        if not selected_only:
            return list(range(min(len(self._df), _MAX_ROWS)))
        return sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._busy or item.column() != 0:
            return
        row = item.row()
        self._ov.set_enabled(row, item.checkState() == Qt.Checked)
        self._busy = True
        try:
            self._fill_row(row, self._df.iloc[row])
        finally:
            self._busy = False
        self._after_edit()

    def _set_selected(self, enabled: bool) -> None:
        self._bulk(self._row_ids(True), enabled)

    def _set_all(self, enabled: bool) -> None:
        total = 0 if self._df is None else len(self._df)      # every station, not just the rows shown
        self._bulk(list(range(total)), enabled)

    def _bulk(self, rows: List[int], enabled: bool) -> None:
        for r in rows:
            self._ov.set_enabled(r, enabled)
        self._rebuild()
        self._after_edit()

    def _apply_preset_selected(self) -> None:
        preset = ANTENNA_PRESETS.get(self.preset_box.currentText())
        for r in self._row_ids(True):
            self._ov.set_antenna(r, preset)
        self._rebuild()
        self._after_edit()

    def _reset_selected(self) -> None:
        for r in self._row_ids(True):
            self._ov.set_antenna(r, None)
        self._rebuild()
        self._after_edit()

    def _after_edit(self) -> None:
        self._update_label()
        self.changed.emit()
