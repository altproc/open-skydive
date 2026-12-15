from __future__ import annotations

import subprocess
import tempfile
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from threading import Event

from dexter_adapter_linux.keysyms import keysym_for_character, keysym_for_key
from dexter_adapter_linux.wayland import config
from dexter_adapter_linux.wayland.watch import SentLog
from dexter_client.mouse import drag_path
from vla_client.screen import ButtonName, MouseCommand, ScreenPoint, WindowInfo
from vla_protocol import Rect

from open_skydive.adapters.hyprland.helper import close_helper, spawn_helper
from open_skydive.adapters.hyprland.ipc import HyprlandIPC

INPUT_CHILD_NAME = "dexter-hyprland-input"
BOUNDS_CACHE_TTL_S = 1.0
CHORD_HOLD_S = 0.015


class HyprlandInputError(RuntimeError):
    pass


def default_input_command() -> list[str]:
    return [str(Path(__file__).with_name(INPUT_CHILD_NAME))]


class HyprlandInputChild:
    def __init__(self, command: Sequence[str] | None = None) -> None:
        self.command = list(default_input_command() if command is None else command)
        self.lock = threading.Lock()
        self.process: subprocess.Popen[bytes] | None = None
        self.errors = tempfile.TemporaryFile()  # noqa: SIM115

    def start(self) -> None:
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return
            self._spawn_unlocked()

    def send(self, command: str) -> None:
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                self._spawn_unlocked()
            assert self.process is not None
            assert self.process.stdin is not None
            assert self.process.stdout is not None
            try:
                self.process.stdin.write(f"{command}\n".encode("ascii"))
                reply = self.process.stdout.readline()
            except OSError as error:
                raise HyprlandInputError(f"Hyprland input pipe failed: {error}") from error
            if reply != b"ok\n":
                self.errors.seek(0)
                err = self.errors.read().decode(errors="replace").strip()
                raise HyprlandInputError(
                    f"Hyprland input command {command!r} failed (reply={reply!r}): {err}"
                )

    def _spawn_unlocked(self) -> None:
        self.process = spawn_helper(self.command, self.errors, HyprlandInputError, "input")

    def close(self) -> None:
        with self.lock:
            process, self.process = self.process, None
        close_helper(process, self.errors)


