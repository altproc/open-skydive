import logging
import sys

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

logger = logging.getLogger(__name__)

ICON_POINTS = 22
ICON_SCALE = 2
RING_WIDTH = 2.0
RING_INSET = 4.0
DOT_INSET = 8.0


def draw_template_icon() -> QIcon:
    size = ICON_POINTS * ICON_SCALE
    pixmap = QPixmap(size, size)
    pixmap.setDevicePixelRatio(ICON_SCALE)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("black"), RING_WIDTH))
    ring_side = ICON_POINTS - 2 * RING_INSET
    painter.drawEllipse(QRectF(RING_INSET, RING_INSET, ring_side, ring_side))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("black"))
    dot_side = ICON_POINTS - 2 * DOT_INSET
    painter.drawEllipse(QRectF(DOT_INSET, DOT_INSET, dot_side, dot_side))
    painter.end()
    icon = QIcon(pixmap)
    icon.setIsMask(True)
    return icon


class Tray(QObject):
    toggle_requested = Signal()
    show_batch_steps_requested = Signal(bool)
    show_speech_requested = Signal(bool)
    new_conversation_requested = Signal()
    settings_requested = Signal()
    quit_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._icon = QSystemTrayIcon(draw_template_icon(), self)
        self._icon.setToolTip("OpenSkydive")
        self._menu = QMenu()
        self._listening = self._add_checkable("Listening")
        self._batch_steps = self._add_checkable("Show batch steps")
        self._speech = self._add_checkable("Show my speech")
        self._new_conversation = self._menu.addAction("New conversation")
        self._menu.addSeparator()
        self._settings = self._menu.addAction("Open settings file")
        self._menu.addSeparator()
        self._quit = self._menu.addAction("Quit")
        self._listening.triggered.connect(self.toggle_requested)
        self._batch_steps.triggered.connect(self.show_batch_steps_requested)
        self._speech.triggered.connect(self.show_speech_requested)
        self._new_conversation.triggered.connect(self.new_conversation_requested)
        self._settings.triggered.connect(self.settings_requested)
        self._quit.triggered.connect(self.quit_requested)
        self._icon.setContextMenu(self._menu)

    @property
    def menu(self) -> QMenu:
        return self._menu

    def show(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            if sys.platform == "darwin":
                raise RuntimeError("This system has no menu bar tray.")
            logger.warning("No system tray detected; continuing with floating panel only.")
            return
        self._icon.show()

    def set_listening(self, active: bool) -> None:  # noqa: FBT001
        self._listening.setChecked(active)

    def set_task_running(self, active: bool) -> None:  # noqa: FBT001
        self._new_conversation.setEnabled(not active)

    def set_show_batch_steps(self, active: bool) -> None:  # noqa: FBT001
        self._batch_steps.setChecked(active)

    def set_show_speech(self, active: bool) -> None:  # noqa: FBT001
        self._speech.setChecked(active)

    def close(self) -> None:
        self._icon.hide()

    def _add_checkable(self, text: str) -> QAction:
        action = self._menu.addAction(text)
        action.setCheckable(True)
        return action
