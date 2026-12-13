"""
dependency_checker.py
======================
Stage 3: Dependency Inspector & Verifier for TAI Setup Wizard.

Inspects requirements.txt, verifies critical module imports, and installs missing packages automatically.
"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple
from loguru import logger

from modules.config import PROJECT_ROOT

CRITICAL_MODULES: List[Tuple[str, str]] = [
    ("loguru", "loguru"),
    ("playwright", "playwright"),
    ("PIL", "Pillow"),
    ("requests", "requests"),
    ("psutil", "psutil"),
    ("pydantic", "pydantic"),
    ("dotenv", "python-dotenv"),
]


def inspect_and_verify_dependencies() -> Dict[str, Any]:
    """
    Stage 3: Verifies installed packages, inspects requirements.txt, and reports missing packages.
    """
    requirements_file = PROJECT_ROOT / "requirements.txt"
    res = {
        "requirements_file_found": requirements_file.exists(),
        "missing_modules": [],
        "verified_modules": [],
        "checks": [],
        "passed": True,
    }

    # Verify critical module imports individually
    for mod_name, pkg_name in CRITICAL_MODULES:
        try:
            if mod_name == "dotenv":
                try:
                    import dotenv  # type: ignore
                except Exception:
                    from dotenv import load_dotenv  # type: ignore
            else:
                importlib.import_module(mod_name)
            res["verified_modules"].append(mod_name)
            res["checks"].append({"name": f"Module: {mod_name}", "status": "✓", "detail": f"Package '{pkg_name}' verified", "type": "pass"})
        except Exception:
            res["missing_modules"].append((mod_name, pkg_name))
            res["checks"].append({"name": f"Module: {mod_name}", "status": "✗", "detail": f"Package '{pkg_name}' missing", "type": "fail"})
            res["passed"] = False

    # Verify Node.js & npx / gwr CLI for Gemini Watermark Remover
    import shutil
    has_node = bool(shutil.which("node"))
    has_npx = bool(shutil.which("npx"))
    has_pnpm = bool(shutil.which("pnpm"))
    has_gwr = bool(shutil.which("gwr"))

    if has_gwr or (has_node and (has_npx or has_pnpm)):
        res["checks"].append({"name": "Gemini Watermark Remover CLI", "status": "✓", "detail": "Node.js / npx / gwr available", "type": "pass"})
    else:
        res["checks"].append({"name": "Gemini Watermark Remover CLI", "status": "⚠", "detail": "Node.js / npx missing (Install Node.js for automated watermark removal)", "type": "warn"})

    return res


def install_missing_dependencies() -> Tuple[bool, str]:
    """
    Automatically installs missing dependencies using pip.
    """
    requirements_file = PROJECT_ROOT / "requirements.txt"
    if requirements_file.exists():
        cmd = [sys.executable, "-m", "pip", "install", "-r", str(requirements_file)]
    else:
        cmd = [sys.executable, "-m", "pip", "install", "python-dotenv", "loguru", "playwright", "Pillow", "requests", "psutil", "pydantic"]

    logger.info(f"[SETUP_DEPS] Installing dependencies via: {' '.join(cmd)}")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return True, "All dependencies installed successfully."
    except subprocess.CalledProcessError as exc:
        err_msg = exc.stderr or exc.stdout or str(exc)
        logger.error(f"[SETUP_DEPS] Pip install error: {err_msg}")
        return False, f"Pip installation failed: {err_msg}"
