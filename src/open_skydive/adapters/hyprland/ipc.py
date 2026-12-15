from __future__ import annotations

import json
import os
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vla_client.screen import ScreenPoint, WindowInfo, sizeable
from vla_protocol import Rect

IPC_TIMEOUT_S = 2.0
IPC_RECV_CHUNK = 65536
ROTATED_TRANSFORMS = frozenset({1, 3, 5, 7})
HEX_BASE = 16
UNKNOWN_WORKSPACE_ID = -999
MOD_BITS: tuple[tuple[int, str], ...] = (
    (64, "cmd"),
    (4, "ctrl"),
    (8, "alt"),
    (1, "shift"),
)
XKB_DIGIT_KEYCODES = {10 + index: str((index + 1) % 10) for index in range(10)}
KEY_ALIASES = {
    "return": "enter",
    "kp_enter": "enter",
    "escape": "esc",
    "prior": "page_up",
    "next": "page_down",
}
TERMINAL_BINARIES = frozenset({"ghostty", "kitty", "alacritty", "foot", "wezterm", "konsole"})
LAUNCHER_BINARIES = frozenset({"rofi", "wofi", "fuzzel", "tofi", "walker", "vicinae", "bemenu"})
FILE_MANAGER_BINARIES = frozenset({"thunar", "dolphin", "nautilus", "nemo", "pcmanfm", "yazi"})
OWN_OVERLAY_TITLES = frozenset(
    {
        "OpenSkydive Panel",
        "OpenSkydive Notifications",
        "OpenSkydive Caption",
    }
)


@dataclass(frozen=True)
class MonitorInfo:
    name: str
    rect: Rect
    focused: bool
    active_workspace_id: int
    scale: float


def hyprland_socket_dir() -> Path | None:
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not sig or not runtime:
        return None
    path = Path(runtime) / "hypr" / sig
    if not (path / ".socket.sock").exists():
        return None
    return path


def is_hyprland() -> bool:
    return hyprland_socket_dir() is not None


def format_bind_chord(bind: dict[str, Any]) -> str | None:
    key = str(bind.get("key") or "").strip()
    keycode = int(bind.get("keycode") or 0)
    if key.startswith("mouse_") or key.upper().startswith(("SUPER_", "ALT_", "CTRL_", "SHIFT_")):
        return None
    if not key and keycode in XKB_DIGIT_KEYCODES:
        key = XKB_DIGIT_KEYCODES[keycode]
    if not key:
        return None
    normalized = KEY_ALIASES.get(key.lower(), key.lower())
    modmask = int(bind.get("modmask") or 0)
    parts = [name for bit, name in MOD_BITS if modmask & bit]
    parts.append(normalized)
    return "+".join(parts)


def classify_exec_shortcut(arg: str) -> str | None:
    low = arg.lower()
    tokens = {part.strip(";&|'\"") for part in low.split()}
    if tokens & TERMINAL_BINARIES:
        return "open terminal"
    if (tokens & LAUNCHER_BINARIES) and ("drun" in low or "show" in low or len(tokens) == 1):
        return "open app launcher"
    if tokens & FILE_MANAGER_BINARIES:
        return "open file manager"
    return None


def classify_bind(bind: dict[str, Any]) -> tuple[str, str] | None:
    chord = format_bind_chord(bind)
    if chord is None:
        return None
    dispatcher = str(bind.get("dispatcher") or "")
    arg = str(bind.get("arg") or "").strip()
    if dispatcher == "togglespecialworkspace":
        label = f"special:{arg}" if arg else "special:special"
        return (f"toggle {label}", chord)
    if dispatcher == "workspace" and arg in {"m+1", "e+1"}:
        return ("next workspace", chord)
    if dispatcher == "workspace" and arg.isdigit():
        return (f"workspace {arg}", chord)
    if dispatcher == "exec":
        kind = classify_exec_shortcut(arg)
        if kind is not None:
            return (kind, chord)
    return None


def summarize_shortcuts(binds: list[dict[str, Any]]) -> tuple[tuple[str, str], ...]:
    discovered: dict[str, str] = {}
    for bind in binds:
        entry = classify_bind(bind)
        if entry is not None:
            label, chord = entry
            discovered.setdefault(label, chord)
    numbered = {k: v for k, v in discovered.items() if k.startswith("workspace ")}
    others = [(k, v) for k, v in discovered.items() if not k.startswith("workspace ")]
    if numbered:
        sample_prefix = next(iter(numbered.values())).rsplit("+", 1)[0]
        others.append(("switch workspace <N>", f"{sample_prefix}+<N>"))
    return tuple(others)


def format_workspace_label(
    workspace: dict[str, Any],
    special_toggles: dict[str, str],
) -> str:
    ws_name = str(workspace.get("name") or workspace.get("id", UNKNOWN_WORKSPACE_ID))
    toggle = special_toggles.get(f"toggle {ws_name}")
    if toggle is not None:
        short = ws_name.removeprefix("special:")
        return f"{short} (toggle with {toggle})"
    return ws_name


def format_window_label(client: dict[str, Any]) -> str:
    owner = str(client.get("class") or client.get("initialClass") or "")
    title = str(client.get("title") or "")
    return f"{owner} - {title}" if title else owner


