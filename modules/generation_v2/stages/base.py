"""
modules/generation_v2/stages/base.py
====================================

Base stage class for Stage Executor in Generation Engine V2.
Every stage provides strict input/output tracking, start/end timestamps,
timeouts, execution IDs, error classifications, and retry eligibility.
"""

from __future__ import annotations

import abc
import datetime
import time
import uuid
from typing import Any, Dict, Optional, Tuple
from loguru import logger

from modules.generation_v2.models import StageResult


class BaseStage(abc.ABC):
    """Abstract executable stage with standard lifecycle and telemetry contracts."""

    def __init__(self, stage_name: str, timeout_seconds: float = 60.0):
        self.stage_name = stage_name
        self.timeout_seconds = timeout_seconds

    def execute(self, context: Dict[str, Any]) -> StageResult:
        """
        Executes stage with bounded execution time, exception safety,
        and standardized StageResult output.
        """
        exec_id = f"{self.stage_name}-{uuid.uuid4().hex[:6]}"
        start_t = time.time()
        logger.info(f"[STAGE][START] {self.stage_name} (exec_id={exec_id}, timeout={self.timeout_seconds}s)")

        try:
            output_data, error_cls, error_msg, retryable = self._execute_internal(context, exec_id)
            end_t = time.time()
            success = (error_msg is None and error_cls is None)

            if success:
                logger.info(
                    f"[STAGE][SUCCESS] {self.stage_name} (exec_id={exec_id}) "
                    f"duration={end_t - start_t:.2f}s"
                )
            else:
                logger.error(
                    f"[STAGE][FAILURE] {self.stage_name} (exec_id={exec_id}) "
                    f"error={error_msg} class={error_cls} retryable={retryable}"
                )

            return StageResult(
                stage_name=self.stage_name,
                execution_id=exec_id,
                success=success,
                input_data=dict(context),
                output_data=output_data or {},
                start_time=start_t,
                end_time=end_t,
                timeout_seconds=self.timeout_seconds,
                error_classification=error_cls,
                error_message=error_msg,
                retry_eligibility=retryable,
            )

        except TimeoutError as te:
            end_t = time.time()
            logger.error(f"[STAGE][TIMEOUT] {self.stage_name} (exec_id={exec_id}) timeout={self.timeout_seconds}s")
            return StageResult(
                stage_name=self.stage_name,
                execution_id=exec_id,
                success=False,
                input_data=dict(context),
                output_data={},
                start_time=start_t,
                end_time=end_t,
                timeout_seconds=self.timeout_seconds,
                error_classification="STAGE_TIMEOUT",
                error_message=f"Stage execution exceeded timeout of {self.timeout_seconds}s: {te}",
                retry_eligibility=True,
            )

        except Exception as exc:
            end_t = time.time()
            logger.error(f"[STAGE][EXCEPTION] {self.stage_name} (exec_id={exec_id}) exc={exc}")
            return StageResult(
                stage_name=self.stage_name,
                execution_id=exec_id,
                success=False,
                input_data=dict(context),
                output_data={},
                start_time=start_t,
                end_time=end_t,
                timeout_seconds=self.timeout_seconds,
                error_classification="UNHANDLED_STAGE_EXCEPTION",
                error_message=str(exc),
                retry_eligibility=True,
            )

    @abc.abstractmethod
    def _execute_internal(
        self,
        context: Dict[str, Any],
        exec_id: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Optional[str], bool]:
        """
        Subclasses implement stage logic here.
        Returns:
            (output_data, error_classification, error_message, retry_eligibility)
        """
        pass
