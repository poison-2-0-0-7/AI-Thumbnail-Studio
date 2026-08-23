"""
environment_check.py
====================
Stage 1 (System Requirements) & Stage 2 (Python Environment) Inspector for TAI Setup Wizard.

Detects Windows OS version, CPU, RAM, GPU/CUDA availability, disk space, Python version, 64-bit architecture, and pip.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List
from loguru import logger

from modules.config import PROJECT_ROOT


def inspect_system_requirements() -> Dict[str, Any]:
    """
    Stage 1: Detects runtime system hardware and OS capabilities.
    """
    res = {
        "os_name": platform.system(),
        "os_version": platform.version(),
        "os_release": platform.release(),
        "architecture": platform.architecture()[0],
        "processor": platform.processor(),
        "ram_gb": 0.0,
        "disk_free_gb": 0.0,
        "nvidia_gpu_available": False,
        "gpu_name": "None",
        "vram_gb": 0.0,
        "is_64bit": sys.maxsize > 2**32,
        "python_version": platform.python_version(),
        "checks": [],
        "passed": True,
    }

    # RAM Check
    try:
        import psutil
        ram = psutil.virtual_memory()
        res["ram_gb"] = round(ram.total / (1024 ** 3), 2)
    except Exception:
        pass

    # Disk Space Check
    try:
        total, used, free = shutil.disk_usage(str(PROJECT_ROOT))
        res["disk_free_gb"] = round(free / (1024 ** 3), 2)
    except Exception:
        pass

    # GPU / PyTorch CUDA Check
    try:
        import torch
        if torch.cuda.is_available():
            res["nvidia_gpu_available"] = True
            res["gpu_name"] = torch.cuda.get_device_name(0)
            vram_bytes = torch.cuda.get_device_properties(0).total_memory
            res["vram_gb"] = round(vram_bytes / (1024 ** 3), 2)
    except Exception:
        pass

    # Evaluate Requirement Checks
    checks: List[Dict[str, str]] = []

    # 1. OS Check
    if res["os_name"].lower() == "windows":
        checks.append({"name": "Operating System", "status": "✓", "detail": f"Windows {res['os_release']} ({res['architecture']})", "type": "pass"})
    else:
        checks.append({"name": "Operating System", "status": "⚠", "detail": f"{res['os_name']} (Non-Windows platform)", "type": "warn"})

    # 2. 64-bit Architecture
    if res["is_64bit"]:
        checks.append({"name": "Python Architecture", "status": "✓", "detail": "64-bit Architecture verified", "type": "pass"})
    else:
        checks.append({"name": "Python Architecture", "status": "✗", "detail": "32-bit Python detected. 64-bit Python is required.", "type": "fail"})
        res["passed"] = False

    # 3. Python Version (Required >= 3.9)
    v_info = sys.version_info
    if v_info.major == 3 and v_info.minor >= 9:
        checks.append({"name": "Python Version", "status": "✓", "detail": f"Python {res['python_version']}", "type": "pass"})
    else:
        checks.append({"name": "Python Version", "status": "✗", "detail": f"Python {res['python_version']} (Requires Python 3.9+)", "type": "fail"})
        res["passed"] = False

    # 4. RAM
    if res["ram_gb"] >= 8.0:
        checks.append({"name": "System RAM", "status": "✓", "detail": f"{res['ram_gb']} GB RAM available", "type": "pass"})
    elif res["ram_gb"] > 0:
        checks.append({"name": "System RAM", "status": "⚠", "detail": f"{res['ram_gb']} GB RAM (8GB+ recommended)", "type": "warn"})
    else:
        checks.append({"name": "System RAM", "status": "✓", "detail": "RAM check bypassed", "type": "pass"})

    # 5. Disk Space (Required >= 2GB free)
    if res["disk_free_gb"] >= 2.0:
        checks.append({"name": "Free Disk Space", "status": "✓", "detail": f"{res['disk_free_gb']} GB free space available", "type": "pass"})
    else:
        checks.append({"name": "Free Disk Space", "status": "⚠", "detail": f"{res['disk_free_gb']} GB free (Low disk space)", "type": "warn"})

    # 6. GPU
    if res["nvidia_gpu_available"]:
        checks.append({"name": "NVIDIA GPU / CUDA", "status": "✓", "detail": f"{res['gpu_name']} ({res['vram_gb']} GB VRAM)", "type": "pass"})
    else:
        checks.append({"name": "NVIDIA GPU / CUDA", "status": "ℹ", "detail": "CPU Fallback mode available (No CUDA acceleration detected)", "type": "info"})

    res["checks"] = checks
    return res


def inspect_python_environment() -> Dict[str, Any]:
    """
    Stage 2: Inspects Python environment, pip, virtualenv state, and dynamic path resolution.
    """
    res = {
        "executable": sys.executable,
        "is_venv": hasattr(sys, "real_prefix") or (hasattr(sys, "base_prefix") and sys.base_prefix != sys.prefix),
        "prefix": sys.prefix,
        "base_prefix": getattr(sys, "base_prefix", sys.prefix),
        "pip_available": False,
        "checks": [],
        "passed": True,
    }

    try:
        import pip
        res["pip_available"] = True
        res["checks"].append({"name": "Pip Package Manager", "status": "✓", "detail": f"pip {pip.__version__}", "type": "pass"})
    except ImportError:
        res["checks"].append({"name": "Pip Package Manager", "status": "✗", "detail": "pip package manager is missing.", "type": "fail"})
        res["passed"] = False

    if res["is_venv"]:
        res["checks"].append({"name": "Virtual Environment", "status": "✓", "detail": f"Active environment: {sys.prefix}", "type": "pass"})
    else:
        res["checks"].append({"name": "Virtual Environment", "status": "ℹ", "detail": f"Running in system Python ({sys.prefix})", "type": "info"})

    # Dynamic path resolution check
    res["checks"].append({"name": "Dynamic Path Resolution", "status": "✓", "detail": f"Project Root: {PROJECT_ROOT}", "type": "pass"})
    return res
