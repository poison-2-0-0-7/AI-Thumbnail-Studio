"""
models.py
=========

Pydantic data models for the AI Thumbnail Studio pipeline (Modules 1–4).

Includes:
- :class:`VideoStatus` — Enumeration of video processing outcomes.
- :class:`VideoMetadata` — Strongly-typed container for extracted YouTube metadata (Module 2).
- :class:`ThumbnailData` — Container associating video metadata with local thumbnail paths (Module 3).
- :class:`ThumbnailUnderstanding` — Complete diagnostic analysis package (Module 4).

This module has zero internal dependencies and can be imported safely anywhere in the project.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class VideoStatus(str, Enum):
    """Terminal outcome of a ``process_video`` call."""

    SUCCESS = "success"
    ERROR = "error"


class AnalysisStatus(str, Enum):
    """Terminal outcome of thumbnail understanding."""

    SUCCESS = "success"
    PARTIAL = "partial"
    ERROR = "error"


class EvidenceSource(str, Enum):
    """Origin of a reported diagnostic fact."""

    VISUAL = "visual"
    OCR = "ocr"
    VIDEO_METADATA = "video_metadata"
    TRANSCRIPT = "transcript"


class ColorTemperature(str, Enum):
    """Overall chromatic temperature classification."""

    WARM = "warm"
    COOL = "cool"
    NEUTRAL = "neutral"
    BIMODAL = "bimodal"


class GridZone(str, Enum):
    """3x3 Rule-of-Thirds Grid Zone."""

    TOP_LEFT = "top-left"
    TOP_CENTER = "top-center"
    TOP_RIGHT = "top-right"
    CENTER_LEFT = "center-left"
    CENTER = "center"
    CENTER_RIGHT = "center-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_CENTER = "bottom-center"
    BOTTOM_RIGHT = "bottom-right"


# ---------------------------------------------------------------------------
# Module 2 — YouTube Metadata Extractor Models
# ---------------------------------------------------------------------------


class VideoMetadata(BaseModel):
    """
    Strongly-typed record holding information extracted from a single YouTube video.

    All fields that YouTube may legitimately omit (counts, language, transcript)
    are typed as ``Optional`` with a ``None`` default so that the model is
    constructible from partial data. The ``status`` field signals the overall
    outcome of the extraction pipeline.

    Attributes:
        video_id:      YouTube video identifier (11-char alphanumeric).
        title:         Video title as shown on YouTube.
        uploader:      Human-readable channel name (e.g. "MrBeast").
        uploader_id:   Channel handle or legacy username (e.g. "@MrBeast").
        channel_id:    Opaque channel identifier (e.g. "UCX6OQ3DkcsbYNE6H8uQQuVA").
        status:        ``"success"`` on clean extraction; ``"error"`` on failure.
        description:   Full video description.
        upload_date:   ISO-8601 date string ``YYYY-MM-DD`` derived from raw ``YYYYMMDD``.
        duration:      Video length in whole seconds.
        view_count:    Total view count at time of extraction.
        like_count:    Like count; ``None`` when hidden.
        thumbnail_url: URL of the video's highest-quality static thumbnail.
        categories:    YouTube category list.
        tags:          Creator-supplied tag list.
        transcript:    Full transcript text, whitespace-joined.
        language:      BCP-47 language code, e.g. ``"en"``.
        error_message: Human-readable reason when ``status == "error"``.
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    # --- required fields (always populated on success) ---
    video_id: str
    title: str
    uploader: str
    uploader_id: str
    channel_id: str
    status: Literal["success", "error"] = "success"

    # --- optional fields ---
    description: Optional[str] = None
    upload_date: Optional[str] = None
    duration: Optional[int] = None
    view_count: Optional[int] = None
    like_count: Optional[int] = None
    thumbnail_url: Optional[str] = None
    categories: list[str] = []
    tags: list[str] = []
    transcript: Optional[str] = None
    language: Optional[str] = None
    error_message: Optional[str] = None

    # --- validators ---

    @field_validator("video_id")
    @classmethod
    def video_id_must_not_be_empty(cls, v: str) -> str:
        """Reject blank video IDs."""
        if not v or not v.strip():
            raise ValueError("video_id must not be empty")
        return v.strip()

    @field_validator("upload_date")
    @classmethod
    def upload_date_format(cls, v: Optional[str]) -> Optional[str]:
        """Accept ``None``, ``YYYY-MM-DD``, or raw yt-dlp ``YYYYMMDD``."""
        if v is None:
            return v
        v = v.strip()
        # Already ISO-8601
        if len(v) == 10 and v[4] == "-" and v[7] == "-":
            return v
        # yt-dlp raw format → ISO-8601
        if len(v) == 8 and v.isdigit():
            return f"{v[:4]}-{v[4:6]}-{v[6:8]}"
        # Unknown format — pass through unchanged
        return v

    @field_validator("categories", "tags", mode="before")
    @classmethod
    def coerce_none_to_empty_list(cls, v: object) -> list:
        """Turn ``None`` (which yt-dlp sometimes emits) into ``[]``."""
        if v is None:
            return []
        return list(v)