def parse_monitor(item: dict[str, Any]) -> MonitorInfo:
    scale = float(item.get("scale", 1.0)) or 1.0
    transform = int(item.get("transform", 0))
    raw_w = int(item["width"])
    raw_h = int(item["height"])
    if transform in ROTATED_TRANSFORMS:
        raw_w, raw_h = raw_h, raw_w
    width = max(1, round(raw_w / scale))
    height = max(1, round(raw_h / scale))
    rect = Rect(int(item["x"]), int(item["y"]), width, height)
    ws_id = int(item.get("activeWorkspace", {}).get("id", -1))
    return MonitorInfo(
        name=str(item["name"]),
        rect=rect,
        focused=bool(item.get("focused", False)),
        active_workspace_id=ws_id,
        scale=scale,
    )


def parse_window_info(client: dict[str, Any]) -> WindowInfo | None:
    address = str(client.get("address", ""))
    try:
        window_id = int(address, HEX_BASE)
    except ValueError:
        return None
    at = client.get("at", [0, 0])
    size = client.get("size", [0, 0])
    rect = Rect(int(at[0]), int(at[1]), int(size[0]), int(size[1]))
    owner = str(client.get("class") or client.get("initialClass") or "")
    title = str(client.get("title") or "")
    return WindowInfo(id=window_id, owner=owner, title=title, rect=rect)


def is_visible_user_client(client: dict[str, Any]) -> bool:
    if not client.get("mapped") or client.get("hidden"):
        return False
    return str(client.get("title") or "") not in OWN_OVERLAY_TITLES


class HyprlandIPC:
    def __init__(self, socket_dir: Path | None = None) -> None:
        resolved = hyprland_socket_dir() if socket_dir is None else socket_dir
        if resolved is None:
            raise RuntimeError(
                "Hyprland IPC socket not found. Ensure HYPRLAND_INSTANCE_SIGNATURE and "
                "XDG_RUNTIME_DIR are set."
            )
        self.socket_path = resolved / ".socket.sock"
        self.event_socket_path = resolved / ".socket2.sock"

    def request(self, command: str, timeout_s: float = IPC_TIMEOUT_S) -> str:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect(str(self.socket_path))
            sock.sendall(command.encode("utf-8"))
            chunks: list[bytes] = []
            while True:
                data = sock.recv(IPC_RECV_CHUNK)
                if not data:
                    break
                chunks.append(data)
        return b"".join(chunks).decode("utf-8", errors="replace")

    def request_json(self, command: str) -> Any:
        return json.loads(self.request(f"j/{command}"))

    def monitors(self) -> list[MonitorInfo]:
        monitors = [parse_monitor(item) for item in self.request_json("monitors")]
        monitors.sort(key=lambda monitor: (not monitor.focused, monitor.rect.x, monitor.rect.y))
        return monitors

    def display_rects(self) -> tuple[Rect, ...]:
        return tuple(monitor.rect for monitor in self.monitors())

    def output_name_for(self, display: Rect) -> str:
        monitors = self.monitors()
        for monitor in monitors:
            if monitor.rect == display:
                return monitor.name
        return monitors[0].name if monitors else ""

    def cursor_pos(self) -> ScreenPoint:
        data = self.request_json("cursorpos")
        return ScreenPoint(round(data["x"]), round(data["y"]))

    def active_window(self) -> dict[str, Any]:
        data = self.request_json("activewindow")
        return data if isinstance(data, dict) else {}

    def clients(self) -> list[dict[str, Any]]:
        data = self.request_json("clients")
        return data if isinstance(data, list) else []

    def binds(self) -> list[dict[str, Any]]:
        data = self.request_json("binds")
        return data if isinstance(data, list) else []

    def desktop_shortcuts(self) -> tuple[tuple[str, str], ...]:
        return summarize_shortcuts(self.binds())

    def windows(self) -> tuple[WindowInfo, ...]:
        active_ws = {monitor.active_workspace_id for monitor in self.monitors()}
        listed: list[WindowInfo] = []
        for client in self.clients():
            if not is_visible_user_client(client):
                continue
            ws_id = int(client.get("workspace", {}).get("id", UNKNOWN_WORKSPACE_ID))
            if ws_id not in active_ws:
                continue
            info = parse_window_info(client)
            if info is not None:
                listed.append(info)
        return sizeable(listed)

    def other_workspace_windows(self) -> tuple[tuple[str, str], ...]:
        active_ws = {monitor.active_workspace_id for monitor in self.monitors()}
        shortcuts = dict(self.desktop_shortcuts())
        other: list[tuple[str, str]] = []
        for client in self.clients():
            if not is_visible_user_client(client):
                continue
            workspace = client.get("workspace", {})
            ws_id = int(workspace.get("id", UNKNOWN_WORKSPACE_ID))
            if ws_id in active_ws:
                continue
            other.append(
                (format_workspace_label(workspace, shortcuts), format_window_label(client))
            )
        other.sort(key=lambda item: item[0])
        return tuple(other)

    def dispatch(self, command: str) -> str:
        return self.request(f"dispatch {command}")

    def keyword(self, key: str, value: str) -> str:
        return self.request(f"keyword {key} {value}")

    def focus_window(self, address: str) -> bool:
        return self.dispatch(f"focuswindow address:{address}").strip() == "ok"

    def connect_events(self) -> socket.socket:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(str(self.event_socket_path))
        return sock
