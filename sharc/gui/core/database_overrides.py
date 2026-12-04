"""Per-station edits of a base-station database: switch stations on/off and change their antenna.

The engine reads every row of the database as one base station and one array antenna
(`AntennaParamsFromFile`: n_rows, n_columns, beamforming_gain, element_max_g, tx_power,
sub_num_rows, downtilt). It has no per-row "enabled" flag and no per-row element pattern, so:

* a station that is OFF is simply left out of a derived copy of the file;
* a station's antenna "type" is its array configuration (rows x columns, beamforming gain, ...),
  written into the same columns of that copy.

The original file is never modified. `materialize()` writes the derived copy (named by content hash,
so the same edits always give the same file) and returns its path for the YAML's
`database_file_name`.
"""
from __future__ import annotations

import hashlib
import math
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

import pandas as pd

ANTENNA_COLUMNS = ("n_rows", "n_columns", "beamforming_gain", "element_max_g",
                   "tx_power", "sub_num_rows", "downtilt")
SITE_COLUMNS = ("latitude", "longitude", "azimute", "altura")
# Element gain of the M.2101 element in the engine defaults (`ParametersAntennaImt`).
DEFAULT_ELEMENT_GAIN_DBI = 5.0


def array_preset(n_rows: int, n_columns: int) -> Dict[str, float]:
    """Antenna columns of an n_rows x n_columns array with ideal beamforming gain.

    tx_power and downtilt are not part of the antenna type: they stay as in the file.
    """
    return {
        "n_rows": n_rows,
        "n_columns": n_columns,
        "beamforming_gain": round(10 * math.log10(n_rows * n_columns), 2),
        "element_max_g": DEFAULT_ELEMENT_GAIN_DBI,
        "sub_num_rows": 1,
    }


ANTENNA_PRESETS: Dict[str, Optional[Dict[str, float]]] = {
    "From file": None,
    "Array 1x1": array_preset(1, 1),
    "Array 2x2": array_preset(2, 2),
    "Array 4x4": array_preset(4, 4),
    "Array 4x8": array_preset(4, 8),
    "Array 8x8": array_preset(8, 8),
    "Array 16x16": array_preset(16, 16),
}


@dataclass
class DatabaseOverrides:
    """Edits keyed by the row's position in the original file (0-based, after the header)."""

    disabled: Set[int] = field(default_factory=set)
    antenna: Dict[int, Dict[str, float]] = field(default_factory=dict)

    def is_empty(self) -> bool:
        return not self.disabled and not self.antenna

    def set_enabled(self, row: int, enabled: bool) -> None:
        (self.disabled.discard if enabled else self.disabled.add)(row)

    def set_antenna(self, row: int, values: Optional[Dict[str, float]]) -> None:
        if values:
            self.antenna[row] = dict(values)
        else:
            self.antenna.pop(row, None)

    def to_json(self) -> dict:
        return {"disabled": sorted(self.disabled),
                "antenna": {str(k): v for k, v in sorted(self.antenna.items())}}

    @staticmethod
    def from_json(data: Optional[dict]) -> "DatabaseOverrides":
        data = data or {}
        return DatabaseOverrides(
            disabled={int(i) for i in data.get("disabled", [])},
            antenna={int(k): dict(v) for k, v in (data.get("antenna") or {}).items()},
        )


def read_table(path: str, delimiter: str = ",") -> pd.DataFrame:
    """The database as the engine reads it (columns stripped and lower-cased)."""
    if path.lower().endswith(".xlsx"):
        df = pd.read_excel(path)
    else:
        df = pd.read_csv(path, delimiter=delimiter.encode().decode("unicode_escape"))
    df.columns = df.columns.str.strip().str.lower()
    return df.reset_index(drop=True)


def has_antenna_columns(df: pd.DataFrame) -> bool:
    return all(c in df.columns for c in ANTENNA_COLUMNS)


def apply_overrides(df: pd.DataFrame, ov: DatabaseOverrides) -> pd.DataFrame:
    """Derived table: antenna edits applied, disabled rows dropped (index reset)."""
    out = df.copy()
    for row, values in ov.antenna.items():
        if row not in out.index:
            continue
        for col, val in values.items():
            if col in out.columns:
                out[col] = out[col].astype(float) if col not in ("n_rows", "n_columns", "sub_num_rows") \
                    else out[col]
                out.at[row, col] = val
    keep = [i for i in out.index if i not in ov.disabled]
    return out.loc[keep].reset_index(drop=True)


def materialize(path: str, delimiter: str, ov: DatabaseOverrides, dest_dir: str) -> str:
    """Write the derived copy of the database and return its path (the original if no edits).

    Raises ValueError when every station is switched off.
    """
    if ov.is_empty():
        return path
    df = read_table(path, delimiter)
    derived = apply_overrides(df, ov)
    if derived.empty:
        raise ValueError("All base stations of the database are switched off.")
    payload = derived.to_csv(index=False)
    tag = hashlib.sha1(
        (os.path.abspath(path) + str(os.path.getmtime(path)) + payload).encode("utf-8")).hexdigest()[:12]
    os.makedirs(dest_dir, exist_ok=True)
    out = os.path.join(dest_dir, f"{os.path.splitext(os.path.basename(path))[0]}_edited_{tag}.csv")
    if not os.path.isfile(out):
        derived.to_csv(out, index=False)
    return out


def enabled_count(total_rows: int, ov: DatabaseOverrides) -> int:
    return total_rows - len({i for i in ov.disabled if 0 <= i < total_rows})


def preset_name_of(row: pd.Series) -> str:
    """Name of the preset whose array matches this row, else 'Custom' / 'From file'."""
    for name, preset in ANTENNA_PRESETS.items():
        if preset and all(abs(float(row[c]) - float(v)) < 1e-6 for c, v in preset.items() if c in row):
            return name
    return "Custom"


def rows_summary(df: pd.DataFrame, ov: DatabaseOverrides) -> List[dict]:
    """One dict per original row for the station table."""
    out = []
    for i, row in df.iterrows():
        rec = {"row": int(i), "enabled": i not in ov.disabled}
        for c in SITE_COLUMNS:
            rec[c] = row.get(c)
        eff = row.copy()
        for col, val in ov.antenna.get(int(i), {}).items():
            eff[col] = val
        for c in ANTENNA_COLUMNS:
            rec[c] = eff.get(c)
        rec["edited"] = int(i) in ov.antenna
        out.append(rec)
    return out