class HyprlandDesktop:
    def __init__(
        self,
        ipc: HyprlandIPC,
        sent: SentLog,
        input_child: HyprlandInputChild,
    ) -> None:
        self.ipc = ipc
        self.sent = sent
        self.input = input_child
        self.left_down = False
        self.right_down = False
        self.held_keysyms: list[int] = []
        self.held_lock = threading.Lock()
        self._extent_cache: tuple[float, tuple[int, int, int, int]] | None = None

    def display_rects(self) -> tuple[Rect, ...]:
        return self.ipc.display_rects()

    def list_windows(self) -> tuple[WindowInfo, ...]:
        return self.ipc.windows()

    def position(self) -> ScreenPoint:
        return self.ipc.cursor_pos()

    def _desktop_bounds(self) -> tuple[int, int, int, int]:
        now = time.monotonic()
        cached = self._extent_cache
        if cached is not None and now - cached[0] < BOUNDS_CACHE_TTL_S:
            return cached[1]
        rects = self.ipc.display_rects()
        if not rects:
            raise HyprlandInputError("Hyprland reported no monitors")
        min_x = min(rect.x for rect in rects)
        min_y = min(rect.y for rect in rects)
        max_x = max(rect.x + rect.w for rect in rects)
        max_y = max(rect.y + rect.h for rect in rects)
        bounds = (min_x, min_y, max(1, max_x - min_x), max(1, max_y - min_y))
        self._extent_cache = (now, bounds)
        return bounds

    def apply(self, command: MouseCommand) -> None:
        self._send_motion(command.position)
        if command.left_down != self.left_down:
            state = config.BUTTON_PRESSED if command.left_down else config.BUTTON_RELEASED
            self._send_button("left", state)
        if command.right_down != self.right_down:
            state = config.BUTTON_PRESSED if command.right_down else config.BUTTON_RELEASED
            self._send_button("right", state)
        if command.scroll_ticks:
            self.input.send(f"scroll {-command.scroll_ticks}")

    def move(self, to: ScreenPoint, stopped: Event) -> None:
        if stopped.is_set():
            return
        self._send_motion(to)

    def click(self, at: ScreenPoint, button: ButtonName, count: int, stopped: Event) -> None:
        if not 1 <= count <= config.MAX_CLICK_COUNT:
            raise ValueError(f"count must be between 1 and {config.MAX_CLICK_COUNT}")
        self.move(at, stopped)
        for index in range(count):
            if stopped.is_set():
                return
            self._send_button(button, config.BUTTON_PRESSED)
            try:
                stopped.wait(config.CLICK_HOLD_S)
            finally:
                self._send_button(button, config.BUTTON_RELEASED)
            if index + 1 < count:
                stopped.wait(config.CLICK_GAP_S)

    def drag(self, start: ScreenPoint, end: ScreenPoint, stopped: Event) -> None:
        self.move(start, stopped)
        if stopped.is_set():
            return
        self._send_button("left", config.BUTTON_PRESSED)
        try:
            stopped.wait(config.DRAG_HOLD_S)
            for point in drag_path(start, end):
                if stopped.is_set():
                    return
                self._send_motion(point)
                stopped.wait(config.DRAG_STEP_S)
        finally:
            self._send_button("left", config.BUTTON_RELEASED)

    def release_all(self) -> None:
        try:
            if self.left_down:
                self._send_button("left", config.BUTTON_RELEASED)
        finally:
            try:
                if self.right_down:
                    self._send_button("right", config.BUTTON_RELEASED)
            finally:
                with self.held_lock:
                    held = list(reversed(self.held_keysyms))
                self._release_keysyms(held)
                self._clear_modifiers()

    def _clear_modifiers(self) -> None:
        try:
            self.input.send("clearmods")
        except HyprlandInputError:
            return

    def type_text(self, text: str, stopped: Event) -> None:
        keysyms = [keysym_for_character(character) for character in text]
        for keysym in keysyms:
            if stopped.is_set():
                return
            self._press_keysyms([keysym])

    def press_keys(self, keys: Sequence[str], stopped: Event) -> None:
        if not keys:
            raise ValueError("no keys given")
        keysyms = [keysym_for_key(name) for name in keys]
        if stopped.is_set():
            return
        self._press_keysyms(keysyms)

    def _press_keysyms(self, keysyms: list[int]) -> None:
        pressed: list[int] = []
        try:
            for keysym in keysyms:
                self.input.send(f"key {keysym:x} {config.KEY_PRESSED}")
                with self.held_lock:
                    self.held_keysyms.append(keysym)
                pressed.append(keysym)
            if len(keysyms) > 1:
                time.sleep(CHORD_HOLD_S)
        finally:
            self._release_keysyms(list(reversed(pressed)))

    def _release_keysyms(self, keysyms: list[int]) -> None:
        failure: BaseException | None = None
        for keysym in keysyms:
            try:
                self.input.send(f"key {keysym:x} {config.KEY_RELEASED}")
            except BaseException as error:  # noqa: BLE001
                failure = failure or error
            with self.held_lock:
                if keysym in self.held_keysyms:
                    self.held_keysyms.remove(keysym)
        if failure is not None:
            raise failure

    def _send_motion(self, point: ScreenPoint) -> None:
        min_x, min_y, extent_w, extent_h = self._desktop_bounds()
        rel_x = max(0, min(extent_w - 1, point.x - min_x))
        rel_y = max(0, min(extent_h - 1, point.y - min_y))
        self.sent.record(point, time.monotonic())
        self.input.send(f"move {rel_x} {rel_y} {extent_w} {extent_h}")

    def _send_button(self, button: ButtonName, state: int) -> None:
        self.input.send(f"btn {config.BUTTON_CODES[button]} {state}")
        down = state == config.BUTTON_PRESSED
        if button == "left":
            self.left_down = down
        else:
            self.right_down = down