# ---------------------------------------------------------------------------
# Module 3 — Downloaded Thumbnail Models
# ---------------------------------------------------------------------------


class ThumbnailData(BaseModel):
    """
    Output of Module 3 (Thumbnail Downloader).

    Combines the immutable VideoMetadata object with the local filesystem
    path of the downloaded thumbnail image.
    """

    model_config = ConfigDict(frozen=True)

    metadata: VideoMetadata
    thumbnail_path: str


# ---------------------------------------------------------------------------
# Module 4 — Spatial Bounding Box [0.0, 1.0]
# ---------------------------------------------------------------------------


class BoundingBox(BaseModel):
    """
    Normalized spatial bounding box in ``[0.0, 1.0]``.
    Origin (0.0, 0.0) is Top-Left; (1.0, 1.0) is Bottom-Right.
    """

    model_config = ConfigDict(frozen=True)

    x_min: float
    y_min: float
    x_max: float
    y_max: float

    @field_validator("x_min", "y_min", "x_max", "y_max")
    @classmethod
    def clamp_unit(cls, v: float) -> float:
        """Clamp coordinates into ``[0.0, 1.0]`` to absorb rounding."""
        return max(0.0, min(1.0, float(v)))

    @property
    def width(self) -> float:
        """Bounding box normalized width."""
        return max(0.0, self.x_max - self.x_min)

    @property
    def height(self) -> float:
        """Bounding box normalized height."""
        return max(0.0, self.y_max - self.y_min)

    @property
    def area(self) -> float:
        """Bounding box normalized area fraction."""
        return self.width * self.height

    @property
    def center_x(self) -> float:
        """Horizontal midpoint coordinate."""
        return (self.x_min + self.x_max) / 2.0

    @property
    def center_y(self) -> float:
        """Vertical midpoint coordinate."""
        return (self.y_min + self.y_max) / 2.0


# ---------------------------------------------------------------------------
# Module 4 — Sub-Models (Visual Diagnostics)
# ---------------------------------------------------------------------------


class ImageGeometry(BaseModel):
    """Basic image dimensions, format, and sharpness."""

    model_config = ConfigDict(frozen=True)

    width: int
    height: int
    aspect_ratio: float
    format: str
    file_size_bytes: int
    sharpness_score: float  # Laplacian variance normalized [0.0, 1.0]
    is_standard_16_9: bool


class TextRegion(BaseModel):
    """Individual detected text snippet with spatial location."""

    model_config = ConfigDict(frozen=True)

    text: str
    bbox: BoundingBox
    confidence: float
    reading_order: int
    approximate_font_scale: float  # Fraction of canvas height [0.0, 1.0]


class OCRAnalysis(BaseModel):
    """Complete OCR extraction results."""

    model_config = ConfigDict(frozen=True)

    has_text: bool
    detected_regions: list[TextRegion] = []
    full_extracted_text: str = ""
    total_text_area_ratio: float = 0.0  # Sum of text box areas / canvas area
    average_confidence: float = 0.0
    is_high_confidence: bool = False


