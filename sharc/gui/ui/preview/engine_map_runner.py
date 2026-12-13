"""Runs `core.engine_maps.victim_inr_map` off the GUI thread and hands the result to the 3D view.

The map needs one engine snapshot plus the engine coupling loss over a grid (a few seconds), so it is computed in a
worker thread after the scene is drawn. Requests are debounced; a result that belongs to older parameters is
dropped.
"""
from __future__ import annotations

import json
import threading
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QObject, QTimer, Signal


class EngineMapRunner(QObject):
    finished = Signal(int, object)        # generation, result dict
    state_changed = Signal(str)           # "computing" | "ready" | reason it is not available
    result_ready = Signal(object)         # the current result only (stale generations are dropped)

    def __init__(self, send_js: Callable[[str], None], parent=None, delay_ms: int = 700):
        super().__init__(parent)
        self._send_js = send_js
        self._gen = 0
        self._pending: Optional[Dict[str, Any]] = None
        self._last_key = None
        self.result: Optional[Dict[str, Any]] = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delay_ms)
        self._timer.timeout.connect(self._start)
        self.finished.connect(self._on_finished)

    def request(self, data: Dict[str, Any]) -> None:
        """New parameters: compute again (after the debounce), unless they did not change."""
        key = json.dumps(data, sort_keys=True, default=str)
        if key == self._last_key:
            if self.result is not None:            # same parameters: the page may have reloaded, send it again
                self._push(self.result)
            return
        self._last_key = key
        self._pending = data
        self._timer.start()

    def _start(self) -> None:
        data, self._pending = self._pending, None
        if data is None:
            return
        self._gen += 1
        gen = self._gen
        self.state_changed.emit("computing")

        def work():
            from core import engine_maps
            try:
                res = engine_maps.victim_inr_map(data)
            except Exception as exc:  # noqa: BLE001 - reported, never raised in a thread
                res = {"unavailable": f"{type(exc).__name__}: {exc}"}
            self.finished.emit(gen, res)

        threading.Thread(target=work, name="sharc-engine-map", daemon=True).start()

    def _on_finished(self, gen: int, res: Dict[str, Any]) -> None:
        if gen != self._gen:
            return
        self.result = res
        self._push(res)
        self.result_ready.emit(res)
        self.state_changed.emit("ready" if res.get("maps") else str(res.get("unavailable", "not available")))

    def _push(self, res: Dict[str, Any]) -> None:
        self._send_js(f"window.setEngineMap && setEngineMap({json.dumps(json.dumps(res))});")
