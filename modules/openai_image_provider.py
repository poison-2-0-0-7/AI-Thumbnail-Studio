"""
modules/openai_image_provider.py
================================

Phase 5.8.24 — Official OpenAI Images API Refusal Fallback Provider.

Provides a clean, decoupled, headless image generation provider wrapping the official
OpenAI Images API (default model: gpt-image-2). Used as a drop-in refusal fallback
when Gemini Web refuses prompts on public figures or biometric constraints.

Preserves the exact downstream artifact contract:
- Accepts source thumbnail and Stage 3 prompt package
- Generates/edits candidate image (1536x1024 native landscape)
- Safely decodes base64 payload
- Saves validated image to output_image_path
- Enforces zero browser dependencies, zero ChatGPT sessions, and server-side-only API keys.
"""

from __future__ import annotations

import base64
import datetime
import io
import json
import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from loguru import logger
from PIL import Image

# Configuration defaults
DEFAULT_OPENAI_IMAGE_MODEL: str = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2")
DEFAULT_OPENAI_IMAGE_SIZE: str = os.getenv("OPENAI_IMAGE_SIZE", "1536x1024")
DEFAULT_OPENAI_IMAGE_QUALITY: str = os.getenv("OPENAI_IMAGE_QUALITY", "high")
DEFAULT_OPENAI_IMAGE_OUTPUT_FORMAT: str = os.getenv("OPENAI_IMAGE_OUTPUT_FORMAT", "png")
DEFAULT_OPENAI_IMAGE_TIMEOUT_SECONDS: float = float(os.getenv("OPENAI_IMAGE_TIMEOUT_SECONDS", "180.0"))


class OpenAIErrorType(str, Enum):
    """Deterministic classification of OpenAI Image API error modes."""
    NONE = "NONE"
    PROVIDER_REFUSAL = "PROVIDER_REFUSAL"
    RATE_LIMIT = "RATE_LIMIT"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    AUTH_ERROR = "AUTH_ERROR"
    TIMEOUT = "TIMEOUT"
    INVALID_INPUT = "INVALID_INPUT"
    API_ERROR = "API_ERROR"


@dataclass(frozen=True)
class GenerationResult:
    """Structured result returned by OpenAIImageProvider."""
    success: bool
    output_path: Optional[Path]
    error_type: OpenAIErrorType
    error_message: str
    provider_metadata: Dict[str, Any] = field(default_factory=dict)


def sanitize_error_message(message: str, api_key: Optional[str] = None) -> str:
    """Ensures no API keys or sensitive authorization tokens leak in error messages."""
    sanitized = str(message)
    if api_key and len(api_key) > 6:
        sanitized = sanitized.replace(api_key, "[REDACTED_API_KEY]")
    # Also strip standard sk- proj- / sess- patterns if present
    sanitized = re.sub(r"sk-[A-Za-z0-9_-]{20,}", "[REDACTED_API_KEY]", sanitized)
    sanitized = re.sub(r"Bearer\s+[A-Za-z0-9_.-]+", "Bearer [REDACTED_TOKEN]", sanitized)
    return sanitized


def extract_prompt_from_package(prompt_package_path: Union[Path, str]) -> str:
    """
    Extracts canonical recreation prompt text from the prompt package.
    Follows exact priority: universal_prompt -> gemini_prompt -> compiled_prompt -> raw_prompt.
    """
    p_path = Path(prompt_package_path)
    if not p_path.exists():
        raise FileNotFoundError(f"Prompt package not found at {p_path}")

    raw_data = json.loads(p_path.read_text(encoding="utf-8"))
    if "universal_prompt" in raw_data and raw_data["universal_prompt"]:
        return str(raw_data["universal_prompt"]).strip()
    if "gemini_prompt" in raw_data and raw_data["gemini_prompt"]:
        return str(raw_data["gemini_prompt"]).strip()
    if "compiled_prompt" in raw_data and raw_data["compiled_prompt"]:
        return str(raw_data["compiled_prompt"]).strip()
    if "raw_prompt" in raw_data and raw_data["raw_prompt"]:
        return str(raw_data["raw_prompt"]).strip()
    raise ValueError(f"No usable prompt found in prompt package at {p_path}")


