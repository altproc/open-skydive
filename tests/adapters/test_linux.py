from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from open_skydive.adapters.linux import (
    EscapeTracker,
    FocusError,
    Linux,
    parse_shortcut_xkb,
    send_control,
)


def test_parse_shortcut_xkb() -> None:
    assert parse_shortcut_xkb("alt_r") == "Alt_R"
    assert parse_shortcut_xkb("<ctrl_l>") == "Control_L"
    assert parse_shortcut_xkb("f8") == "F8"
    assert parse_shortcut_xkb("super_r") == "Super_R"
    with pytest.raises(ValueError, match="not a recognized key name"):
        parse_shortcut_xkb("nonexistent_key")


def test_escape_tracker_double_press() -> None:
    now = [10.0]
    fired: list[float] = []
    tracker = EscapeTracker(lambda: now[0], lambda: fired.append(now[0]))

    tracker.press()
    assert fired == []

    now[0] = 10.5
    tracker.press()
    assert fired == [10.5]

    now[0] = 10.7
    tracker.press()
    assert fired == [10.5]

    now[0] = 12.0
    tracker.press()
    assert fired == [10.5]


def test_linux_control_socket_and_focus(qtbot, tmp_path: Path) -> None:
    ipc = MagicMock()
    ipc.active_window.return_value = {"address": "0xabc", "pid": 99999}
    ipc.focus_window.return_value = True
    ipc.keyword.return_value = "ok"
    ipc.cursor_pos.return_value = MagicMock(x=123, y=456)
    ipc.connect_events.side_effect = OSError("no live hyprland in unit test")

    adapter = MagicMock()
    perms = MagicMock()
    perms.missing.return_value = []
    adapter.permissions.return_value.__enter__.return_value = perms

    sock_path = tmp_path / "open-skydive.ctl"
    linux = Linux(adapter=adapter, ipc=ipc, own_pid=11111, socket_path=sock_path)

    toggled = threading.Event()
    stopped = threading.Event()
    linux.start("alt_r", toggled.set, stopped.set)
    try:
        assert linux.cursor() == (123.0, 456.0)
        assert linux.target_address == "0xabc"
        linux.restore_focus()
        ipc.focus_window.assert_called_with("0xabc")

        send_control("toggle", sock_path)
        qtbot.waitUntil(toggled.is_set, timeout=2000)

        send_control("stop", sock_path)
        qtbot.waitUntil(stopped.is_set, timeout=2000)
    finally:
        linux.close()

    assert not sock_path.exists()
    bindrn_calls = [call for call in ipc.keyword.call_args_list if call.args[0] == "bindrn"]
    assert len(bindrn_calls) == 1
    assert bindrn_calls[0].args[1].startswith("ALT, Alt_R, exec, ")
    unbind_calls = [call for call in ipc.keyword.call_args_list if call.args[0] == "unbind"]
    assert [call.args[1] for call in unbind_calls] == ["ALT, Alt_R", ", Escape"]


def test_linux_restore_focus_raises_when_no_target(qtbot, tmp_path: Path) -> None:
    ipc = MagicMock()
    ipc.active_window.return_value = {}
    adapter = MagicMock()
    linux = Linux(adapter=adapter, ipc=ipc, own_pid=11111, socket_path=tmp_path / "ctl")
    with pytest.raises(FocusError):
        linux.restore_focus()
    linux.close()
