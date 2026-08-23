"""
base_source.py
==============
Abstract base class defining the contract for all email discovery source adapters.
"""

from __future__ import annotations

import abc
import time
from typing import Optional
from loguru import logger

from modules.email_discovery.models import DiscoveryContext, SourceAttempt
from modules.email_discovery.states import EmailDiscoveryStatus, SourceType


class BaseSourceAdapter(abc.ABC):
    """Abstract base class for isolated email discovery source adapters."""

    source_type: SourceType
    max_retries: int = 1
    timeout_seconds: float = 6.0

    def discover(self, context: DiscoveryContext) -> SourceAttempt:
        """
        Executes source discovery with bounded retries, duration measurement,
        and structured exception safety.
        """
        start_time = time.perf_counter()
        last_exception: Optional[Exception] = None

        for attempt_idx in range(self.max_retries + 1):
            try:
                attempt_result = self._execute_discovery(context)
                duration_ms = (time.perf_counter() - start_time) * 1000.0

                # Return attempt with timing and retry count populated
                return SourceAttempt(
                    source=self.source_type,
                    status=attempt_result.status,
                    candidates=attempt_result.candidates,
                    source_url=attempt_result.source_url,
                    evidence=attempt_result.evidence,
                    duration_ms=duration_ms,
                    error_type=attempt_result.error_type,
                    error_message=attempt_result.error_message,
                    retry_count=attempt_idx,
                )

            except TimeoutError as exc:
                last_exception = exc
                logger.warning(
                    f"[EMAIL_DISCOVERY][{self.source_type}] Timeout on attempt {attempt_idx + 1}: {exc}"
                )
            except Exception as exc:
                last_exception = exc
                logger.warning(
                    f"[EMAIL_DISCOVERY][{self.source_type}] Error on attempt {attempt_idx + 1}: {exc}"
                )

        duration_ms = (time.perf_counter() - start_time) * 1000.0
        error_type_name = type(last_exception).__name__ if last_exception else "UnknownError"
        error_msg = str(last_exception) if last_exception else "Execution failed after retries"

        return SourceAttempt(
            source=self.source_type,
            status=EmailDiscoveryStatus.EXTRACTION_ERROR,
            candidates=[],
            source_url=None,
            evidence=None,
            duration_ms=duration_ms,
            error_type=error_type_name,
            error_message=error_msg,
            retry_count=self.max_retries,
        )

    @abc.abstractmethod
    def _execute_discovery(self, context: DiscoveryContext) -> SourceAttempt:
        """Subclasses implement specific extraction logic."""
        raise NotImplementedError
