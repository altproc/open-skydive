from __future__ import annotations

import os
import select
import struct
import subprocess
import tempfile
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from vla_client.screen import PixelFrameSource, ScreenStream, StreamFrame
from vla_protocol import Rect

from open_skydive.adapters.hyprland.helper import STOP_WAIT_S, close_helper, spawn_helper
from open_skydive.adapters.hyprland.ipc import HyprlandIPC

CAPTURE_CHILD_NAME = "dexter-hyprland-capture"
HEADER = struct.Struct("<4sIIIIIIIQQ")
HEADER_MAGIC = b"DXHC"
PROTOCOL_VERSION = 1
OUT_FMT_BGRA8 = 1
OUT_FMT_RGBA8 = 2
FLAG_Y_INVERT = 1
BYTES_PER_PIXEL = 4
RGBA_TO_BGRA = [2, 1, 0, 3]
NS_PER_SECOND = 1e9
READ_CHUNK_BYTES = 1 << 20
FIRST_FRAME_WAIT_S = 5.0
REPLY_WAIT_S = 2.0


class HyprlandCaptureError(RuntimeError):
    pass


def default_capture_command() -> list[str]:
    return [str(Path(__file__).with_name(CAPTURE_CHILD_NAME))]


def decode_frame_pixels(
    payload: bytes,
    width: int,
    height: int,
    stride: int,
    pixel_format: int,
    flags: int,
) -> np.ndarray:
    rows = np.frombuffer(payload, dtype=np.uint8, count=stride * height)
    rows = rows.reshape(height, stride)[:, : width * BYTES_PER_PIXEL].reshape(
        height, width, BYTES_PER_PIXEL
    )
    pixels = (
        np.ascontiguousarray(rows[:, :, RGBA_TO_BGRA])
        if pixel_format == OUT_FMT_RGBA8
        else np.ascontiguousarray(rows)
    )
    if flags & FLAG_Y_INVERT:
        return np.ascontiguousarray(pixels[::-1])
    return pixels


class HyprlandCaptureChild:
    def __init__(self, command: Sequence[str] | None = None) -> None:
        self.command = list(default_capture_command() if command is None else command)
        self.lock = threading.Lock()
        self.process: subprocess.Popen[bytes] | None = None
        self.errors = tempfile.TemporaryFile()  # noqa: SIM115
        self.sequence = 0

    def start(self) -> None:
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return
            self.process = spawn_helper(self.command, self.errors, HyprlandCaptureError, "capture")

    def grab(self, output_name: str, display: Rect, wait_s: float) -> StreamFrame:
        with self.lock:
            process = self._require_running()
            request = f"frame {output_name}\n".encode() if output_name else b"frame\n"
            deadline = time.monotonic() + wait_s
            try:
                assert process.stdin is not None
                process.stdin.write(request)
                raw_header = self._read_exact(process, HEADER.size, deadline)
                magic, version, width, height, stride, fmt, flags, _, at_ns, length = HEADER.unpack(
                    raw_header
                )
                if magic != HEADER_MAGIC or version != PROTOCOL_VERSION:
                    raise HyprlandCaptureError(
                        f"bad capture header magic={magic!r} version={version}"
                    )
                payload = self._read_exact(process, length, deadline)
            except OSError as error:
                raise HyprlandCaptureError(f"capture pipe failed: {error}") from error
            pixels = decode_frame_pixels(payload, width, height, stride, fmt, flags)
            self.sequence += 1
            return StreamFrame(
                pixels=pixels,
                captured_at=at_ns / NS_PER_SECOND,
                number=self.sequence,
                display=display,
            )

    def _require_running(self) -> subprocess.Popen[bytes]:
        if self.process is None or self.process.poll() is not None:
            raise HyprlandCaptureError("Hyprland capture helper is not running")
        return self.process

    def _read_exact(self, process: subprocess.Popen[bytes], count: int, deadline: float) -> bytes:
        assert process.stdout is not None
        out = process.stdout.fileno()
        chunks: list[bytes] = []
        left = count
        while left > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HyprlandCaptureError("timed out waiting for Hyprland frame")
            ready, _, _ = select.select([out], [], [], remaining)
            if not ready:
                raise HyprlandCaptureError("timed out waiting for Hyprland frame")
            chunk = os.read(out, min(left, READ_CHUNK_BYTES))
            if not chunk:
                raise HyprlandCaptureError(self._exit_message(process))
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)

    def _exit_message(self, process: subprocess.Popen[bytes]) -> str:
        try:
            code = process.wait(STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            code = None
        self.errors.seek(0)
        err = self.errors.read().decode(errors="replace").strip()
        return f"Hyprland capture helper exited ({code}): {err}"

    def check_alive(self) -> None:
        with self.lock:
            self._require_running()

    def stop(self) -> None:
        with self.lock:
            process, self.process = self.process, None
        close_helper(process, self.errors)


class HyprlandStream(ScreenStream):
    def __init__(self, ipc: HyprlandIPC, child_command: Sequence[str] | None = None) -> None:
        self.ipc = ipc
        self.child_command = child_command
        self.child: HyprlandCaptureChild | None = None
        self.display: Rect | None = None
        self.output_name = ""
        self.delivered = False

    def start(self, display: Rect) -> None:
        self.display = display
        self.output_name = self.ipc.output_name_for(display)
        self.delivered = False
        self.child = HyprlandCaptureChild(self.child_command)
        self.child.start()
        self.latest()

    def latest(self) -> StreamFrame:
        if self.child is None or self.display is None:
            raise RuntimeError("Hyprland screen stream is not started")
        wait_s = REPLY_WAIT_S if self.delivered else FIRST_FRAME_WAIT_S
        frame = self.child.grab(self.output_name, self.display, wait_s)
        self.delivered = True
        return frame

    def check(self) -> None:
        if self.child is None:
            raise RuntimeError("Hyprland screen stream is not started")
        self.child.check_alive()

    def stop(self) -> None:
        child, self.child = self.child, None
        self.display = None
        if child is not None:
            child.stop()


class HyprlandFrameSource(PixelFrameSource):
    def __init__(self, ipc: HyprlandIPC, child_command: Sequence[str] | None = None) -> None:
        self.hypr_stream = HyprlandStream(ipc, child_command)
        super().__init__(self.hypr_stream)

    def check(self) -> None:
        self.hypr_stream.check()
