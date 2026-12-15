from __future__ import annotations

import atexit
import ctypes
import logging
import os
import shlex
import shutil
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dexter_adapter_linux import WaylandAdapter, X11Adapter
from dexter_client.permissions import ensure_permissions
from PySide6.QtCore import QCoreApplication, QThread
from PySide6.QtGui import QCursor, QGuiApplication, QWindow

from open_skydive.adapters.dispatch import DoublePressGate as EscapeTracker
from open_skydive.adapters.dispatch import MainThreadCalls
from open_skydive.adapters.hyprland import HyprlandAdapter, HyprlandIPC, is_hyprland

logger = logging.getLogger(__name__)

FOCUS_WAIT_S = 2.0
FOCUS_POLL_S = 0.02
PR_SET_NAME = 15
MAX_PROCESS_NAME_BYTES = 15
CONTROL_TIMEOUT_S = 2.0
SOCKET_POLL_S = 0.5
SOCKET_BACKLOG = 8
CONTROL_RECV_BYTES = 64
EVENT_RECV_BYTES = 4096
MIN_PANEL_TOP_MARGIN_PX = 38

MICROPHONE_REASON = "OpenSkydive listens to your voice to hear the task you ask it to do."

PANEL_TITLE = "OpenSkydive Panel"
NOTICES_TITLE = "OpenSkydive Notifications"
CAPTION_TITLE = "OpenSkydive Caption"

SHORTCUT_TO_XKB: dict[str, str] = {
    "alt": "Alt_L",
    "alt_l": "Alt_L",
    "alt_r": "Alt_R",
    "alt_gr": "ISO_Level3_Shift",
    "ctrl": "Control_L",
    "ctrl_l": "Control_L",
    "ctrl_r": "Control_R",
    "shift": "Shift_L",
    "shift_l": "Shift_L",
    "shift_r": "Shift_R",
    "cmd": "Super_L",
    "cmd_l": "Super_L",
    "cmd_r": "Super_R",
    "super": "Super_L",
    "super_l": "Super_L",
    "super_r": "Super_R",
    "caps_lock": "Caps_Lock",
    "esc": "Escape",
    "space": "space",
    "tab": "Tab",
    "enter": "Return",
    "pause": "Pause",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "page_up": "Prior",
    "page_down": "Next",
    "print_screen": "Print",
    "scroll_lock": "Scroll_Lock",
    "menu": "Menu",
    **{f"f{number}": f"F{number}" for number in range(1, 21)},
}
MODIFIER_RELEASE_MODS: dict[str, str] = {
    "Alt_L": "ALT",
    "Alt_R": "ALT",
    "Control_L": "CTRL",
    "Control_R": "CTRL",
    "Shift_L": "SHIFT",
    "Shift_R": "SHIFT",
    "Super_L": "SUPER",
    "Super_R": "SUPER",
}


def name_process(name: str) -> None:
    try:
        libc = ctypes.CDLL("libc.so.6")
        encoded = name.encode("utf-8")[:MAX_PROCESS_NAME_BYTES] + b"\x00"
        libc.prctl(PR_SET_NAME, ctypes.c_char_p(encoded), 0, 0, 0)
    except OSError:
        logger.debug("prctl process naming unavailable")


def control_socket_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "open-skydive.ctl"
    return Path(f"/tmp/open-skydive-{os.getuid()}.ctl")


def send_control(command: str, path: Path | None = None) -> None:
    target = control_socket_path() if path is None else path
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(CONTROL_TIMEOUT_S)
        sock.connect(str(target))
        sock.sendall(command.encode("utf-8"))


def parse_shortcut_xkb(shortcut: str) -> str:
    name = shortcut.strip().removeprefix("<").removesuffix(">")
    low = name.lower()
    if low in SHORTCUT_TO_XKB:
        return SHORTCUT_TO_XKB[low]
    if len(name) == 1 and name.isalnum():
        return name
    raise ValueError(
        f"The shortcut {shortcut!r} is not a recognized key name. "
        "Use a name such as alt_r, ctrl_r, f8, etc."
    )


def make_default_adapter() -> Any:
    if is_hyprland():
        return HyprlandAdapter()
    if os.environ.get("WAYLAND_DISPLAY"):
        return WaylandAdapter()
    return X11Adapter()


