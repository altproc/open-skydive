from __future__ import annotations

import subprocess
from collections.abc import Sequence
from typing import IO

STOP_WAIT_S = 1.0


def spawn_helper(
    command: Sequence[str],
    errors: IO[bytes],
    error_cls: type[RuntimeError],
    label: str,
) -> subprocess.Popen[bytes]:
    try:
        return subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            bufsize=0,
        )
    except FileNotFoundError as error:
        raise error_cls(
            f"Hyprland {label} helper {command[0]} is missing. "
            "Build it with src/open_skydive/adapters/hyprland/native/build.sh."
        ) from error


def close_helper(process: subprocess.Popen[bytes] | None, errors: IO[bytes]) -> None:
    if process is not None:
        stop_helper(process)
    errors.close()


def stop_helper(process: subprocess.Popen[bytes]) -> None:
    if process.stdin is not None:
        try:
            process.stdin.write(b"quit\n")
            process.stdin.close()
        except OSError:
            pass
    try:
        process.wait(STOP_WAIT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    if process.stdout is not None:
        process.stdout.close()