class FaceDetail(BaseModel):
    """Detected human face properties without biometric identification."""

    model_config = ConfigDict(frozen=True)

    bbox: BoundingBox
    confidence: float
    prominence_ratio: float  # Face area / canvas area
    grid_zone: GridZone
    approximate_expression: Optional[str] = None  # e.g. "smiling", "surprised", "neutral", None
    approximate_pose: Optional[str] = None  # e.g. "frontal", "profile", "three-quarter", None


class FaceAnalysis(BaseModel):
    """Aggregated face detection results."""

    model_config = ConfigDict(frozen=True)

    has_face: bool
    face_count: int = 0
    primary_face: Optional[FaceDetail] = None
    all_faces: list[FaceDetail] = []
    dominant_face_prominence: float = 0.0


class DetectedObject(BaseModel):
    """Individual localized foreground object or prop."""

    model_config = ConfigDict(frozen=True)

    label: str
    confidence: float
    bbox: BoundingBox
    prominence_ratio: float
    grid_zone: GridZone


class SubjectCandidate(BaseModel):
    """
    Evidence-based subject candidate detected in the thumbnail.
    M4 reports candidate measurements; M5 chooses the primary focal subject.
    """

    model_config = ConfigDict(frozen=True)

    label: str  # e.g. "face", "person", "laptop", "car"
    candidate_type: Literal["face", "person", "object"]
    bbox: BoundingBox
    prominence_area_ratio: float  # Area / canvas area [0.0, 1.0]
    centrality_score: float  # Closeness to canvas center [0.0, 1.0]
    contrast_separation: float  # Luminance delta against background [0.0, 1.0]
    confidence: float  # Detection confidence [0.0, 1.0]


class ObjectAnalysis(BaseModel):
    """Aggregated object detection diagnostics and subject candidates."""

    model_config = ConfigDict(frozen=True)

    has_objects: bool
    detected_objects: list[DetectedObject] = []
    subject_candidates: list[SubjectCandidate] = []


class DominantColor(BaseModel):
    """Dominant color entry in RGB + Hex with coverage ratio."""

    model_config = ConfigDict(frozen=True)

    r: int
    g: int
    b: int
    hex_code: str
    coverage_ratio: float  # Fraction of total pixels [0.0, 1.0]


class ColorAnalysis(BaseModel):
    """Color, luminance, and chromatic diagnostics."""

    model_config = ConfigDict(frozen=True)

    dominant_palette: list[DominantColor] = []
    mean_brightness: float  # [0.0, 1.0]
    contrast_ratio: float  # Standard deviation of luminance [0.0, 1.0]
    mean_saturation: float  # [0.0, 1.0]
    color_temperature: ColorTemperature
    foreground_background_contrast: float  # Luminance delta [0.0, 1.0]


class CompositionAnalysis(BaseModel):
    """Spatial balance, clutter, and safe zone compliance."""

    model_config = ConfigDict(frozen=True)

    primary_focal_point: tuple[float, float]  # (x, y) center of mass [0.0, 1.0]
    primary_grid_zone: GridZone
    rule_of_thirds_aligned: bool
    negative_space_ratio: float  # Fraction of clean/open canvas [0.0, 1.0]
    clutter_index: float  # Edge density / clutter score [0.0, 1.0]
    edge_density: float  # Fraction of high-frequency edge pixels [0.0, 1.0]
    text_subject_overlap_detected: bool
    text_subject_overlap_ratio: float  # IoU / overlap area ratio [0.0, 1.0]
    youtube_badge_conflict_detected: bool  # Element in bottom-right safe zone


class MobileReadability(BaseModel):
    """Concrete, measurable small-screen viewport diagnostics."""

    model_config = ConfigDict(frozen=True)

    subject_area_ratio: float  # Canvas area fraction of largest subject candidate [0.0, 1.0]
    foreground_background_contrast: float  # Luminance delta between subject and background [0.0, 1.0]
    text_area_ratio: float  # Canvas area fraction covered by text [0.0, 1.0]
    text_readability_score: float  # Computed from font height fraction & contrast [0.0, 1.0]
    mobile_clarity_score: float  # Composite: 0.35*subject_area + 0.35*contrast + 0.30*(1-clutter) [0.0, 1.0]


# ---------------------------------------------------------------------------
# Module 4 — Sub-Models (Video Context & Evidence Separation)
# ---------------------------------------------------------------------------


