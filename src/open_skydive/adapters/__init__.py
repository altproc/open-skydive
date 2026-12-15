import sys
from typing import Any

if sys.platform == "darwin":
    from open_skydive.adapters.mac import (
        MICROPHONE_REASON,
        FocusError,
        InputMonitoringMissing,
        name_process,
    )
    from open_skydive.adapters.mac import (
        Mac as PlatformIntegration,
    )

    send_control: Any = None
elif sys.platform == "linux":
    from open_skydive.adapters.linux import (
        MICROPHONE_REASON,
        FocusError,
        InputMonitoringMissing,
        name_process,
        send_control,
    )
    from open_skydive.adapters.linux import (
        Linux as PlatformIntegration,
    )
else:
    raise RuntimeError(f"Unsupported platform {sys.platform!r}")

__all__ = [
    "MICROPHONE_REASON",
    "FocusError",
    "InputMonitoringMissing",
    "PlatformIntegration",
    "name_process",
    "send_control",
]
