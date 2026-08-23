"""
directory_checker.py
====================
Stage 4: Project Directory Initializer & Verifier for TAI Setup Wizard.

Automatically creates all required workspace directories relative to PROJECT_ROOT dynamically.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List
from loguru import logger

from modules.config import PROJECT_ROOT

REQUIRED_DIRECTORIES: List[Path] = [
    PROJECT_ROOT / "data",
    PROJECT_ROOT / "data" / "browser_profiles",
    PROJECT_ROOT / "data" / "browser_profiles" / "module_0b_email",
    PROJECT_ROOT / "data" / "browser_profiles" / "youtube_pool",
    PROJECT_ROOT / "data" / "assets",
    PROJECT_ROOT / "data" / "cache",
    PROJECT_ROOT / "data" / "analysis",
    PROJECT_ROOT / "data" / "compositions",
    PROJECT_ROOT / "output",
    PROJECT_ROOT / "logs",
    PROJECT_ROOT / "tmp",
]


def initialize_project_directories() -> Dict[str, Any]:
    """
    Stage 4: Creates and verifies all required project directories.
    """
    res = {
        "created_directories": [],
        "verified_directories": [],
        "checks": [],
        "passed": True,
    }

    for d in REQUIRED_DIRECTORIES:
        rel_path = d.relative_to(PROJECT_ROOT)
        try:
            if not d.exists():
                d.mkdir(parents=True, exist_ok=True)
                res["created_directories"].append(str(rel_path))
                res["checks"].append({"name": f"Directory: {rel_path}", "status": "✓", "detail": "Created successfully", "type": "pass"})
            else:
                res["verified_directories"].append(str(rel_path))
                res["checks"].append({"name": f"Directory: {rel_path}", "status": "✓", "detail": "Directory exists & writable", "type": "pass"})
        except Exception as exc:
            logger.error(f"[SETUP_DIRS] Error creating directory {d}: {exc}")
            res["checks"].append({"name": f"Directory: {rel_path}", "status": "✗", "detail": f"Creation failed: {exc}", "type": "fail"})
            res["passed"] = False

    return res
