"""
modules/control_center
======================
TAI Control Center — Desktop Pipeline Management UI & Control Layer.
Provides event management, pipeline bridging, real-time hardware telemetry,
service health checks, live Loguru streaming, local REST/SSE server, and
dedicated desktop window launcher.
"""

from __future__ import annotations

from typing import Any

from modules.control_center.event_manager import EventManager, EventType, get_event_manager
from modules.control_center.pipeline_manager import PipelineManager, get_pipeline_manager
from modules.control_center.system_monitor import SystemMonitor
from modules.control_center.service_health import ServiceHealthChecker, ServiceState
from modules.control_center.log_streamer import LogStreamer, get_log_streamer
from modules.control_center.server import ControlCenterServer, get_control_center_server


def __getattr__(name: str) -> Any:
    """Lazy-load desktop_launcher to avoid runpy pre-import RuntimeWarning on `python -m`."""
    if name == "launch_control_center_desktop":
        from modules.control_center.desktop_launcher import launch_control_center_desktop
        return launch_control_center_desktop
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "EventManager",
    "EventType",
    "get_event_manager",
    "PipelineManager",
    "get_pipeline_manager",
    "SystemMonitor",
    "ServiceHealthChecker",
    "ServiceState",
    "LogStreamer",
    "get_log_streamer",
    "ControlCenterServer",
    "get_control_center_server",
    "launch_control_center_desktop",
]