def build_control_exec_command(sock_path: Path, payload: str) -> str:
    quoted_sock = shlex.quote(str(sock_path))
    if shutil.which("socat"):
        return f"sh -c 'printf {shlex.quote(payload)} | socat - UNIX-CONNECT:{quoted_sock}'"
    snippet = (
        f"import socket; s=socket.socket(socket.AF_UNIX); "
        f"s.connect({str(sock_path)!r}); s.sendall({payload.encode()!r}); s.close()"
    )
    return f"python3 -S -c {shlex.quote(snippet)}"


def close_socket_quietly(sock: socket.socket | None) -> None:
    if sock is None:
        return
    try:
        sock.close()
    except OSError:
        logger.debug("ignored error closing socket")


def build_hyprland_window_rules(top_y: int) -> list[str]:
    margin_top = max(top_y, MIN_PANEL_TOP_MARGIN_PX)
    return [
        f"match:title ^({PANEL_TITLE})$, float on",
        f"match:title ^({PANEL_TITLE})$, pin on",
        f"match:title ^({PANEL_TITLE})$, border_size 0",
        f"match:title ^({PANEL_TITLE})$, no_shadow on",
        f"match:title ^({PANEL_TITLE})$, no_blur on",
        f"match:title ^({PANEL_TITLE})$, no_anim on",
        f"match:title ^({PANEL_TITLE})$, move ((monitor_w-window_w)/2) {margin_top}",
        f"match:title ^({NOTICES_TITLE})$, float on",
        f"match:title ^({NOTICES_TITLE})$, pin on",
        f"match:title ^({NOTICES_TITLE})$, no_initial_focus on",
        f"match:title ^({NOTICES_TITLE})$, border_size 0",
        f"match:title ^({NOTICES_TITLE})$, no_shadow on",
        f"match:title ^({NOTICES_TITLE})$, no_blur on",
        f"match:title ^({NOTICES_TITLE})$, move (monitor_w-window_w-12) {margin_top}",
        f"match:title ^({CAPTION_TITLE})$, float on",
        f"match:title ^({CAPTION_TITLE})$, pin on",
        f"match:title ^({CAPTION_TITLE})$, no_initial_focus on",
        f"match:title ^({CAPTION_TITLE})$, border_size 0",
        f"match:title ^({CAPTION_TITLE})$, no_shadow on",
        f"match:title ^({CAPTION_TITLE})$, no_blur on",
    ]


class FocusError(RuntimeError):
    pass


class InputMonitoringMissing(RuntimeError):
    pass


