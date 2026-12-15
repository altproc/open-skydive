import os
import sys

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from open_skydive.panel.tray import Tray, draw_template_icon


@pytest.fixture
def tray(qtbot):
    tray = Tray()
    yield tray
    tray.close()


def item(tray, text):
    return next(action for action in tray.menu.actions() if action.text() == text)


def test_the_menu_holds_the_items_in_order(tray):
    texts = [action.text() for action in tray.menu.actions() if not action.isSeparator()]

    assert texts == [
        "Listening",
        "Show batch steps",
        "Show my speech",
        "New conversation",
        "Open settings file",
        "Quit",
    ]


def test_the_toggles_are_checkable_and_start_unchecked(tray):
    for text in ("Listening", "Show batch steps", "Show my speech"):
        assert item(tray, text).isCheckable()
        assert not item(tray, text).isChecked()


def test_the_settings_and_quit_items_are_plain(tray):
    assert not item(tray, "Open settings file").isCheckable()
    assert not item(tray, "Quit").isCheckable()


def test_clicking_listening_requests_the_toggle(tray, qtbot):
    with qtbot.waitSignal(tray.toggle_requested, timeout=1000):
        item(tray, "Listening").trigger()


def test_clicking_show_batch_steps_requests_the_new_value(tray, qtbot):
    with qtbot.waitSignal(tray.show_batch_steps_requested, timeout=1000) as blocker:
        item(tray, "Show batch steps").trigger()

    assert blocker.args == [True]


def test_clicking_show_my_speech_requests_the_new_value(tray, qtbot):
    with qtbot.waitSignal(tray.show_speech_requested, timeout=1000) as blocker:
        item(tray, "Show my speech").trigger()

    assert blocker.args == [True]


def test_clicking_settings_and_quit_request_them(tray, qtbot):
    with qtbot.waitSignal(tray.settings_requested, timeout=1000):
        item(tray, "Open settings file").trigger()
    with qtbot.waitSignal(tray.quit_requested, timeout=1000):
        item(tray, "Quit").trigger()


def test_setting_a_check_from_code_emits_no_request(tray, qtbot):
    with qtbot.assertNotEmitted(tray.toggle_requested):
        with qtbot.assertNotEmitted(tray.show_batch_steps_requested):
            tray.set_listening(True)
            tray.set_show_batch_steps(True)

    assert item(tray, "Listening").isChecked()
    assert item(tray, "Show batch steps").isChecked()


def test_the_icon_is_a_monochrome_template_mask(qtbot):
    icon = draw_template_icon()
    image = icon.pixmap(22, 22).toImage()
    colors = {
        image.pixelColor(x, y).rgb() & 0xFFFFFF
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() > 0
    }

    assert icon.isMask()
    assert isinstance(icon, QIcon)
    assert colors == {0}


def test_showing_without_a_system_tray_fails_loud(tray, monkeypatch):
    monkeypatch.setattr(
        "open_skydive.panel.tray.QSystemTrayIcon.isSystemTrayAvailable", staticmethod(lambda: False)
    )

    if sys.platform == "darwin":
        with pytest.raises(RuntimeError, match="no menu bar tray"):
            tray.show()
    else:
        tray.show()


def test_clicking_new_conversation_requests_it(tray, qtbot):
    with qtbot.waitSignal(tray.new_conversation_requested, timeout=1000):
        item(tray, "New conversation").trigger()


def test_new_conversation_is_disabled_while_a_task_runs(tray):
    assert item(tray, "New conversation").isEnabled()

    tray.set_task_running(True)
    assert not item(tray, "New conversation").isEnabled()

    tray.set_task_running(False)
    assert item(tray, "New conversation").isEnabled()


def test_the_icon_draws_the_whole_ring_inside_its_square(qtbot):
    image = draw_template_icon().pixmap(QSize(22, 22), 2.0).toImage()
    side = image.width()
    middle = side // 2

    edges = [(middle, 9), (middle, side - 10), (9, middle), (side - 10, middle)]

    assert side == 44
    assert all(image.pixelColor(x, y).alpha() > 0 for x, y in edges)
    assert image.pixelColor(middle, middle).alpha() > 0
    assert image.pixelColor(1, 1).alpha() == 0
