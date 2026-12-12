"""
modules/control_center
======================
TAI Control Center — Desktop Pipeline Management UI & Control Layer.
Provides event management, pipeline bridging, real-time hardware telemetry,
service health checks, live Loguru streaming, local REST/SSE server, and
dedicated desktop window launcher.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS = {
    "EventManager": "event_manager",
    "EventType": "event_manager",
    "get_event_manager": "event_manager",
    "PipelineManager": "pipeline_manager",
    "get_pipeline_manager": "pipeline_manager",
    "SystemMonitor": "system_monitor",
    "ServiceHealthChecker": "service_health",
    "ServiceState": "service_health",
    "LogStreamer": "log_streamer",
    "get_log_streamer": "log_streamer",
    "ControlCenterServer": "server",
    "get_control_center_server": "server",
    "launch_control_center_desktop": "desktop_launcher",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    """Load each public export only when requested."""
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value
