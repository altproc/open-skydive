from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path

from dexter_adapter_linux.lock import screen_lock
from dexter_adapter_linux.wayland.watch import SentLog
from dexter_client.adapter import MouseWatch, ScreenLock, UserMouseHandler, WatchFailureHandler
from dexter_client.permissions import Permission
from vla_client.screen import Desktop, FrameSource
from vla_protocol import Platform

from open_skydive.adapters.hyprland.capture import (
    HyprlandFrameSource,
    default_capture_command,
)
from open_skydive.adapters.hyprland.desktop import (
    HyprlandDesktop,
    HyprlandInputChild,
    default_input_command,
)
from open_skydive.adapters.hyprland.ipc import HyprlandIPC
from open_skydive.adapters.hyprland.watch import HyprlandWatch


class HyprlandPermissions:
    def missing(self) -> list[Permission]:
        return []

    def request(self, permission: Permission) -> None:
        raise ValueError(f"{permission.value} is not required on Hyprland")


class HyprlandAdapter:
    name = Platform.LINUX

    def __init__(
        self,
        *,
        ipc: HyprlandIPC | None = None,
        capture_command: Sequence[str] | None = None,
        input_command: Sequence[str] | None = None,
    ) -> None:
        self.ipc = HyprlandIPC() if ipc is None else ipc
        self.capture_command = (
            default_capture_command() if capture_command is None else list(capture_command)
        )
        self.input_command = (
            default_input_command() if input_command is None else list(input_command)
        )
        self.sent = SentLog()
        self._input_child: HyprlandInputChild | None = None

    def _require_helpers(self) -> None:
        for label, cmd in (("capture", self.capture_command), ("input", self.input_command)):
            exe = Path(cmd[0])
            if not exe.is_file():
                raise RuntimeError(
                    f"Hyprland {label} helper {exe} is missing. "
                    "Build it with src/open_skydive/adapters/hyprland/native/build.sh."
                )

    def _ensure_input(self) -> HyprlandInputChild:
        if self._input_child is None:
            child = HyprlandInputChild(self.input_command)
            child.start()
            self._input_child = child
        return self._input_child

    def desktop(self) -> Desktop:
        return HyprlandDesktop(self.ipc, self.sent, self._ensure_input())

    def capture(self) -> FrameSource:
        return HyprlandFrameSource(self.ipc, self.capture_command)

    def watch_mouse(
        self, callback: UserMouseHandler, on_failure: WatchFailureHandler
    ) -> MouseWatch:
        watch = HyprlandWatch(self.ipc, self.sent, callback, on_failure)
        watch.start()
        return watch

    def screen_lock(self) -> ScreenLock:
        return screen_lock()

    def close(self) -> None:
        child, self._input_child = self._input_child, None
        if child is not None:
            child.close()

    @contextmanager
    def permissions(self) -> Generator[HyprlandPermissions]:
        self._require_helpers()
        self.ipc.monitors()
        yield HyprlandPermissions()
