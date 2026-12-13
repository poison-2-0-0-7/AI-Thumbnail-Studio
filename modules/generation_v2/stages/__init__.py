"""
modules/generation_v2/stages/__init__.py
========================================

Independently executable stages for Generation Engine V2.
"""

from modules.generation_v2.stages.base import BaseStage
from modules.generation_v2.stages.worker_acquisition import WorkerAcquisitionStage
from modules.generation_v2.stages.session_preparation import SessionPreparationStage
from modules.generation_v2.stages.video_analysis import VideoAnalysisStage
from modules.generation_v2.stages.creative_brief import CreativeBriefStage
from modules.generation_v2.stages.thumbnail_attachment import ThumbnailAttachmentStage
from modules.generation_v2.stages.prompt_preparation import ImagePromptPreparationStage
from modules.generation_v2.stages.gemini_submission import GeminiSubmissionStage
from modules.generation_v2.stages.generation_monitor import GenerationMonitoringStage
from modules.generation_v2.stages.image_extraction import ImageExtractionStage
from modules.generation_v2.stages.output_validation import OutputValidationStage

__all__ = [
    "BaseStage",
    "WorkerAcquisitionStage",
    "SessionPreparationStage",
    "VideoAnalysisStage",
    "CreativeBriefStage",
    "ThumbnailAttachmentStage",
    "ImagePromptPreparationStage",
    "GeminiSubmissionStage",
    "GenerationMonitoringStage",
    "ImageExtractionStage",
    "OutputValidationStage",
]
