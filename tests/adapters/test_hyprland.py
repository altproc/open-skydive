from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import numpy as np
import pytest
from vla_protocol import Rect

from open_skydive.adapters.hyprland.capture import (
    FLAG_Y_INVERT,
    OUT_FMT_BGRA8,
    OUT_FMT_RGBA8,
    decode_frame_pixels,
)
from open_skydive.adapters.hyprland.ipc import HyprlandIPC, parse_monitor, summarize_shortcuts


def serve_hyprland_ipc(socket_dir: Path, responses: dict[str, object]) -> threading.Thread:
    sock_path = socket_dir / ".socket.sock"
    sock_path.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(8)
    server.settimeout(0.5)

    def handle() -> None:
        served = 0
        expected = len(responses)
        with server:
            while served < expected:
                try:
                    conn, _ = server.accept()
                except TimeoutError:
                    break
                with conn:
                    command = conn.recv(4096).decode("utf-8")
                    payload = responses.get(command, "ok")
                    encoded = payload if isinstance(payload, str) else json.dumps(payload)
                    conn.sendall(encoded.encode("utf-8"))
                    served += 1

    thread = threading.Thread(target=handle, daemon=True)
    thread.start()
    return thread


def test_parse_monitor_handles_scale_and_rotation() -> None:
    monitor = parse_monitor(
        {
            "name": "DP-1",
            "x": 1920,
            "y": 0,
            "width": 3840,
            "height": 2160,
            "scale": 2.0,
            "transform": 1,
            "focused": True,
            "activeWorkspace": {"id": 3},
        }
    )

    assert monitor.name == "DP-1"
    assert monitor.rect == Rect(1920, 0, 1080, 1920)
    assert monitor.focused is True
    assert monitor.active_workspace_id == 3


def test_ipc_filters_active_windows_and_lists_other_workspaces(tmp_path: Path) -> None:
    monitors = [
        {
            "name": "eDP-2",
            "x": 0,
            "y": 0,
            "width": 2880,
            "height": 1800,
            "scale": 1.0,
            "transform": 0,
            "focused": True,
            "activeWorkspace": {"id": 3},
        }
    ]
    clients = [
        {
            "address": "0x100",
            "mapped": True,
            "hidden": False,
            "workspace": {"id": 3, "name": "3"},
            "at": [10, 40],
            "size": [1400, 1700],
            "class": "com.mitchellh.ghostty",
            "title": "shell",
        },
        {
            "address": "0x101",
            "mapped": True,
            "hidden": False,
            "workspace": {"id": 3, "name": "3"},
            "at": [100, 40],
            "size": [600, 80],
            "class": "python3",
            "title": "OpenSkydive Panel",
        },
        {
            "address": "0x102",
            "mapped": True,
            "hidden": False,
            "workspace": {"id": 1, "name": "1"},
            "at": [0, 0],
            "size": [2880, 1800],
            "class": "google-chrome",
            "title": "Docs",
        },
        {
            "address": "0x103",
            "mapped": True,
            "hidden": False,
            "workspace": {"id": -99, "name": "special:special"},
            "at": [0, 0],
            "size": [1200, 900],
            "class": "org.telegram.desktop",
            "title": "Telegram",
        },
    ]
    thread = serve_hyprland_ipc(
        tmp_path,
        {
            "j/monitors": monitors,
            "j/clients": clients,
        },
    )
    ipc = HyprlandIPC(tmp_path)
    windows = ipc.windows()
    thread.join(timeout=2.0)

    assert len(windows) == 1
    assert windows[0].id == 0x100
    assert windows[0].label == "com.mitchellh.ghostty - shell"

    binds = [
        {
            "modmask": 64,
            "key": "S",
            "keycode": 0,
            "dispatcher": "togglespecialworkspace",
            "arg": "",
        },
        {"modmask": 64, "key": "", "keycode": 10, "dispatcher": "workspace", "arg": "1"},
        {"modmask": 64, "key": "Return", "keycode": 0, "dispatcher": "exec", "arg": "kitty"},
        {"modmask": 64, "key": "Space", "keycode": 0, "dispatcher": "exec", "arg": "fuzzel"},
    ]
    thread2 = serve_hyprland_ipc(
        tmp_path,
        {
            "j/monitors": monitors,
            "j/binds": binds,
            "j/clients": clients,
        },
    )
    others = ipc.other_workspace_windows()
    thread2.join(timeout=2.0)

    assert others == (
        ("1", "google-chrome - Docs"),
        ("special (toggle with cmd+s)", "org.telegram.desktop - Telegram"),
    )


def test_summarize_shortcuts_discovers_user_binds_without_hardcoding() -> None:
    binds = [
        {"modmask": 64, "key": "Q", "keycode": 0, "dispatcher": "exec", "arg": "kitty"},
        {"modmask": 64, "key": "Space", "keycode": 0, "dispatcher": "exec", "arg": "fuzzel"},
        {"modmask": 64, "key": "E", "keycode": 0, "dispatcher": "exec", "arg": "dolphin"},
        {"modmask": 64, "key": "Tab", "keycode": 0, "dispatcher": "workspace", "arg": "m+1"},
        {
            "modmask": 64,
            "key": "S",
            "keycode": 0,
            "dispatcher": "togglespecialworkspace",
            "arg": "",
        },
        {"modmask": 64, "key": "", "keycode": 10, "dispatcher": "workspace", "arg": "1"},
        {"modmask": 64, "key": "mouse_down", "keycode": 0, "dispatcher": "workspace", "arg": "e+1"},
    ]

    shortcuts = dict(summarize_shortcuts(binds))

    assert shortcuts["open terminal"] == "cmd+q"
    assert shortcuts["open app launcher"] == "cmd+space"
    assert shortcuts["open file manager"] == "cmd+e"
    assert shortcuts["next workspace"] == "cmd+tab"
    assert shortcuts["toggle special:special"] == "cmd+s"
    assert shortcuts["switch workspace <N>"] == "cmd+<N>"


def test_ipc_raises_when_hyprland_env_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    with pytest.raises(RuntimeError, match="Hyprland IPC socket not found"):
        HyprlandIPC()


def test_decode_frame_pixels_swaps_rgba_and_inverts_y() -> None:
    top_row = np.array([[10, 20, 30, 255], [40, 50, 60, 255]], dtype=np.uint8)
    bottom_row = np.array([[70, 80, 90, 255], [100, 110, 120, 255]], dtype=np.uint8)
    raw = np.stack([top_row, bottom_row], axis=0).tobytes()

    bgra = decode_frame_pixels(raw, 2, 2, 8, OUT_FMT_RGBA8, FLAG_Y_INVERT)

    assert bgra.shape == (2, 2, 4)
    assert list(bgra[0, 0]) == [90, 80, 70, 255]
    assert list(bgra[1, 0]) == [30, 20, 10, 255]

    direct = decode_frame_pixels(raw, 2, 2, 8, OUT_FMT_BGRA8, 0)
    assert list(direct[0, 0]) == [10, 20, 30, 255]
