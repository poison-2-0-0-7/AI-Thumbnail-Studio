"""
orchestrator.py
===============
Central Setup & Repair Orchestrator for AI Thumbnail Studio (TAI).

Coordinates all 15 setup stages:
1. System Requirements Check
2. Python Environment & 64-bit verification
3. Dependency Installation & Verification
4. Directory Initialization
5. Configuration (.env) Setup
6. API Validation (Gemini, Groq)
7. Local AI & Model Checks
8. System Chrome Discovery
9. Module 0B Persistent Browser Profile Setup
10. Social Account Authentication Workflow
11. Titan Mail Outreach IMAP Configuration & Health Check
12. Telegram Bot Integration & Connection Verification
13. Data & File Validation
14. Browser Embedding Smoke Test
15. Full Pipeline Dry Run

Updates data/setup_state.json and logs setup details cleanly to logs/setup.log.
"""

from __future__ import annotations

import datetime
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple
from loguru import logger

from modules.config import PROJECT_ROOT
from modules.setup.api_validator import validate_api_credentials, validate_local_ai_components
from modules.setup.browser_setup import inspect_and_setup_browser
from modules.setup.config_manager import initialize_environment_configuration
from modules.setup.dependency_checker import inspect_and_verify_dependencies, install_missing_dependencies
from modules.setup.directory_checker import initialize_project_directories
from modules.setup.environment_check import inspect_python_environment, inspect_system_requirements
from modules.setup.health_checker import run_browser_embedding_smoke_test, run_pipeline_dry_run_health_check
from modules.setup.state_manager import SetupStateManager
from modules.setup.telegram_setup import validate_telegram_bot_configuration
from modules.setup.titan_setup import validate_titan_mail_configuration

SETUP_LOG_PATH = PROJECT_ROOT / "logs" / "setup.log"


class SetupOrchestrator:
    """
    Main Setup and Repair Orchestrator.
    """

    def __init__(self):
        self.state_manager = SetupStateManager()

    def should_run_setup(self) -> bool:
        """Returns True if setup is uncompleted or setup version is outdated."""
        return not self.state_manager.is_setup_complete()

    def run_all_setup_stages(self, auto_install_deps: bool = True, send_telegram_test: bool = False, run_browser_test: bool = True) -> Dict[str, Any]:
        """
        Runs complete setup workflow across all 15 stages.
        """
        logger.info("============================================================")
        logger.info(" [SETUP ORCHESTRATOR] Starting AI Thumbnail Studio Setup...")
        logger.info("============================================================")

        results = {
            "timestamp": datetime.datetime.now().isoformat(),
            "passed_all": True,
            "stages": {},
            "summary_checks": [],
        }

        # Stage 1: System Requirements
        s1 = inspect_system_requirements()
        results["stages"]["system_requirements"] = s1
        results["summary_checks"].extend(s1["checks"])
        if not s1["passed"]: results["passed_all"] = False

        # Stage 2: Python Environment
        s2 = inspect_python_environment()
        results["stages"]["python_environment"] = s2
        results["summary_checks"].extend(s2["checks"])
        if not s2["passed"]: results["passed_all"] = False

        # Stage 3: Dependencies
        s3 = inspect_and_verify_dependencies()
        if not s3["passed"] and auto_install_deps:
            logger.info("[SETUP] Installing missing dependencies automatically...")
            ok_inst, msg_inst = install_missing_dependencies()
            s3 = inspect_and_verify_dependencies()
            s3["install_result"] = msg_inst

        results["stages"]["dependencies"] = s3
        results["summary_checks"].extend(s3["checks"])
        if not s3["passed"]: results["passed_all"] = False

        # Stage 4: Directories
        s4 = initialize_project_directories()
        results["stages"]["directories"] = s4
        results["summary_checks"].extend(s4["checks"])
        if not s4["passed"]: results["passed_all"] = False

        # Stage 5: Environment & Config
        s5 = initialize_environment_configuration()
        results["stages"]["environment_config"] = s5
        results["summary_checks"].extend(s5["checks"])
        if not s5["passed"]: results["passed_all"] = False

        # Stage 6 & 7: APIs & Local AI
        s6 = validate_api_credentials()
        s7 = validate_local_ai_components()
        results["stages"]["api_credentials"] = s6
        results["stages"]["local_ai"] = s7
        results["summary_checks"].extend(s6["checks"])
        results["summary_checks"].extend(s7["checks"])

        # Stage 8 & 9: Chrome & Browser Profile
        s8_9 = inspect_and_setup_browser()
        results["stages"]["browser_setup"] = s8_9
        results["summary_checks"].extend(s8_9["checks"])
        if not s8_9["passed"]: results["passed_all"] = False

        # Stage 11: Titan Mail Outreach Configuration
        s11 = validate_titan_mail_configuration()
        results["stages"]["titan_mail"] = s11
        results["summary_checks"].extend(s11["checks"])

        # Stage 12: Telegram Bot Integration
        s12 = validate_telegram_bot_configuration(send_test_msg=send_telegram_test)
        results["stages"]["telegram_bot"] = s12
        results["summary_checks"].extend(s12["checks"])

        # Stage 13 & 15: Dry Run Health Check
        s13 = run_pipeline_dry_run_health_check()
        results["stages"]["pipeline_health"] = s13
        results["summary_checks"].extend(s13["checks"])
        if not s13["passed"]: results["passed_all"] = False

        # Stage 14: Browser Embedding Smoke Test
        if run_browser_test:
            s14 = run_browser_embedding_smoke_test()
            results["stages"]["browser_smoke_test"] = s14
            results["summary_checks"].extend(s14["checks"])
            if not s14["passed"]: results["passed_all"] = False

        # Update Setup State Persistence
        if results["passed_all"]:
            self.state_manager.mark_completed()
            logger.info("============================================================")
            logger.info(" [SETUP COMPLETE ✓] All required components are ready.")
            logger.info("============================================================")
        else:
            self.state_manager.save_state({"completed": False})
            logger.warning("[SETUP] Setup completed with warnings or blocking items.")

        # Write log report
        self._write_setup_log(results)
        return results

    def _write_setup_log(self, results: Dict[str, Any]) -> None:
        """Writes setup log report to logs/setup.log securely."""
        try:
            SETUP_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            log_lines = [
                "============================================================",
                f" AI THUMBNAIL STUDIO (TAI) SETUP LOG - {results['timestamp']}",
                "============================================================",
            ]
            for chk in results.get("summary_checks", []):
                log_lines.append(f"[{chk.get('status', ' ') }] {chk.get('name', '')}: {chk.get('detail', '')}")
            log_lines.append("============================================================")
            log_lines.append(f"OVERALL STATUS: {'PASS' if results['passed_all'] else 'WARNING/FAIL'}")
            log_lines.append("============================================================")

            SETUP_LOG_PATH.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        except Exception as exc:
            logger.debug(f"[SETUP_LOG] Error writing log file: {exc}")