class Linux:
    def __init__(
        self,
        *,
        adapter: Any | None = None,
        ipc: HyprlandIPC | None = None,
        clock: Callable[[], float] = time.monotonic,
        own_pid: int | None = None,
        socket_path: Path | None = None,
    ) -> None:
        self.adapter = make_default_adapter() if adapter is None else adapter
        self.ipc: HyprlandIPC | None = (
            ipc if ipc is not None else (HyprlandIPC() if is_hyprland() else None)
        )
        self.clock = clock
        self.own_pid = os.getpid() if own_pid is None else own_pid
        self.socket_path = control_socket_path() if socket_path is None else socket_path
        self.target_address: str | None = None
        self.target_pid: int | None = None
        self.calls: MainThreadCalls | None = None
        self.started = False
        self.closed = False
        self._stop_event = threading.Event()
        self._ctl_sock: socket.socket | None = None
        self._ctl_thread: threading.Thread | None = None
        self._event_sock: socket.socket | None = None
        self._event_thread: threading.Thread | None = None
        self._bound_keys: list[tuple[str, str]] = []
        self._atexit_registered = False

    def start(self, shortcut: str, toggle: Callable[[], None], stop: Callable[[], None]) -> None:
        if self.closed:
            raise RuntimeError("The Linux integration is closed.")
        if self.started:
            raise RuntimeError("The Linux integration already started.")
        shortcut_xkb = parse_shortcut_xkb(shortcut)
        with self.adapter.permissions() as permissions:
            ensure_permissions(permissions)
        self.started = True
        self.remember_target()
        calls = MainThreadCalls()
        self.calls = calls
        escapes = EscapeTracker(self.clock, lambda: self._post_logged("double escape", calls, stop))
        self._start_control_server(
            on_toggle=lambda: self._post_logged("shortcut tap", calls, toggle),
            on_stop=lambda: self._post_logged("control stop", calls, stop),
            on_esc=escapes.press,
        )
        if self.ipc is not None:
            self._start_hyprland_event_watcher()
            self._register_hyprland_binds(shortcut_xkb)
            if not self._atexit_registered:
                atexit.register(self._unbind_hyprland_keys)
                self._atexit_registered = True

    def place(self, panel: QWindow, notices: QWindow) -> None:
        area = QGuiApplication.primaryScreen().availableGeometry()
        panel_x = area.x() + (area.width() - panel.width()) // 2
        panel_y = area.y()
        notices_x = area.x() + area.width() - notices.width()
        panel.setPosition(panel_x, panel_y)
        notices.setPosition(notices_x, panel_y)
        if self.ipc is not None:
            self._apply_hyprland_window_rules(panel_y)

    def _apply_hyprland_window_rules(self, top_y: int) -> None:
        assert self.ipc is not None
        for rule in build_hyprland_window_rules(top_y):
            try:
                resp = self.ipc.keyword("windowrule", rule)
                if resp.strip() != "ok":
                    logger.debug("hyprland windowrule %r -> %r", rule, resp.strip())
            except OSError as error:
                logger.warning("failed to set Hyprland windowrule %r: %s", rule, error)

    def restore_focus(self) -> None:
        if not QThread.isMainThread():
            raise RuntimeError("Focus restore must run on the main thread.")
        if self.ipc is None:
            return
        if self.target_address is None:
            self.remember_target()
        if self.target_address is None:
            raise FocusError("No window was in front before the panel was used.")
        if not self.ipc.focus_window(self.target_address):
            raise FocusError(f"Window {self.target_address} did not come forward.")
        self._require_in_front(self.target_address)
        logger.info("focus restored to window %s (pid %s)", self.target_address, self.target_pid)

    def _require_in_front(self, address: str) -> None:
        assert self.ipc is not None
        deadline = time.monotonic() + FOCUS_WAIT_S
        while True:
            active = self.ipc.active_window()
            if active.get("address") == address:
                return
            if time.monotonic() >= deadline:
                raise FocusError(
                    f"Window {address} did not reach focus in time, "
                    "so typing would go to another window."
                )
            QCoreApplication.processEvents()
            time.sleep(FOCUS_POLL_S)

    def cursor(self) -> tuple[float, float]:
        if self.ipc is not None:
            pos = self.ipc.cursor_pos()
            return float(pos.x), float(pos.y)
        point = QCursor.pos()
        return float(point.x()), float(point.y())

    def request_permissions(self) -> list[str]:
        with self.adapter.permissions() as permissions:
            missing = list(permissions.missing())
            for permission in missing:
                permissions.request(permission)
        return [permission.value for permission in missing]

    def close(self) -> None:
        self.closed = True
        self._stop_event.set()
        if self.calls is not None:
            self.calls.closed = True
        self._unbind_hyprland_keys()
        close_socket_quietly(self._ctl_sock)
        self._ctl_sock = None
        close_socket_quietly(self._event_sock)
        self._event_sock = None
        try:
            self.socket_path.unlink(missing_ok=True)
        except OSError:
            logger.debug("failed to unlink control socket %s", self.socket_path)
        close_adapter = getattr(self.adapter, "close", None)
        if callable(close_adapter):
            close_adapter()

    def remember_target(self) -> None:
        if self.ipc is None:
            return
        try:
            active = self.ipc.active_window()
        except OSError as error:
            logger.debug("failed to read active window: %s", error)
            return
        addr = active.get("address")
        pid = active.get("pid")
        if addr and pid and int(pid) != self.own_pid:
            self.target_address = str(addr)
            self.target_pid = int(pid)
            logger.info("target is now window %s (pid %d)", self.target_address, self.target_pid)

    def _start_hyprland_event_watcher(self) -> None:
        self._event_thread = threading.Thread(
            target=self._watch_hyprland_events, name="hyprland-events", daemon=True
        )
        self._event_thread.start()

    def _watch_hyprland_events(self) -> None:
        assert self.ipc is not None
        try:
            sock = self.ipc.connect_events()
        except OSError as error:
            if not self._stop_event.is_set():
                logger.warning("Hyprland event watcher could not connect: %s", error)
            return
        self._event_sock = sock
        sock.settimeout(SOCKET_POLL_S)
        buf = ""
        while not self._stop_event.is_set():
            chunk = self._read_event_chunk(sock)
            if chunk is None:
                continue
            if not chunk:
                break
            buf = self._consume_event_lines(buf + chunk)

    def _read_event_chunk(self, sock: socket.socket) -> str | None:
        try:
            data = sock.recv(EVENT_RECV_BYTES)
        except TimeoutError:
            return None
        except OSError:
            return ""
        return data.decode("utf-8", errors="replace")

    def _consume_event_lines(self, buffer: str) -> str:
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            if line.startswith("activewindowv2>>"):
                raw_addr = line.split(">>", 1)[1].strip()
                if raw_addr:
                    self._note_active_address(f"0x{raw_addr.removeprefix('0x')}")
        return buffer

    def _note_active_address(self, address: str) -> None:
        if self.ipc is None:
            return
        try:
            active = self.ipc.active_window()
        except OSError:
            return
        if active.get("address") == address and int(active.get("pid", 0)) != self.own_pid:
            self.target_address = address
            self.target_pid = int(active.get("pid", 0))
            logger.debug("target updated to %s (pid %d)", self.target_address, self.target_pid)

    def _start_control_server(
        self,
        *,
        on_toggle: Callable[[], None],
        on_stop: Callable[[], None],
        on_esc: Callable[[], None],
    ) -> None:
        self.socket_path.unlink(missing_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.socket_path))
        srv.listen(SOCKET_BACKLOG)
        srv.settimeout(SOCKET_POLL_S)
        self._ctl_sock = srv
        handlers = {"toggle": on_toggle, "stop": on_stop, "esc": on_esc}
        self._ctl_thread = threading.Thread(
            target=self._serve_control_socket,
            args=(srv, handlers),
            name="open-skydive-ctl",
            daemon=True,
        )
        self._ctl_thread.start()

    def _serve_control_socket(
        self,
        srv: socket.socket,
        handlers: dict[str, Callable[[], None]],
    ) -> None:
        while not self._stop_event.is_set():
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            cmd = self._read_control_command(conn)
            handler = handlers.get(cmd)
            if handler is not None:
                handler()

    @staticmethod
    def _read_control_command(conn: socket.socket) -> str:
        with conn:
            conn.settimeout(SOCKET_POLL_S)
            try:
                return conn.recv(CONTROL_RECV_BYTES).decode("utf-8", errors="replace").strip()
            except OSError:
                return ""

    def _register_hyprland_binds(self, shortcut_xkb: str) -> None:
        assert self.ipc is not None
        toggle_cmd = build_control_exec_command(self.socket_path, "toggle")
        esc_cmd = build_control_exec_command(self.socket_path, "esc")
        shortcut_mods = MODIFIER_RELEASE_MODS.get(shortcut_xkb, "")
        binds = [
            (
                "bindrn",
                shortcut_mods,
                shortcut_xkb,
                f"{shortcut_mods}, {shortcut_xkb}, exec, {toggle_cmd}",
            ),
            ("bindn", "", "Escape", f", Escape, exec, {esc_cmd}"),
        ]
        for keyword_name, mods, key, value in binds:
            try:
                resp = self.ipc.keyword(keyword_name, value)
                if resp.strip() == "ok":
                    self._bound_keys.append((mods, key))
                    logger.info("registered Hyprland %s for %s", keyword_name, key)
                else:
                    logger.warning(
                        "Hyprland %s for %s returned: %s", keyword_name, key, resp.strip()
                    )
            except OSError as error:
                logger.warning("failed to register Hyprland bind for %s: %s", key, error)

    def _unbind_hyprland_keys(self) -> None:
        if self.ipc is None or not self._bound_keys:
            return
        keys, self._bound_keys = self._bound_keys, []
        for mods, key in keys:
            try:
                self.ipc.keyword("unbind", f"{mods}, {key}")
            except OSError:
                logger.debug("failed to unbind Hyprland key %s", key)

    def _post_logged(self, name: str, calls: MainThreadCalls, callback: Callable[[], None]) -> None:
        logger.info("%s received", name)

        def run() -> None:
            self.remember_target()
            callback()

        calls.post(run)
