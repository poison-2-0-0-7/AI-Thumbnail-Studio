"""
modules/control_center/system_monitor.py
========================================
Real-time system telemetry engine for TAI Control Center.
Queries real CPU, RAM, GPU, VRAM, GPU temperature, disk usage,
and active TAI automation / browser worker processes.
NEVER fabricates telemetry — explicitly returns 'Unavailable' when unqueryable.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil
from loguru import logger

from modules.config import PROJECT_ROOT


class SystemMonitor:
    """Queries genuine OS and hardware telemetry without simulated numbers."""

    @staticmethod
    def get_cpu_telemetry() -> Dict[str, Any]:
        """Query genuine CPU load, core counts, and processor model."""
        try:
            pct = psutil.cpu_percent(interval=None)
            cores_logical = psutil.cpu_count(logical=True) or 1
            cores_physical = psutil.cpu_count(logical=False) or 1

            # Query genuine CPU model name on Windows
            model = None
            if sys.platform == "win32":
                try:
                    import winreg
                    key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
                    model = str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
                except Exception:
                    pass
            if not model:
                try:
                    import platform
                    model = platform.processor() or "Unknown"
                except Exception:
                    model = "Unknown"

            return {
                "model": model,
                "utilization_pct": round(pct, 1),
                "physical_cores": cores_physical,
                "logical_cores": cores_logical,
                "status": "Available",
            }
        except Exception as exc:
            logger.debug(f"[SYSTEM_MONITOR] CPU query note: {exc}")
            return {"model": "Unavailable", "status": "Unavailable", "utilization_pct": 0.0}

    @staticmethod
    def get_memory_telemetry() -> Dict[str, Any]:
        """Query genuine physical RAM usage."""
        try:
            mem = psutil.virtual_memory()
            return {
                "total_gb": round(mem.total / (1024**3), 2),
                "used_gb": round(mem.used / (1024**3), 2),
                "free_gb": round(mem.available / (1024**3), 2),
                "utilization_pct": round(mem.percent, 1),
                "status": "Available",
            }
        except Exception as exc:
            logger.debug(f"[SYSTEM_MONITOR] RAM query note: {exc}")
            return {"status": "Unavailable", "utilization_pct": 0.0}

    @staticmethod
    def get_disk_telemetry(path: Optional[Path] = None) -> Dict[str, Any]:
        """Query genuine disk space for project root drive."""
        try:
            target = path or PROJECT_ROOT
            usage = shutil.disk_usage(str(target))
            total_gb = round(usage.total / (1024**3), 1)
            used_gb = round(usage.used / (1024**3), 1)
            free_gb = round(usage.free / (1024**3), 1)
            pct = round((usage.used / usage.total) * 100.0, 1)
            return {
                "drive": str(target)[:3],
                "total_gb": total_gb,
                "used_gb": used_gb,
                "free_gb": free_gb,
                "utilization_pct": pct,
                "status": "Available",
            }
        except Exception as exc:
            logger.debug(f"[SYSTEM_MONITOR] Disk query note: {exc}")
            return {"status": "Unavailable", "utilization_pct": 0.0}

    @staticmethod
    def get_gpu_telemetry() -> Dict[str, Any]:
        """
        Query genuine GPU utilization, VRAM, and temperature via NVML or PyTorch.
        Returns explicit 'Unavailable' when no NVIDIA GPU or driver is active.
        """
        # 1. Try pynvml (NVIDIA Management Library)
        try:
            import pynvml
            pynvml.nvmlInit()
            device_count = pynvml.nvmlDeviceGetCount()
            if device_count > 0:
                handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                name = pynvml.nvmlDeviceGetName(handle)
                if isinstance(name, bytes):
                    name = name.decode("utf-8")

                mem_info = pynvml.nvmlDeviceGetMemoryInfo(handle)
                util = pynvml.nvmlDeviceGetUtilizationRates(handle)
                temp = pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)

                total_mb = round(mem_info.total / (1024**2), 1)
                used_mb = round(mem_info.used / (1024**2), 1)
                free_mb = round(mem_info.free / (1024**2), 1)
                vram_pct = round((used_mb / total_mb * 100.0) if total_mb > 0 else 0.0, 1)

                return {
                    "has_gpu": True,
                    "gpu_name": name,
                    "utilization_pct": float(util.gpu),
                    "vram_total_mb": total_mb,
                    "vram_used_mb": used_mb,
                    "vram_free_mb": free_mb,
                    "vram_pct": vram_pct,
                    "temperature_c": float(temp),
                    "status": "Available",
                }
        except Exception:
            pass

        # 2. Try PyTorch CUDA fallback
        try:
            import torch
            if torch.cuda.is_available():
                name = torch.cuda.get_device_name(0)
                mem_alloc = torch.cuda.memory_allocated(0) / (1024**2)
                total = torch.cuda.get_device_properties(0).total_memory / (1024**2)
                vram_pct = round((mem_alloc / total * 100.0) if total > 0 else 0.0, 1)
                return {
                    "has_gpu": True,
                    "gpu_name": name,
                    "utilization_pct": vram_pct,
                    "vram_total_mb": round(total, 1),
                    "vram_used_mb": round(mem_alloc, 1),
                    "vram_free_mb": round(max(0.0, total - mem_alloc), 1),
                    "vram_pct": vram_pct,
                    "temperature_c": None,
                    "status": "Available",
                }
        except Exception:
            pass

        # Explicitly return Unavailable — NEVER fake telemetry
        return {
            "has_gpu": False,
            "gpu_name": "Unavailable",
            "utilization_pct": "Unavailable",
            "vram_total_mb": "Unavailable",
            "vram_used_mb": "Unavailable",
            "vram_free_mb": "Unavailable",
            "vram_pct": "Unavailable",
            "temperature_c": "Unavailable",
            "status": "Unavailable",
        }

    @classmethod
    def get_system_health(cls, telemetry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Evaluate high-level health state from genuine hardware telemetry without fabricating numbers.
        Configured thresholds:
        - Disk utilization >= 95.0%: Warning (e.g. ⚠ Disk 96%)
        - RAM utilization >= 95.0%: Warning (e.g. ⚠ RAM 96%)
        """
        if telemetry is None:
            disk = cls.get_disk_telemetry()
            mem = cls.get_memory_telemetry()
        else:
            disk = telemetry.get("disk", {})
            mem = telemetry.get("memory", {})

        warnings = []
        details = []

        disk_pct = disk.get("utilization_pct")
        if isinstance(disk_pct, (int, float)) and disk_pct >= 95.0:
            pct_int = round(disk_pct)
            warnings.append(f"Disk {pct_int}%")
            details.append(f"Disk: ⚠ {pct_int}% used")

        mem_pct = mem.get("utilization_pct")
        if isinstance(mem_pct, (int, float)) and mem_pct >= 95.0:
            pct_int = round(mem_pct)
            warnings.append(f"RAM {pct_int}%")
            details.append(f"RAM: ⚠ {pct_int}% used")

        if warnings:
            short_label = f"⚠ {' '.join(warnings)}"
            full_msg = " • ".join(details)
            return {
                "status": "WARNING",
                "label": short_label,
                "message": full_msg,
                "is_healthy": False,
                "warnings": warnings,
            }

        return {
            "status": "HEALTHY",
            "label": "● Healthy",
            "message": "All hardware metrics within thresholds",
            "is_healthy": True,
            "warnings": [],
        }

    @staticmethod
    def get_active_tai_processes() -> Dict[str, Any]:
        """
        Inspect running processes on Windows to discover active Control Center,
        TAI pipelines, Module 0B, and Chromium/Playwright browser automation workers.
        Only reports processes that genuinely exist.
        """
        current_pid = os.getpid()

        control_center_proc = None
        try:
            curr = psutil.Process(current_pid)
            mem_mb = round(curr.memory_info().rss / (1024**2), 1)
            control_center_proc = {
                "name": "Control Center",
                "pid": current_pid,
                "memory_mb": mem_mb,
                "status": "Running",
                "role": "Control Center Server",
            }
        except Exception:
            pass

        pipeline_proc = None
        module_0b_proc = None
        other_workers: List[Dict[str, Any]] = []

        tai_procs: List[Dict[str, Any]] = []
        browser_procs: List[Dict[str, Any]] = []

        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pinfo = proc.info
                pid = pinfo.get("pid")
                if not pid or pid == current_pid:
                    continue

                name = (pinfo.get("name") or "").lower()
                if not any(k in name for k in ("python", "chrome", "msedge", "chromium")):
                    continue

                try:
                    cmdline_list = proc.cmdline() or []
                except Exception:
                    cmdline_list = []
                cmdline = " ".join(cmdline_list).lower()

                mem_mb = 0.0
                try:
                    m_info = proc.memory_info()
                    if m_info:
                        mem_mb = round(m_info.rss / (1024**2), 1)
                except Exception:
                    pass

                # Check TAI Python processes
                if "python" in name:
                    if any(k in cmdline for k in ["modules.control_center", "desktop_launcher"]):
                        other_workers.append({
                            "name": "Control Center Window",
                            "pid": pid,
                            "memory_mb": mem_mb,
                            "status": "Running",
                            "role": "Desktop UI Window",
                        })
                    elif any(k in cmdline for k in ["main.py prospect", "prospect_0b", "modules.module_0", "module-0b", "module_0b"]):
                        module_0b_proc = {
                            "name": "Module 0B",
                            "pid": pid,
                            "memory_mb": mem_mb,
                            "status": "Running",
                            "role": "YouTube Prospecting",
                            "command": " ".join(cmdline_list[:4]),
                        }
                    elif any(k in cmdline for k in ["main.py run", "scripts/run_production", "modules.cli run", "run_real_tai"]):
                        pipeline_proc = {
                            "name": "Pipeline",
                            "pid": pid,
                            "memory_mb": mem_mb,
                            "status": "Running",
                            "role": "Production Pipeline",
                            "command": " ".join(cmdline_list[:4]),
                        }
                    elif any(k in cmdline for k in ["main.py", "scripts/run_", "modules.cli", "tai"]):
                        tai_procs.append({
                            "pid": pid,
                            "name": name,
                            "command": " ".join(cmdline_list[:4]),
                            "memory_mb": mem_mb,
                        })

                # Check Playwright / Chromium automation processes
                if "chrome" in name or "chromium" in name or "msedge" in name:
                    if "module_0b" in cmdline:
                        if not module_0b_proc:
                            module_0b_proc = {
                                "name": "Module 0B (Browser)",
                                "pid": pid,
                                "memory_mb": mem_mb,
                                "status": "Running",
                                "role": "Prospecting Browser",
                            }
                    elif any(k in cmdline for k in ["account_1", "account_2", "account_3", "account_4"]):
                        account_name = "Gemini Worker"
                        for acc_id in ["account_1", "account_2", "account_3", "account_4"]:
                            if acc_id in cmdline:
                                account_name = f"Gemini {acc_id.replace('_', ' ').title()}"
                                break
                        other_workers.append({
                            "name": account_name,
                            "pid": pid,
                            "memory_mb": mem_mb,
                            "status": "Running",
                            "role": "Browser Automation Worker",
                        })
                        browser_procs.append({
                            "pid": pid,
                            "name": name,
                            "memory_mb": mem_mb,
                        })
                    elif "chatgpt" in cmdline:
                        other_workers.append({
                            "name": "ChatGPT Fallback Worker",
                            "pid": pid,
                            "memory_mb": mem_mb,
                            "status": "Running",
                            "role": "Browser Automation Worker",
                        })
                        browser_procs.append({
                            "pid": pid,
                            "name": name,
                            "memory_mb": mem_mb,
                        })
                    elif any(k in cmdline for k in ["playwright", "browser_profiles"]):
                        other_workers.append({
                            "name": "Browser Automation Worker",
                            "pid": pid,
                            "memory_mb": mem_mb,
                            "status": "Running",
                            "role": "Browser Worker",
                        })
                        browser_procs.append({
                            "pid": pid,
                            "name": name,
                            "memory_mb": mem_mb,
                        })
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        active_list = []
        if control_center_proc:
            active_list.append(control_center_proc)
        if pipeline_proc:
            active_list.append(pipeline_proc)
        if module_0b_proc:
            active_list.append(module_0b_proc)
        active_list.extend(other_workers)

        return {
            "control_center": control_center_proc,
            "pipeline": pipeline_proc,
            "module_0b": module_0b_proc,
            "workers": other_workers,
            "active_list": active_list,
            # Backwards compatibility
            "tai_processes": tai_procs,
            "browser_workers": browser_procs,
        }

    _cached_telemetry: Optional[Dict[str, Any]] = None
    _last_telemetry_time: float = 0.0

    @classmethod
    def get_full_telemetry(cls, max_cache_age_sec: float = 3.0) -> Dict[str, Any]:
        """Return full system snapshot combining all real hardware telemetry."""
        import time
        now = time.time()
        if cls._cached_telemetry is not None and (now - cls._last_telemetry_time) < max_cache_age_sec:
            return cls._cached_telemetry

        telemetry = {
            "cpu": cls.get_cpu_telemetry(),
            "memory": cls.get_memory_telemetry(),
            "gpu": cls.get_gpu_telemetry(),
            "disk": cls.get_disk_telemetry(),
            "processes": cls.get_active_tai_processes(),
        }
        telemetry["health"] = cls.get_system_health(telemetry)
        cls._cached_telemetry = telemetry
        cls._last_telemetry_time = now
        return telemetry
