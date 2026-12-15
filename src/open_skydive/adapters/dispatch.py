from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal, Slot

STOP_WINDOW_S = 1.0


class MainThreadCalls(QObject):
    requested = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.requested.connect(self.run)
        self.closed = False

    def post(self, call: Callable[[], None]) -> None:
        self.requested.emit(call)

    @Slot(object)
    def run(self, call: Callable[[], None]) -> None:
        if not self.closed:
            call()


class DoublePressGate:
    def __init__(
        self,
        clock: Callable[[], float],
        fired: Callable[[], None],
        window_s: float = STOP_WINDOW_S,
    ) -> None:
        self.clock = clock
        self.fired = fired
        self.window_s = window_s
        self.first_press_at: float | None = None

    def press(self) -> None:
        now = self.clock()
        if self.first_press_at is not None and now - self.first_press_at <= self.window_s:
            self.first_press_at = None
            self.fired()
        else:
            self.first_press_at = now
