from __future__ import annotations

import threading
import time
from collections.abc import Callable

from dexter_adapter_linux.wayland import config
from dexter_adapter_linux.wayland.capture import CURSOR_ON_DISPLAY, Observation
from dexter_adapter_linux.wayland.watch import CursorJudge, SentLog, TrackingLost, Verdict

from open_skydive.adapters.hyprland.ipc import HyprlandIPC


class HyprlandWatch:
    def __init__(
        self,
        ipc: HyprlandIPC,
        sent: SentLog,
        callback: Callable[[float], None],
        on_failure: Callable[[Exception], None],
    ) -> None:
        self.ipc = ipc
        self.sent = sent
        self.callback = callback
        self.on_failure = on_failure
        self.guard = threading.Lock()
        self.stopped = False
        self.failed = False
        self.judge = CursorJudge(sent)
        self.halt = threading.Event()
        self.thread = threading.Thread(target=self._run, name="hyprland-cursor-watch", daemon=True)

    def start(self) -> None:
        pos = self.ipc.cursor_pos()
        self.judge.judge(
            Observation(CURSOR_ON_DISPLAY, float(pos.x), float(pos.y), time.monotonic())
        )
        self.thread.start()

    def _run(self) -> None:
        try:
            while not self.halt.wait(config.CURSOR_POLL_S):
                pos = self.ipc.cursor_pos()
                obs = Observation(CURSOR_ON_DISPLAY, float(pos.x), float(pos.y), time.monotonic())
                verdict = self.judge.judge(obs)
                if verdict in (Verdict.USER, Verdict.LEFT_DISPLAY):
                    self.callback(obs.at)
        except Exception as error:  # noqa: BLE001
            self._report(TrackingLost(f"Hyprland cursor tracking stopped: {error}"))

    def _report(self, error: Exception) -> None:
        with self.guard:
            if self.stopped or self.failed:
                return
            self.failed = True
        self.on_failure(error)

    def stop(self) -> None:
        with self.guard:
            self.stopped = True
        self.halt.set()
        if self.thread.is_alive():
            self.thread.join(config.CHILD_STOP_WAIT_S)
