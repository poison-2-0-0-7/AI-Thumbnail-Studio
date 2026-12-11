"""
api_validator.py
================
Stage 6 (API Credentials) & Stage 7 (Local AI Models) Validator for TAI Setup Wizard.

Validates Gemini API, Groq API, and Ollama local AI model availability safely.
"""

from __future__ import annotations

import os
import requests
from typing import Any, Dict, List
from loguru import logger

from modules.setup.config_manager import mask_secret


def validate_api_credentials() -> Dict[str, Any]:
    """
    Stage 6: Discovers and validates external API credentials (Gemini API primary).
    """
    res = {
        "gemini_valid": False,
        "groq_valid": False,
        "checks": [],
        "passed": True,
    }

    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    analysis_model = os.getenv("GEMINI_ANALYSIS_MODEL", "gemini-3.5-flash").strip()

    if gemini_key:
        masked = mask_secret(gemini_key)
        res["checks"].append({"name": "Gemini API Configuration", "status": "✓", "detail": f"Configured in environment ({masked})", "type": "pass"})
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{analysis_model}?key={gemini_key}"
            resp = requests.get(url, timeout=5)
            if resp.status_code == 200:
                res["gemini_valid"] = True
                res["checks"].append({"name": "Gemini API Connection", "status": "✓", "detail": f"Connection successful to {analysis_model}", "type": "pass"})
            else:
                # Try generic models endpoint
                gen_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={gemini_key}"
                gen_resp = requests.get(gen_url, timeout=5)
                if gen_resp.status_code == 200:
                    res["gemini_valid"] = True
                    res["checks"].append({"name": "Gemini API Connection", "status": "✓", "detail": "Connection successful", "type": "pass"})
                else:
                    res["checks"].append({"name": "Gemini API Connection", "status": "⚠", "detail": f"API key rejected (HTTP {resp.status_code}) - {masked}", "type": "warn"})
        except Exception as exc:
            res["checks"].append({"name": "Gemini API Connection", "status": "⚠", "detail": f"Connection check error: {exc}", "type": "warn"})
    else:
        res["checks"].append({"name": "Gemini API Configuration", "status": "ℹ", "detail": "Not configured in .env (Ollama/Qwen will be required as primary)", "type": "info"})

    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if groq_key:
        masked = mask_secret(groq_key)
        res["groq_valid"] = True
        res["checks"].append({"name": "Groq API", "status": "✓", "detail": f"Key present ({masked})", "type": "pass"})
    else:
        res["checks"].append({"name": "Groq API", "status": "ℹ", "detail": "Optional / Not configured in .env", "type": "info"})

    return res


def validate_local_ai_components() -> Dict[str, Any]:
    """
    Stage 7: Inspects local AI components (Ollama service, Qwen model, Rembg).
    """
    res = {
        "ollama_running": False,
        "qwen_model_available": False,
        "ollama_models": [],
        "rembg_installed": False,
        "checks": [],
        "passed": True,
    }

    from modules.qwen_thumbnail_prompt import check_ollama_availability, QWEN_MODEL_NAME

    gemini_configured = bool(os.getenv("GEMINI_API_KEY", "").strip())
    avail, msg = check_ollama_availability(QWEN_MODEL_NAME)

    if "Ollama is unreachable" not in msg:
        res["ollama_running"] = True
        res["checks"].append({"name": "Ollama Service", "status": "✓", "detail": "Ollama detected locally", "type": "pass"})

    if avail:
        res["qwen_model_available"] = True
        res["checks"].append({"name": "Qwen Vision Model", "status": "✓", "detail": f"Model '{QWEN_MODEL_NAME}' available for fallback", "type": "pass"})
    else:
        if gemini_configured:
            res["checks"].append({
                "name": "Ollama / Qwen Fallback",
                "status": "!",
                "detail": f"Ollama/Qwen unavailable — Gemini API will be used as primary without local fallback ({msg})",
                "type": "warn"
            })
        else:
            res["checks"].append({
                "name": "Ollama / Qwen Fallback",
                "status": "x",
                "detail": f"Ollama/Qwen unavailable: {msg}",
                "type": "error"
            })

    # Rembg background removal check
    try:
        import rembg
        res["rembg_installed"] = True
        res["checks"].append({"name": "Rembg Background Removal", "status": "✓", "detail": "Rembg library available", "type": "pass"})
    except ImportError:
        res["checks"].append({"name": "Rembg Background Removal", "status": "ℹ", "detail": "Rembg not installed (Optional background removal)", "type": "info"})

    return res