class OpenAIImageProvider:
    """
    Headless image generation provider for OpenAI Images API (gpt-image-2).
    Completely isolated from browser automation and personal sessions.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_OPENAI_IMAGE_MODEL,
        size: str = DEFAULT_OPENAI_IMAGE_SIZE,
        quality: str = DEFAULT_OPENAI_IMAGE_QUALITY,
        output_format: str = DEFAULT_OPENAI_IMAGE_OUTPUT_FORMAT,
        timeout_seconds: float = DEFAULT_OPENAI_IMAGE_TIMEOUT_SECONDS,
        client: Optional[Any] = None,
    ):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model
        self.size = size
        self.quality = quality
        self.output_format = output_format
        self.timeout_seconds = timeout_seconds
        self._client = client

    def _get_client(self) -> Any:
        """Lazily initializes the official OpenAI client or returns the injected mock client."""
        if self._client is not None:
            return self._client

        if not self.api_key:
            raise ValueError("OPENAI_API_KEY environment variable is not set and no key was provided.")

        try:
            import openai
            return openai.OpenAI(api_key=self.api_key, timeout=self.timeout_seconds)
        except ImportError:
            raise ImportError(
                "The 'openai' Python package is not installed. "
                "Install it with 'pip install openai' to use the official OpenAI API fallback."
            )

    def generate(
        self,
        prompt_package_path: Union[Path, str],
        reference_image_path: Optional[Union[Path, str]] = None,
        output_image_path: Optional[Union[Path, str]] = None,
        timeout_seconds: Optional[float] = None,
    ) -> GenerationResult:
        """
        Generates a thumbnail image via official OpenAI Images API and decodes base64 payload to disk.

        Args:
            prompt_package_path: Path to JSON prompt package.
            reference_image_path: Optional path to source thumbnail image.
            output_image_path: Destination path for generated image.
            timeout_seconds: Request timeout override.

        Returns:
            GenerationResult dataclass.
        """
        eff_timeout = timeout_seconds or self.timeout_seconds
        t_start = time.perf_counter()

        if not output_image_path:
            return GenerationResult(
                success=False,
                output_path=None,
                error_type=OpenAIErrorType.INVALID_INPUT,
                error_message="output_image_path must be specified",
            )

        out_path = Path(output_image_path).resolve()

        # Check centralized policy refusal interlock before making any external OpenAI API call
        vid_hint = ""
        try:
            pkg_p = Path(prompt_package_path)
            if pkg_p.exists():
                import json as _json
                vid_hint = str(_json.loads(pkg_p.read_text(encoding="utf-8")).get("video_id") or "").strip()
        except Exception:
            pass
        if not vid_hint and reference_image_path:
            vid_hint = Path(reference_image_path).stem
        if vid_hint:
            from modules.gemini_submission_ledger import authorize_gemini_submission
            qa_hint = out_path.parent if out_path.parent.name == vid_hint else None
            auth_res = authorize_gemini_submission(video_id=vid_hint, qa_dir=qa_hint, allow_artifact_recovery=False)
            if auth_res.is_policy_blocked:
                return GenerationResult(
                    success=False,
                    output_path=None,
                    error_type=OpenAIErrorType.PROVIDER_REFUSAL,
                    error_message=auth_res.reason,
                )

        out_path.parent.mkdir(parents=True, exist_ok=True)

        # 1. Extract prompt text
        try:
            prompt_text = extract_prompt_from_package(prompt_package_path)
        except Exception as exc:
            return GenerationResult(
                success=False,
                output_path=None,
                error_type=OpenAIErrorType.INVALID_INPUT,
                error_message=f"Failed to extract prompt from package: {exc}",
            )

        # 2. Check API key presence
        if not self.api_key and self._client is None:
            return GenerationResult(
                success=False,
                output_path=None,
                error_type=OpenAIErrorType.AUTH_ERROR,
                error_message="OPENAI_API_KEY environment variable is not configured.",
            )

        # 3. Obtain client
        try:
            client = self._get_client()
        except Exception as exc:
            clean_msg = sanitize_error_message(str(exc), self.api_key)
            return GenerationResult(
                success=False,
                output_path=None,
                error_type=OpenAIErrorType.AUTH_ERROR if "api_key" in clean_msg.lower() else OpenAIErrorType.API_ERROR,
                error_message=clean_msg,
            )

        # 4. Execute Generation with Bounded Retry for Rate Limits
        ref_path = Path(reference_image_path).resolve() if reference_image_path else None
        has_ref = ref_path is not None and ref_path.exists()

        b64_payload: Optional[str] = None
        error_result: Optional[GenerationResult] = None
        max_rate_limit_retries = 1

        for attempt in range(max_rate_limit_retries + 1):
            try:
                # If reference image is present, attempt images.edit first
                if has_ref:
                    try:
                        with open(ref_path, "rb") as img_file:
                            response = client.images.edit(
                                image=img_file,
                                prompt=prompt_text,
                                model=self.model,
                                size=self.size,
                                quality=self.quality,
                                output_format=self.output_format,
                                response_format="b64_json",
                            )
                    except Exception as edit_exc:
                        edit_msg = str(edit_exc).lower()
                        # If images.edit is unsupported or fails on input formatting, fall back to images.generate
                        if "not supported" in edit_msg or "unsupported" in edit_msg or "invalid image" in edit_msg:
                            logger.warning(
                                f"[OPENAI_IMAGE_PROVIDER] images.edit fallback to images.generate: {edit_exc}"
                            )
                            response = client.images.generate(
                                prompt=prompt_text,
                                model=self.model,
                                size=self.size,
                                quality=self.quality,
                                output_format=self.output_format,
                                response_format="b64_json",
                            )
                        else:
                            raise edit_exc
                else:
                    response = client.images.generate(
                        prompt=prompt_text,
                        model=self.model,
                        size=self.size,
                        quality=self.quality,
                        output_format=self.output_format,
                        response_format="b64_json",
                    )

                # Extract base64 payload
                if response and hasattr(response, "data") and len(response.data) > 0:
                    first_item = response.data[0]
                    if hasattr(first_item, "b64_json") and first_item.b64_json:
                        b64_payload = first_item.b64_json
                    elif isinstance(first_item, dict) and "b64_json" in first_item:
                        b64_payload = first_item["b64_json"]
                    elif hasattr(first_item, "url") and first_item.url:
                        # Fallback for legacy models returning URL
                        import urllib.request
                        with urllib.request.urlopen(first_item.url, timeout=eff_timeout) as url_resp:
                            raw_bytes = url_resp.read()
                            b64_payload = base64.b64encode(raw_bytes).decode("utf-8")

                if b64_payload:
                    break
                else:
                    error_result = GenerationResult(
                        success=False,
                        output_path=None,
                        error_type=OpenAIErrorType.API_ERROR,
                        error_message="Empty or missing image data in OpenAI response",
                    )
                    break

            except Exception as exc:
                classified_type, clean_err = self._classify_exception(exc)
                if classified_type == OpenAIErrorType.RATE_LIMIT and attempt < max_rate_limit_retries:
                    logger.warning(
                        f"[OPENAI_IMAGE_PROVIDER] Rate limit hit on attempt {attempt+1}. Retrying once after backoff..."
                    )
                    time.sleep(5.0)
                    continue
                else:
                    error_result = GenerationResult(
                        success=False,
                        output_path=None,
                        error_type=classified_type,
                        error_message=clean_err,
                    )
                    break

        if not b64_payload:
            return error_result or GenerationResult(
                success=False,
                output_path=None,
                error_type=OpenAIErrorType.API_ERROR,
                error_message="Image generation failed to return image data.",
            )

        # 5. Decode Base64 and Validate Image Integrity
        try:
            image_bytes = base64.b64decode(b64_payload)
            if not image_bytes or len(image_bytes) < 1024:
                return GenerationResult(
                    success=False,
                    output_path=None,
                    error_type=OpenAIErrorType.API_ERROR,
                    error_message=f"Decoded image data too small or empty ({len(image_bytes)} bytes)",
                )

            # Validate byte stream can be parsed as valid PIL image
            with Image.open(io.BytesIO(image_bytes)) as img:
                img.verify()

            # Write verified bytes to disk
            out_path.write_bytes(image_bytes)

            # Verify file exists on disk
            if not out_path.exists() or out_path.stat().st_size < 1024:
                return GenerationResult(
                    success=False,
                    output_path=None,
                    error_type=OpenAIErrorType.API_ERROR,
                    error_message="Failed to verify written output image on disk",
                )

        except Exception as exc:
            clean_err = sanitize_error_message(f"Image payload decode/write failed: {exc}", self.api_key)
            return GenerationResult(
                success=False,
                output_path=None,
                error_type=OpenAIErrorType.API_ERROR,
                error_message=clean_err,
            )

        elapsed = round(time.perf_counter() - t_start, 2)
        logger.info(
            f"\n[OPENAI_IMAGE_PROVIDER][SUCCESS]\noutput={out_path}\nmodel={self.model}\nelapsed={elapsed}s"
        )

        return GenerationResult(
            success=True,
            output_path=out_path,
            error_type=OpenAIErrorType.NONE,
            error_message="",
            provider_metadata={
                "model": self.model,
                "size": self.size,
                "quality": self.quality,
                "elapsed_seconds": elapsed,
                "bytes": len(image_bytes),
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            },
        )

    def generate_adapter(
        self,
        thumbnail_path: Union[Path, str],
        prompt_package_path: Union[Path, str],
        output_image_path: Union[Path, str],
        timeout_seconds: Optional[float] = None,
        **kwargs: Any,
    ) -> Tuple[bool, Optional[Path], str]:
        """
        Drop-in adapter signature matching generate_thumbnail_via_chatgpt_web().

        Returns:
            (success_boolean, output_image_path_or_None, status_or_error_message)
        """
        res = self.generate(
            prompt_package_path=prompt_package_path,
            reference_image_path=thumbnail_path,
            output_image_path=output_image_path,
            timeout_seconds=timeout_seconds,
        )
        if res.success:
            return True, res.output_path, "SUCCESS"
        else:
            prefix = "GENERATION_REFUSED" if res.error_type == OpenAIErrorType.PROVIDER_REFUSAL else res.error_type.value
            return False, None, f"{prefix}: {res.error_message}"

    def _classify_exception(self, exc: Exception) -> Tuple[OpenAIErrorType, str]:
        """Deterministically classifies API exceptions into structured OpenAIErrorType."""
        raw_msg = str(exc)
        clean_msg = sanitize_error_message(raw_msg, self.api_key)
        lower_msg = clean_msg.lower()

        # 1. Refusals / Safety / Policy
        if any(kw in lower_msg for kw in [
            "content policy", "safety guidelines", "safety system",
            "cannot generate", "can't generate", "policy violation",
            "unsupported content", "moderation", "violat", "refused",
            "cannot depict", "can't depict", "public figure",
        ]):
            return OpenAIErrorType.PROVIDER_REFUSAL, clean_msg

        # 2. Rate Limits
        if "rate_limit" in lower_msg or "429" in lower_msg or "too many requests" in lower_msg:
            return OpenAIErrorType.RATE_LIMIT, clean_msg

        # 3. Quota / Billing Exhausted
        if any(kw in lower_msg for kw in ["insufficient_quota", "quota", "billing", "credit balance", "exceeded your current quota"]):
            return OpenAIErrorType.QUOTA_EXHAUSTED, clean_msg

        # 4. Authentication / Permissions
        if any(kw in lower_msg for kw in ["401", "authentication", "invalid_api_key", "unauthorized", "permission_denied"]):
            return OpenAIErrorType.AUTH_ERROR, clean_msg

        # 5. Timeouts
        if any(kw in lower_msg for kw in ["timeout", "timed out", "deadline"]):
            return OpenAIErrorType.TIMEOUT, clean_msg

        # 6. Invalid Input
        if any(kw in lower_msg for kw in ["invalid_request", "invalid image", "bad request", "400"]):
            return OpenAIErrorType.INVALID_INPUT, clean_msg

        # Default: Generic API Error
        return OpenAIErrorType.API_ERROR, clean_msg


_global_openai_image_provider: Optional[OpenAIImageProvider] = None


def get_openai_image_provider() -> OpenAIImageProvider:
    """Returns the singleton instance of OpenAIImageProvider."""
    global _global_openai_image_provider
    if _global_openai_image_provider is None:
        _global_openai_image_provider = OpenAIImageProvider()
    return _global_openai_image_provider
