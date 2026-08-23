"""
state_manager.py
================
Backward-compatible state_manager alias.
"""

from __future__ import annotations

from modules.control import (
    AttentionEvent,
    ConcurrentCreatorState,
    ControlStateManager,
    PipelineLifecycleState,
)

__all__ = [
    "AttentionEvent",
    "ConcurrentCreatorState",
    "ControlStateManager",
    "PipelineLifecycleState",
]