class VideoContext(BaseModel):
    """Deterministic, rule-based contextual facts from video metadata/transcript."""

    model_config = ConfigDict(frozen=True)

    verified_title: str
    channel_name: str
    categories: list[str] = []
    tags: list[str] = []
    has_transcript: bool = False
    transcript_word_count: int = 0
    transcript_duration_seconds: Optional[int] = None
    transcript_words_per_minute: Optional[float] = None
    top_thematic_keywords: list[tuple[str, int]] = []  # [(keyword, frequency), ...]
    title_key_phrases: list[str] = []


class EvidenceItem(BaseModel):
    """Structured evidence tag tying a claim to its verified source."""

    model_config = ConfigDict(frozen=True)

    claim: str
    source: EvidenceSource
    confidence: float
    reference_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Master Output Model: ThumbnailUnderstanding
# ---------------------------------------------------------------------------


class ThumbnailUnderstanding(BaseModel):
    """
    Complete, authoritative Module 4 diagnostic package.
    Consolidated output consumed by Module 5 (Redesign Strategy Engine).
    """

    model_config = ConfigDict(frozen=True)

    video_id: str
    source_thumbnail_path: str
    image_geometry: ImageGeometry
    ocr_analysis: OCRAnalysis
    face_analysis: FaceAnalysis
    object_analysis: ObjectAnalysis
    color_analysis: ColorAnalysis
    composition_analysis: CompositionAnalysis
    mobile_readability: MobileReadability
    video_context: VideoContext
    evidence_trail: list[EvidenceItem] = []
    status: AnalysisStatus = AnalysisStatus.SUCCESS
    error_message: Optional[str] = None
    duration_seconds: float = 0.0
    analyzed_at: str

    @field_validator("video_id")
    @classmethod
    def video_id_must_not_be_empty(cls, v: str) -> str:
        """Reject blank video IDs."""
        if not v or not v.strip():
            raise ValueError("video_id must not be empty")
        return v.strip()


# ---------------------------------------------------------------------------
# Module 5 — Redesign Strategy Engine Models
# ---------------------------------------------------------------------------


class StrategyStatus(str, Enum):
    """Terminal outcome of redesign strategy generation."""

    SUCCESS = "success"
    PARTIAL = "partial"
    ERROR = "error"


class StrategicAction(str, Enum):
    """Core directive action for a thumbnail element."""

    PRESERVE = "preserve"
    IMPROVE = "improve"
    REMOVE = "remove"
    REPOSITION = "reposition"
    RESIZE = "resize"
    RECOMPOSE = "recompose"


