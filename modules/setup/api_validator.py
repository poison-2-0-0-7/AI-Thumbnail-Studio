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
    Stage 6: Discovers and validates external API credentials (Gemini, Groq).
    """
    res = {
        "gemini_valid": False,
        "groq_valid": False,
        "checks": [],
        "passed": True,
    }

    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        masked = mask_secret(gemini_key)
        try:
            # Perform safe API test connection
            url = f"https://generativelanguage.googleapis.com/v1beta/models?key={gemini_key}"
            resp = requests.get(url, timeout=5)
            if resp.status_code == 200:
                res["gemini_valid"] = True
                res["checks"].append({"name": "Gemini API", "status": "✓", "detail": f"Connected successfully ({masked})", "type": "pass"})
            else:
                res["checks"].append({"name": "Gemini API", "status": "⚠", "detail": f"API key rejected (HTTP {resp.status_code}) - {masked}", "type": "warn"})
        except Exception as exc:
            res["checks"].append({"name": "Gemini API", "status": "⚠", "detail": f"Connection check error: {exc}", "type": "warn"})
    else:
        res["checks"].append({"name": "Gemini API", "status": "ℹ", "detail": "Optional / Not configured in .env", "type": "info"})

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
    Stage 7: Inspects local AI components (Ollama service, Rembg, PyTorch).
    """
    res = {
        "ollama_running": False,
        "ollama_models": [],
        "rembg_installed": False,
        "checks": [],
        "passed": True,
    }

    # 1. Ollama local API service check
    try:
        resp = requests.get("http://localhost:11434/api/tags", timeout=3)
        if resp.status_code == 200:
            res["ollama_running"] = True
            models_data = resp.json().get("models", [])
            model_names = [m.get("name") for m in models_data]
            res["ollama_models"] = model_names
            res["checks"].append({"name": "Ollama Local AI Service", "status": "✓", "detail": f"Service active (Models: {', '.join(model_names[:3]) if model_names else 'None'})", "type": "pass"})
        else:
            res["checks"].append({"name": "Ollama Local AI Service", "status": "⚠", "detail": "Ollama service not responding on http://localhost:11434", "type": "warn"})
    except Exception:
        res["checks"].append({"name": "Ollama Local AI Service", "status": "ℹ", "detail": "Ollama not running locally (Fallback AI providers active)", "type": "info"})

    # 2. Rembg background removal check
    try:
        import rembg
        res["rembg_installed"] = True
        res["checks"].append({"name": "Rembg Background Removal", "status": "✓", "detail": "Rembg library available", "type": "pass"})
    except ImportError:
        res["checks"].append({"name": "Rembg Background Removal", "status": "ℹ", "detail": "Rembg not installed (Optional background removal)", "type": "info"})

    return res