class StrategyPriority(str, Enum):
    """Priority level based on measured diagnostic severity."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class StrategyDecision(BaseModel):
    """Single evidence-backed strategic decision."""

    model_config = ConfigDict(frozen=True)

    action: StrategicAction
    category: str
    target_element: str
    recommendation: str
    rationale: str
    evidence_claims: list[str] = Field(default_factory=list)
    priority: StrategyPriority
    confidence: float


class SubjectStrategy(BaseModel):
    """Strategic focal subject guidance."""

    model_config = ConfigDict(frozen=True)

    chosen_primary_subject: Optional[str] = None
    subject_type: Optional[str] = None
    target_canvas_area_ratio: float = 0.25
    preserve_facial_identity: bool = False
    framing_recommendation: str = ""


class TextStrategy(BaseModel):
    """Strategic text overlay guidance."""

    model_config = ConfigDict(frozen=True)

    has_text_to_preserve: bool = False
    text_content_to_preserve: str = ""
    reposition_needed: bool = False
    target_grid_zone: Optional[GridZone] = None
    avoid_youtube_badge: bool = True
    contrast_enhancement_needed: bool = False


class CompositionStrategy(BaseModel):
    """Spatial balance, clutter, and rule-of-thirds guidance."""

    model_config = ConfigDict(frozen=True)

    target_rule_of_thirds_alignment: bool = True
    target_negative_space_ratio: float = 0.35
    clutter_reduction_needed: bool = False
    badge_safe_zone_enforced: bool = True


class ColorStrategy(BaseModel):
    """Chromatic, luminance, and contrast targets."""

    model_config = ConfigDict(frozen=True)

    preserve_color_character: bool = True
    target_color_temperature: Optional[ColorTemperature] = None
    contrast_boost_needed: bool = False
    target_contrast_ratio: float = 0.65
    target_dominant_palette: list[str] = Field(default_factory=list)


class BackgroundStrategy(BaseModel):
    """Background treatment and depth guidance."""

    model_config = ConfigDict(frozen=True)

    simplify_background: bool = False
    increase_depth_separation: bool = False
    background_treatment: str = ""


class MobileStrategy(BaseModel):
    """Concrete small-viewport target metrics."""

    model_config = ConfigDict(frozen=True)

    target_subject_area_ratio: float = 0.25
    target_text_readability_score: float = 0.75
    target_mobile_clarity_score: float = 0.70


class DesignIntent(BaseModel):
    """Explicit strategic creative additions distinct from visual facts."""

    model_config = ConfigDict(frozen=True)

    intent_type: str
    description: str
    rationale: str


class RedesignStrategy(BaseModel):
    """
    Complete, authoritative Module 5 strategic redesign package.
    Consolidated output consumed by Module 6 (Gemini Prompt Compiler).
    """

    model_config = ConfigDict(frozen=True)

    video_id: str
    source_thumbnail_path: str
    preserve_actions: list[StrategyDecision] = Field(default_factory=list)
    improvement_actions: list[StrategyDecision] = Field(default_factory=list)
    removal_actions: list[StrategyDecision] = Field(default_factory=list)
    reposition_actions: list[StrategyDecision] = Field(default_factory=list)
    resize_actions: list[StrategyDecision] = Field(default_factory=list)
    subject_strategy: SubjectStrategy
    text_strategy: TextStrategy
    composition_strategy: CompositionStrategy
    color_strategy: ColorStrategy
    background_strategy: BackgroundStrategy
    mobile_strategy: MobileStrategy
    design_intents: list[DesignIntent] = Field(default_factory=list)
    primary_redesign_goals: list[str] = Field(default_factory=list)
    overall_confidence: float = 0.0
    status: StrategyStatus = StrategyStatus.SUCCESS
    error_message: Optional[str] = None
    duration_seconds: float = 0.0
    generated_at: str

    @field_validator("video_id")
    @classmethod
    def video_id_must_not_be_empty(cls, v: str) -> str:
        """Reject blank video IDs."""
        if not v or not v.strip():
            raise ValueError("video_id must not be empty")
        return v.strip()


# ---------------------------------------------------------------------------
# Module 6 — Gemini Prompt Builder Models
# ---------------------------------------------------------------------------


class PromptCompilerStatus(str, Enum):
    """Terminal outcome of prompt compilation."""

    SUCCESS = "success"
    PARTIAL = "partial"
    ERROR = "error"


class GeminiPromptPackage(BaseModel):
    """
    Complete, authoritative Module 6 prompt compilation package.
    Consolidated output consumed by Module 7 (Gemini App Automation).
    """

    model_config = ConfigDict(frozen=True)

    video_id: str
    source_thumbnail_path: str
    compiled_prompt: str
    system_instruction: str
    task_instruction: str
    preservation_instructions: list[str] = Field(default_factory=list)
    subject_instructions: list[str] = Field(default_factory=list)
    composition_instructions: list[str] = Field(default_factory=list)
    text_instructions: list[str] = Field(default_factory=list)
    background_instructions: list[str] = Field(default_factory=list)
    color_instructions: list[str] = Field(default_factory=list)
    lighting_instructions: list[str] = Field(default_factory=list)
    mobile_readability_instructions: list[str] = Field(default_factory=list)
    negative_instructions: list[str] = Field(default_factory=list)
    output_requirements: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    validation_status: bool = True
    compiler_version: str = "6.0.0"
    status: PromptCompilerStatus = PromptCompilerStatus.SUCCESS
    error_message: Optional[str] = None
    duration_seconds: float = 0.0
    generated_at: str

    @field_validator("video_id")
    @classmethod
    def video_id_must_not_be_empty(cls, v: str) -> str:
        """Reject blank video IDs."""
        if not v or not v.strip():
            raise ValueError("video_id must not be empty")
        return v.strip()


