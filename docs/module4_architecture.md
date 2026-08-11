# MODULE 4 — THUMBNAIL UNDERSTANDING ENGINE
## Complete Architecture Specification (Revised)

---

## 1. Executive Summary

Module 4 (**Thumbnail Understanding Engine**) is the multi-modal visual and semantic diagnostic layer of the AI Thumbnail Studio pipeline. It analyzes a creator's existing downloaded YouTube thumbnail alongside verified video context (title, description, tags, categories, and full captions/transcript) to formulate a comprehensive, structured diagnostic representation of the thumbnail's current state.

```
┌─────────────────────────────────────────────────────────────┐
│  Module 2: YouTube Metadata & Transcript Extractor          │
│  (Video title, description, categories, full transcript)    │
└──────────────────────────────┬──────────────────────────────┘
                               │ [ VideoMetadata ]
                               ▼
┌─────────────────────────────────────────────────────────────┐
│  Module 3: YouTube Thumbnail Downloader                     │
│  (Verified high-resolution thumbnail image on disk)         │
└──────────────────────────────┬──────────────────────────────┘
                               │ [ ThumbnailData ]
                               ▼
┌─────────────────────────────────────────────────────────────┐
│  MODULE 4: THUMBNAIL UNDERSTANDING ENGINE                   │
│  - Image Geometry, Aspect Ratio & Laplacian Sharpness       │
│  - Offline OCR Text Extraction (EasyOCR Engine)             │
│  - Face & Pose Profiling (Without Biometric Naming)         │
│  - Subject Candidate Detection & Prominence Measurement     │
│  - Dominant Color, Brightness, Contrast & Temperature       │
│  - Spatial Grid Alignment, Negative Space & Clutter Index   │
│  - Deterministic Mobile Viewport Readability Diagnostics    │
│  - Rule-Based Video Context & Keyword Frequency Extraction  │
│  - Strict Visual vs. Video Evidence Separation              │
│  - Pure Local / Offline Execution (0 Cloud API Cost)        │
└──────────────────────────────┬──────────────────────────────┘
                               │ [ ThumbnailUnderstanding ]
                               ▼
┌─────────────────────────────────────────────────────────────┐
│  Module 5: Redesign Strategy Engine                         │
│  (Strategic decisions: target layout, safe zones, colors)   │
└─────────────────────────────────────────────────────────────┘
```

Module 4 is strictly an **ANALYSIS** engine. It answers one foundational question:
> *"What visual elements, text overlays, subject candidates, colors, and compositional properties are actually present in the creator's thumbnail, and what verified contextual facts from the video help us understand the narrative context?"*

### Architectural Pillars
- **Strict Analytical Scope ("What Is There?")**: Module 4 measures, localizes, and classifies existing reality. It does **NOT** make redesign decisions, suggest modifications, formulate prompts, or generate images.
- **Subject Candidate Observation (No Premature Designation)**: Module 4 detects, measures, and reports all subject candidates (faces, persons, objects) with area ratios, centrality, and contrast. **Module 5** decides which candidate is chosen as the primary focal subject for redesign.
- **Strict Evidence Separation (Visual vs. Video Context)**: Every extracted fact is tagged with its origin (`VISUAL`, `OCR`, `VIDEO_METADATA`, `TRANSCRIPT`). A person or prop mentioned in the video transcript is never claimed as visually present in the thumbnail unless detected by computer vision.
- **Deterministic Transcript Processing (Zero Hidden LLM)**: Contextual extraction from title, description, and transcript is performed via rule-based tokenization, stopword filtering, and frequency analysis. No LLM or hidden semantic inference is used in Module 4.
- **Concrete, Measurable Visual Metrics**: Replaces subjective scores with mathematically defined metrics (`subject_area_ratio`, `foreground_background_contrast`, `text_area_ratio`, `clutter_index`, `edge_density`, `text_readability_score`, `mobile_clarity_score`).
- **100% Offline & Zero Cloud API Cost**: Operates entirely locally using lightweight, robust computer vision and text analysis libraries. Marginal API cost per creator lead is **₹0.00**.
- **Privacy & Safety by Design**: Detects faces, bounding boxes, expressions, and prominence without identifying persons, generating names, or inferring sensitive demographic attributes.
- **Graceful Multi-Tier Degradation**: Failure in any optional visual inspection stage (e.g. face detection or OCR) degrades cleanly to a partial status with descriptive diagnostics without halting the pipeline.
- **Decoupled Persistence & Never-Raise Guarantee**: Persists outputs atomically to `data/analysis/{video_id}.json`. The top-level entry point `understand_thumbnail()` catches all unhandled exceptions and guarantees safe error object return.

---

## 2. Current Repository Findings & Foundation

An audit of the cleaned foundation confirms that Modules 1–3 are fully operational and verified by **207 passing tests**:

### 2.1 Existing Upstream Contracts ([`modules/models.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/models.py))
- [`VideoStatus`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/models.py#L28-L34): Enum (`SUCCESS = "success"`, `ERROR = "error"`).
- [`VideoMetadata`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/models.py#L40-L125): Frozen Pydantic model containing:
  - Required: `video_id` (str), `title` (str), `uploader` (str), `uploader_id` (str), `channel_id` (str), `status` (Literal["success", "error"]).
  - Optional: `description` (Optional[str]), `upload_date` (Optional[str]), `duration` (Optional[int]), `view_count` (Optional[int]), `like_count` (Optional[int]), `thumbnail_url` (Optional[str]), `categories` (list[str]), `tags` (list[str]), `transcript` (Optional[str]), `language` (Optional[str]), `error_message` (Optional[str]).
- [`ThumbnailData`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/models.py#L132-L144): Frozen Pydantic model combining `metadata: VideoMetadata` and `thumbnail_path: str`.

### 2.2 Existing Configuration ([`modules/config.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/config.py))
- `PROJECT_ROOT`, `LOG_DIR`, `DEFAULT_CSV_PATH`, `DEFAULT_THUMBNAIL_DIR`.
- Logging formats and filesystem paths for Modules 1–3.

---

## 3. Module 4 Responsibilities

1. **Input Validation**: Verifying that `ThumbnailData` / `VideoMetadata` is valid and that the local thumbnail image file exists, is non-empty, and can be decoded.
2. **Image Geometry & Quality Inspection**: Measuring pixel width, height, aspect ratio, image format, filesize, and sharpness (Laplacian variance).
3. **Text & Typography Extraction (OCR)**: Detecting all visible text regions, bounding boxes, confidence scores, reading order, and canvas text coverage ratio via EasyOCR.
4. **Face & Person Analysis**: Detecting human faces, bounding boxes, center coordinates, face count, canvas prominence, and high-level expression/pose when reliably supported.
5. **Subject Candidate Detection & Localization**: Detecting foreground subjects and secondary props, computing normalized bounding boxes $[0.0, 1.0]$, prominence area ratios, centrality, and foreground-background contrast separation.
6. **Background & Depth Analysis**: Measuring background complexity, edge density, and depth-of-field blur cues.
7. **Color & Lighting Diagnostics**: Computing dominant color palette (k-means), mean brightness, contrast ratio (luminance standard deviation), saturation, and overall color temperature (`warm`, `cool`, `neutral`, `bimodal`).
8. **Composition & Spatial Layout Analysis**: Mapping normalized bounding boxes to a $3 \times 3$ rule-of-thirds grid, computing negative space ratio, visual clutter index, text-subject overlap, and YouTube UI badge conflict.
9. **Mobile Readability Diagnostics**: Computing deterministic diagnostic scores for text legibility, subject visibility, and mobile clarity.
10. **Video Context & Transcript Entity Association**: Extracting verified topics, keywords, and statistics from title/description/transcript via deterministic tokenization while keeping them cleanly segregated from visual evidence.
11. **Evidence & Confidence Tagging**: Explicitly tagging every observation with its source (`VISUAL`, `OCR`, `VIDEO_METADATA`, `TRANSCRIPT`) and confidence score $[0.0, 1.0]$.
12. **Atomic Caching & Persistence**: Persisting analysis results to `data/analysis/{video_id}.json` using atomic replace operations.
13. **Safety Boundary Enforcement**: Catching all unhandled exceptions at top level so that callers receive a structured `ThumbnailUnderstanding` with `status="error"` instead of an unhandled crash.

---

## 4. Module 4 Non-Responsibilities (Strict Boundaries)

Module 4 must **NEVER**:
- Make redesign decisions (e.g. deciding to remove an object, alter text, change background, or boost contrast) $\rightarrow$ **Module 5**.
- Select the "winning" primary subject for the redesign (it only reports candidate prominence measurements) $\rightarrow$ **Module 5**.
- Formulate prompts for Gemini or any image generation model $\rightarrow$ **Module 6**.
- Invoke Gemini App, Gemini API, or browser automation $\rightarrow$ **Module 7**.
- Generate, synthesize, edit, or upscale images $\rightarrow$ **Module 7**.
- Perform biometric identification, generate names of creators, or infer ethnicity/demographics.
- Fabricate OCR text or infer visual objects from transcript text alone.
- Call external cloud APIs or incur per-thumbnail inference costs.

```
┌────────────────────────────────────────┬────────────────────────────────────────┐
│  WHAT MODULE 4 OUTPUTS (DIAGNOSTIC)    │  WHAT MODULE 4 NEVER OUTPUTS (DECISION)│
├────────────────────────────────────────┼────────────────────────────────────────┤
│ "text_subject_overlap: true (IoU=0.28)"│ "Move text to top-left"                │
│ "color_temperature: 'cool' (blue dominant)"│ "Make color palette warm golden hour" │
│ "negative_space_ratio: 0.12 (cluttered)"│ "Increase negative space by 40%"      │
│ "subject_candidates: [face(0.08), laptop(0.22)]" │ "Make face the primary focal subject" │
│ "text_readability_score: 0.32"         │ "Enlarge font size and add drop shadow"│
│ "transcript mentions 'crypto ledger'"  │ "Claim crypto ledger is in thumbnail"  │
└────────────────────────────────────────┴────────────────────────────────────────┘
```

---

## 5. Pipeline Position

```
[ Module 1: CSV Reader ]
           │ (Creator leads: email, video_url)
           ▼
[ Module 2: YouTube Metadata Extractor ]
           │ (VideoMetadata: title, description, transcript, categories, thumbnail_url)
           ▼
[ Module 3: Thumbnail Downloader ]
           │ (ThumbnailData: metadata + local thumbnail_path)
           ▼
================================================================================
>>> [ MODULE 4: THUMBNAIL UNDERSTANDING ENGINE ] <<<
    Input:  ThumbnailData (or VideoMetadata + thumbnail_path)
    Output: ThumbnailUnderstanding
================================================================================
           │
           ▼
[ Module 5: Redesign Strategy Engine ]
           │ (RedesignSpecification: strategic goals, safe zones, target treatment)
           ▼
[ Module 6: Gemini Prompt Builder ]
           │ (PromptPackage: generation parameters, structured visual directives)
           ▼
[ Module 7: Gemini App Automation ]
```

---

## 6. Input Contract

### Primary Function Signature

```python
def understand_thumbnail(
    thumbnail_data: ThumbnailData,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
    force_refresh: bool = False,
) -> ThumbnailUnderstanding:
```

### Alternative Overload Signature

```python
def understand_thumbnail_from_parts(
    metadata: VideoMetadata,
    thumbnail_path: Path | str,
    analysis_dir: Path = DEFAULT_ANALYSIS_DIR,
    force_refresh: bool = False,
) -> ThumbnailUnderstanding:
```

### Input Parameters
1. `thumbnail_data: ThumbnailData` (Mandatory): Output of Module 3 containing `metadata` (`VideoMetadata`) and verified `thumbnail_path` (`str`).
2. `analysis_dir: Path` (Default: `DEFAULT_ANALYSIS_DIR` = `data/analysis`): Directory for atomic JSON persistence and cache loading.
3. `force_refresh: bool` (Default: `False`): If `True`, bypasses cached JSON and re-executes the analysis pipeline.

---

## 7. Output Contract

Module 4 returns an immutable, strongly-typed Pydantic v2 `ThumbnailUnderstanding` model. When analysis succeeds, `status == "success"`, `error_message == None`, and all diagnostic sub-models are fully populated. If a non-critical stage encounters an issue, `status == "partial"` with diagnostic notes. If a critical failure occurs (e.g. corrupted image file), `status == "error"` with a descriptive `error_message`.

---

## 8. Data Model Specification

All models are frozen Pydantic v2 schemas.

```python
from __future__ import annotations
from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


# ---------------------------------------------------------------------------
# Enums & Value Objects
# ---------------------------------------------------------------------------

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
# Bounding Box (Normalized [0.0, 1.0])
# ---------------------------------------------------------------------------

class BoundingBox(BaseModel):
    """
    Normalized spatial bounding box [0.0, 1.0].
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
        return max(0.0, min(1.0, float(v)))

    @property
    def width(self) -> float:
        return max(0.0, self.x_max - self.x_min)

    @property
    def height(self) -> float:
        return max(0.0, self.y_max - self.y_min)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center_x(self) -> float:
        return (self.x_min + self.x_max) / 2.0

    @property
    def center_y(self) -> float:
        return (self.y_min + self.y_max) / 2.0


# ---------------------------------------------------------------------------
# Sub-Models: Visual Diagnostics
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
    approximate_pose: Optional[str] = None        # e.g. "frontal", "profile", "three-quarter", None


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

    label: str                                   # e.g. "face", "person", "laptop", "car"
    candidate_type: Literal["face", "person", "object"]
    bbox: BoundingBox
    prominence_area_ratio: float                 # Area / canvas area [0.0, 1.0]
    centrality_score: float                      # Closeness to canvas center [0.0, 1.0]
    contrast_separation: float                   # Luminance delta against background [0.0, 1.0]
    confidence: float                            # Detection confidence [0.0, 1.0]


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
    mean_brightness: float       # [0.0, 1.0]
    contrast_ratio: float        # Standard deviation of luminance [0.0, 1.0]
    mean_saturation: float       # [0.0, 1.0]
    color_temperature: ColorTemperature
    foreground_background_contrast: float  # Luminance delta [0.0, 1.0]


class CompositionAnalysis(BaseModel):
    """Spatial balance, clutter, and safe zone compliance."""
    model_config = ConfigDict(frozen=True)

    primary_focal_point: tuple[float, float]  # (x, y) center of mass [0.0, 1.0]
    primary_grid_zone: GridZone
    rule_of_thirds_aligned: bool
    negative_space_ratio: float               # Fraction of clean/open canvas [0.0, 1.0]
    clutter_index: float                      # Edge density / clutter score [0.0, 1.0]
    edge_density: float                       # Fraction of high-frequency edge pixels [0.0, 1.0]
    text_subject_overlap_detected: bool
    text_subject_overlap_ratio: float         # IoU / overlap area ratio [0.0, 1.0]
    youtube_badge_conflict_detected: bool     # Element in bottom-right safe zone


class MobileReadability(BaseModel):
    """Concrete, measurable small-screen viewport diagnostics."""
    model_config = ConfigDict(frozen=True)

    subject_area_ratio: float        # Canvas area fraction of largest subject candidate [0.0, 1.0]
    foreground_background_contrast: float  # Luminance delta between subject and background [0.0, 1.0]
    text_area_ratio: float           # Canvas area fraction covered by text [0.0, 1.0]
    text_readability_score: float    # Computed from font height fraction & contrast [0.0, 1.0]
    mobile_clarity_score: float      # Composite: 0.35*subject_area + 0.35*contrast + 0.30*(1-clutter) [0.0, 1.0]


# ---------------------------------------------------------------------------
# Sub-Models: Video Context & Evidence Separation
# ---------------------------------------------------------------------------

class VideoContext(BaseModel):
    """Deterministic, rule-based contextual facts from video metadata/transcript."""
    model_config = ConfigDict(frozen=True)

    verified_title: str
    channel_name: str
    categories: list[str] = []
    tags: list[str] = []
    has_transcript: bool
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
        if not v or not v.strip():
            raise ValueError("video_id must not be empty")
        return v.strip()
```

---

## 9. Image Validation Architecture

Every image is validated before pipeline processing:
1. **File Existence & Non-Empty Check**: Verifies that `thumbnail_path` exists on disk and `file_size >= 1024` bytes.
2. **Header & Format Validation**: Uses `Pillow` to verify that image decodes cleanly into `RGB` and matches `THUMBNAIL_ACCEPTED_IMAGE_FORMATS` (`JPEG`, `PNG`, `WEBP`).
3. **Aspect Ratio Verification**: Standard YouTube thumbnails are $1280 \times 720$ ($16:9$, ratio $\approx 1.777$). Ratios within $1.70 - 1.85$ are classified as standard widescreen; others are flagged with `is_standard_16_9=False`.
4. **Sharpness & Blurriness Check**: Computes the Laplacian variance across the grayscale image representation:
   $$\text{Sharpness} = \min\left(1.0, \frac{\text{Var}(\nabla^2 I)}{500.0}\right)$$
   Values $< 0.20$ indicate significant motion blur or compression degradation.

---

## 10. Exact OCR Architecture (EasyOCR Engine)

### Exact Implementation Strategy
- **Engine Library**: `easyocr>=1.7.1` (PyTorch-based CRAFT detector + CRNN recognizer, Apache 2.0 license).
- **Languages**: Default `["en"]` (English text recognition).
- **Model Acquisition & Storage**:
  - Pre-trained CRAFT text detector (`craft_mlt_25k.pth`) and English recognition model (`english_g2.pth`).
  - Model weights stored in local project cache: `data/models/ocr/` (or standard `~/.EasyOCR/model/` directory).
  - Download occurs automatically upon first instantiation if weights are not present locally.
- **Hardware & Device Selection**:
  - Pure CPU execution supported by default (`gpu=False`).
  - Automatic CUDA acceleration enabled when PyTorch detects CUDA support (`gpu=torch.cuda.is_available()`).
- **OCR Sub-Pipeline Execution**:
  1. Image array converted to grayscale / RGB.
  2. Bounding box coordinates normalized to $[0.0, 1.0]$.
  3. Text sanitized (whitespace stripped, Unicode normalized).
  4. Reading order sequenced top-to-bottom, left-to-right based on `(bbox.y_min, bbox.x_min)`.
  5. Confidence thresholding:
     - `confidence >= 0.60` $\rightarrow$ Confident text region.
     - `0.30 <= confidence < 0.60` $\rightarrow$ Low-confidence region.
     - `confidence < 0.30` $\rightarrow$ Filtered out as background noise.
  6. Text coverage computed as $\sum \text{Area}(\text{bbox}_i) / \text{CanvasArea}$.
- **Fail-Soft Degradation**:
  If EasyOCR is not installed or encounters an unhandled runtime error during text extraction, the stage is caught gracefully:
  - Returns `OCRAnalysis(has_text=False, detected_regions=[], full_extracted_text="", average_confidence=0.0, is_high_confidence=False)`.
  - Logs a warning and marks pipeline status as `PARTIAL` without terminating the process.

---

## 11. Face & Person Analysis Architecture

The face analysis sub-pipeline detects human faces and framing:
1. **Detection Engine**: Lightweight, CPU-first face detector (e.g. pre-trained Ultra-Light-Fast-Generic-Face-Detector / OpenCV DNN face model).
2. **Prominence Ranking**: Ranks detected faces by bounding box area $\text{Area} = (x_{\max} - x_{\min}) \times (y_{\max} - y_{\min})$. The largest face is assigned as `primary_face`.
3. **Grid Zone Mapping**: Maps face center coordinates $\left(\frac{x_{\min}+x_{\max}}{2}, \frac{y_{\min}+y_{\max}}{2}\right)$ to one of the 9 rule-of-thirds grid zones.
4. **Expression & Pose Profiling**: Classifies high-level visual cues (e.g. smiling, neutral, surprised, intense, or frontal vs profile) only when confidence $\ge 0.70$.
5. **Subject Candidate Emission**: Every detected face is emitted as a `SubjectCandidate(candidate_type="face", ...)` for downstream consideration.
6. **Privacy & Identity Guardrail**:
   - **NO names** are generated or stored.
   - **NO biometric identity recognition** or facial hashing is performed.
   - **NO ethnicity or demographic inferences** are made.

---

## 12. Exact Object Detection & Subject Candidate Architecture

### Selected Single Implementation: YOLOv8-Nano (COCO-80)

To provide a concrete, reproducible contract for implementation, Module 4 selects **YOLOv8-Nano** as its sole object detector:

- **Exact Model / Checkpoint**: `yolov8n.pt` (6.2 MB pretrained PyTorch checkpoint containing 80 standard COCO classes: person, laptop, cell phone, car, book, etc.).
- **Exact Runtime**: PyTorch runtime (`torch>=2.1.0`, `torchvision>=0.16.0`) invoked via `ultralytics.YOLO`.
- **Exact Python Dependency**: `ultralytics>=8.3.0` (AGPL-3.0 / Enterprise dual license).
- **Model Acquisition Method**: Automatic on-demand download upon first use via `ultralytics.YOLO("yolov8n.pt")` if the checkpoint is not present in local storage.
- **Model Storage Path**: Local project cache: `data/models/detector/yolov8n.pt` (or standard `~/.cache/ultralytics/yolov8n.pt`).
- **Confidence Threshold**: Strict confidence floor:
  $$\text{Confidence Floor} = 0.40$$
  Detections with confidence $< 0.40$ are rejected as low-confidence noise.
- **CPU Behavior**: Executes out-of-the-box on standard CPU (`device="cpu"`) with $\approx 100 - 250\text{ms}$ inference latency per image.
- **NVIDIA CUDA Behavior**: Automatically switches to GPU acceleration (`device=0` or `device="cuda"`) if `torch.cuda.is_available() == True`. Inference latency drops to $\approx 15 - 40\text{ms}$ per image with minimal VRAM allocation ($< 200\text{MB}$).
- **Subject Candidate Generation (M4 Observes, M5 Decides)**:
  Module 4 measures and compiles all candidate focal elements:
  1. For each detected person, face, or prominent prop (`laptop`, `car`, `microphone`, etc.):
     - Computes `prominence_area_ratio` = $\text{Area}(\text{bbox}) / \text{CanvasArea}$.
     - Computes `centrality_score` = $1.0 - 2 \times \sqrt{(\text{center\_x} - 0.5)^2 + (\text{center\_y} - 0.5)^2}$.
     - Computes `contrast_separation` = $|\bar{L}_{\text{candidate}} - \bar{L}_{\text{surrounding\_bg}}|$.
  2. Emits the full candidate list: `subject_candidates: list[SubjectCandidate]`.
  3. **Strict Boundary**: Module 4 does NOT declare an executive "winning" primary subject for redesign. It only supplies the measured candidate list so Module 5 can make strategic redesign determinations.
- **Fallback Behavior When Unavailable**:
  If `ultralytics` is not installed, weights cannot be loaded, or an unhandled detector error occurs:
  - Catches the exception, logs a warning, and sets pipeline status to `PARTIAL`.
  - Gracefully returns `ObjectAnalysis(has_objects=False, detected_objects=[], subject_candidates=[])`.
  - The remaining visual analysis stages (image geometry, color, OCR, composition) continue execution uninterrupted.

---

## 13. Background & Depth Analysis Architecture

1. **Background Complexity & Edge Density**:
   - Computes Canny/Sobel edge density across non-subject background pixels:
     $$\text{edge\_density} = \frac{\sum \text{EdgePixels}_{\text{background}}}{\text{TotalPixels}_{\text{background}}}$$
2. **Foreground-Background Luminance Contrast**:
   $$\Delta L = |\bar{L}_{\text{foreground}} - \bar{L}_{\text{background}}|$$
   $\Delta L < 0.20$ signals poor subject separation (subject blends into background).
3. **Depth Cues**: Evaluates edge sharpness attenuation between foreground subjects and background textures.

---

## 14. Color & Lighting Analysis Architecture

1. **Dominant Palette Extraction**: Uses k-means clustering ($k=5$) on RGB pixel arrays to compute the 5 primary color clusters, their Hex codes, and their pixel coverage percentages.
2. **Brightness & Contrast**:
   - Mean brightness: $\bar{Y} = \frac{1}{N}\sum (0.299R + 0.587G + 0.114B) / 255.0$.
   - Contrast ratio: $\sigma_Y = \text{StdDev}(Y)$ normalized into $[0.0, 1.0]$.
3. **Saturation**: Mean saturation $\bar{S}$ computed in HSV space.
4. **Color Temperature Classification**:
   - Ratio of warm pixels (red/orange/yellow: hue $0^\circ-60^\circ$ and $330^\circ-360^\circ$) to cool pixels (cyan/blue/purple: hue $150^\circ-270^\circ$).
   - Classified as `WARM` (warm $> 60\%$), `COOL` (cool $> 60\%$), `BIMODAL` (both $> 30\%$), or `NEUTRAL`.

---

## 15. Composition & Spatial Layout Analysis Architecture

```
0.0                                0.33                               0.67                               1.0
┌──────────────────────────────────┬──────────────────────────────────┬──────────────────────────────────┐ 0.0
│                                  │                                  │                                  │
│           TOP-LEFT               │           TOP-CENTER             │           TOP-RIGHT              │
│                                  │                                  │                                  │
├──────────────────────────────────┼──────────────────────────────────┼──────────────────────────────────┤ 0.33
│                                  │                                  │                                  │
│          CENTER-LEFT             │             CENTER               │          CENTER-RIGHT            │
│                                  │                                  │                                  │
├──────────────────────────────────┼──────────────────────────────────┼──────────────────────────────────┤ 0.67
│                                  │                                  │     [ YouTube Duration Badge ]   │
│          BOTTOM-LEFT             │          BOTTOM-CENTER           │      x: 0.75-1.00, y: 0.80-1.00  │
│                                  │                                  │         (CRITICAL SAFE ZONE)     │
└──────────────────────────────────┴──────────────────────────────────┴──────────────────────────────────┘ 1.0
```

1. **Rule of Thirds Alignment**: Checks if dominant subject candidates align within $\pm 0.08$ of vertical power grid lines ($x = 0.33$ or $x = 0.67$).
2. **Negative Space Ratio**:
   $$\text{NegativeSpace} = 1.0 - \bigcup_{i} \text{Area}(\text{bbox}_i)$$
   Measures the fraction of canvas free from text, faces, and dominant objects.
3. **Clutter Index**: Defined as:
   $$\text{clutter\_index} = 0.50 \times \text{edge\_density} + 0.50 \times (1.0 - \text{NegativeSpace})$$
4. **Text-Subject Overlap Detection**:
   $$\text{Overlap} = \text{IoU}(\text{bbox}_{\text{text}}, \text{bbox}_{\text{candidate}})$$
   Flagged as `True` if any text box overlaps a subject candidate by $\text{IoU} > 0.05$.
5. **YouTube Duration Badge Safe-Zone Conflict**:
   - Exclusion zone: $[x_{\min}: 0.75, y_{\min}: 0.80, x_{\max}: 1.00, y_{\max}: 1.00]$.
   - If any text region or face overlaps this bottom-right zone, `youtube_badge_conflict_detected = True`.

---

## 16. Concrete Mobile Readability & Visual Metrics

Module 4 eliminates subjective ratings in favor of concrete mathematical metrics:

1. **`subject_area_ratio`** $[0.0, 1.0]$: Canvas area fraction of the largest detected subject candidate.
2. **`foreground_background_contrast`** $[0.0, 1.0]$: Luminance delta $|\bar{L}_{\text{subject}} - \bar{L}_{\text{background}}|$.
3. **`text_area_ratio`** $[0.0, 1.0]$: Total canvas area occupied by OCR bounding boxes.
4. **`text_readability_score`** $[0.0, 1.0]$:
   $$\text{text\_readability\_score} = \min\left(1.0, \frac{\text{font\_scale}}{0.08}\right) \times \text{contrast\_ratio} \times \left(1.0 - \min\left(1.0, \frac{\text{char\_count}}{40}\right)\right)$$
   Penalizes small fonts ($< 6\%$ height), poor contrast, and text exceeding 40 characters.
5. **`mobile_clarity_score`** $[0.0, 1.0]$: Composite small-viewport clarity formula:
   $$\text{mobile\_clarity\_score} = 0.35 \times \text{subject\_area\_ratio} + 0.35 \times \text{foreground\_background\_contrast} + 0.30 \times (1.0 - \text{clutter\_index})$$

---

## 17. Deterministic Video Context & Transcript Extraction

Module 4 extracts verified metadata and transcript signals using **pure standard-library rule-based algorithms** (zero LLM / zero hidden semantic reasoning):

1. **Title & Description Tokenization**:
   - Extracts key phrases, uppercase emphasis tokens, and creator branding.
2. **Deterministic Transcript Processing**:
   - Word count: $\text{len}(\text{transcript.split()})$.
   - Duration & Speech Rate: Computes words per minute ($\text{WPM} = \frac{\text{words}}{\text{duration\_minutes}}$).
   - Frequency Analysis: Removes standard English stopwords, computes term frequencies (TF), and extracts top 10 most frequent thematic keywords as `[(keyword, count), ...]`.
3. **Missing Transcript Handling**:
   If `metadata.transcript is None`, `has_transcript = False`, `transcript_word_count = 0`, and keyword extraction falls back to title and tags.

---

## 18. Strict Evidence & Confidence Model

```python
class EvidenceItem(BaseModel):
    claim: str
    source: EvidenceSource  # VISUAL | OCR | VIDEO_METADATA | TRANSCRIPT
    confidence: float       # [0.0, 1.0]
    reference_id: Optional[str] = None
```

### Separation Rules
- **Rule 1 (Visual Grounding)**: An object or face is ONLY added to `object_analysis` or `face_analysis` if detected in image pixels with $\text{confidence} \ge 0.40$.
- **Rule 2 (OCR Grounding)**: Text is ONLY added to `ocr_analysis` if detected by EasyOCR with $\text{confidence} \ge 0.30$.
- **Rule 3 (Video Context Grounding)**: Transcript topics and metadata entities are ONLY added to `video_context`. They are NEVER merged into `object_analysis`.
- **Rule 4 (No Person Naming)**: A face is tagged as `claim: "Human face detected on right-third"`, NEVER `claim: "Creator name"`.

---

## 19. Failure Handling & Degradation Strategy

| Failure Scenario | Interception Strategy | Resulting Status | Diagnostic Output |
|---|---|---|---|
| **Thumbnail File Missing / Unreadable** | Caught at validation stage. | `status = ERROR` | `error_message = "Thumbnail file missing or corrupted"` |
| **Corrupted Image Bytes** | Pillow `UnidentifiedImageError` caught. | `status = ERROR` | `error_message = "Cannot decode image bytes"` |
| **OCR Stage Fails / Uninstalled** | Exception caught in `_run_ocr()`. | `status = PARTIAL` | `ocr_analysis.has_text = False`, note logged. |
| **Face Detector Fails** | Exception caught in `_run_face_detection()`. | `status = PARTIAL` | `face_analysis.has_face = False`, note logged. |
| **Object Detector Fails** | Exception caught in `_run_object_detection()`. | `status = PARTIAL` | `object_analysis.has_objects = False`. |
| **Transcript Missing (`None`)** | Handled gracefully in `_run_video_context()`. | `status = SUCCESS` | `video_context.has_transcript = False`. |
| **Filesystem Persistence Fails (`OSError`)** | Decoupled write: logs warning, returns object. | `status = SUCCESS` | In-memory `ThumbnailUnderstanding` preserved. |
| **Unhandled Internal Exception** | Top-level outer safety boundary catches exception. | `status = ERROR` | `error_message = "Unhandled internal failure in understand_thumbnail: ..."` |

---

## 20. Persistence & Caching Architecture

1. **Cache Location**: `data/analysis/{video_id}.json` (configurable via `DEFAULT_ANALYSIS_DIR`).
2. **Atomic Write Operation**:
   - Serializes `ThumbnailUnderstanding` to JSON.
   - Writes to temporary file `{video_id}.tmp`.
   - Atomically replaces `{video_id}.json` via `Path.replace()`.
3. **Cache Invalidation & Loading**:
   - `load_cached_understanding(video_id, analysis_dir)` returns cached model if valid.
   - If cached JSON is corrupted or invalid, logs a warning and returns `None` to trigger re-analysis.
   - `force_refresh=True` bypasses disk cache.

---

## 21. Measurable Performance Targets & Practical Throughput

Rather than hard latency guarantees, Module 4 defines measurable per-stage benchmark targets and practical throughput ranges:

### Per-Stage Benchmark Targets
| Analysis Stage | Typical CPU Execution Time | GPU-Accelerated Time (CUDA) |
|---|---|---|
| **Image Loading & Geometry Validation** | $1 - 5\text{ms}$ | $1 - 5\text{ms}$ |
| **Color & Luminance Diagnostics** | $10 - 30\text{ms}$ | $5 - 15\text{ms}$ |
| **OCR Text Extraction (EasyOCR)** | $150 - 600\text{ms}$ | $30 - 80\text{ms}$ |
| **Face & Object Detection (ONNX / Torch)** | $100 - 400\text{ms}$ | $20 - 60\text{ms}$ |
| **Spatial Composition & Metrics** | $5 - 15\text{ms}$ | $5 - 15\text{ms}$ |
| **Video Context & Transcript Parsing** | $2 - 10\text{ms}$ | $2 - 10\text{ms}$ |
| **Atomic JSON Persistence** | $1 - 5\text{ms}$ | $1 - 5\text{ms}$ |

### Expected Practical Throughput
- **CPU-Only Execution**: $\approx 300\text{ms} - 1.2\text{s}$ per thumbnail ($\approx 50 - 200$ thumbnails/minute).
- **CUDA GPU-Accelerated**: $\approx 100\text{ms} - 300\text{ms}$ per thumbnail ($\approx 200 - 600$ thumbnails/minute).
- *Note*: Execution times vary based on host CPU core count, thread allocation, image resolution, and GPU availability.

---

## 22. Dependency Architecture

Module 4 relies on standard, robust open-source libraries:
- **Core Standard Library**: `math`, `time`, `datetime`, `pathlib`, `typing`, `json`, `hashlib`, `re`, `collections`.
- **Data Modeling & Validation**: `pydantic>=2.0.0`.
- **Logging**: `loguru>=0.7.0`.
- **Image Processing & Geometry**: `Pillow>=10.0.0`, `numpy>=1.24.0`.
- **OCR Engine**: `easyocr>=1.7.1` (PyTorch-based CRAFT + CRNN, Apache 2.0).
- **Detector Engine**: `ultralytics>=8.3.0` (YOLOv8-Nano `yolov8n.pt`, 6.2 MB, COCO-80 classes).
- **Zero Cloud AI Dependencies**: 0 Gemini API calls, 0 OpenAI calls, 0 cloud vision API calls.

---

## 23. Privacy, Safety & Security

- **Strict Anonymization**: No real-world identities, biometric hashes, or creator names are stored or inferred.
- **Local Data Confinement**: No thumbnail images, OCR text, or transcript snippets are transmitted over the public internet during Module 4 execution.
- **Resource Limits**: Strict timeouts on image decoding and analysis steps to prevent decompression bomb attacks on malformed image files.

---

## 24. Test Architecture (32 Behavioral Unit Tests)

The test suite in `tests/test_thumbnail_understanding.py` is structured into 10 behavioral test classes:

| Test Group | Test Cases Covered |
|---|---|
| `TestInputValidation` | 1. Valid thumbnail data, 2. Missing image file, 3. Corrupted image bytes, 4. Empty `video_id`, 5. Non-standard aspect ratio. |
| `TestOCRAnalysis` | 6. High-confidence text detection, 7. Low-confidence text filtering, 8. No text thumbnail, 9. Reading order sequence, 10. Coverage calculation. |
| `TestFaceAnalysis` | 11. Single face detected, 12. Multiple faces detected, 13. No face thumbnail, 14. Face prominence and grid zone assignment, 15. Expression/pose capture without names. |
| `TestSubjectCandidates` | 16. Subject candidate list generated, 17. Candidate prominence area ratio calculation, 18. Centrality score calculation, 19. No distinct objects fallback. |
| `TestColorAndLighting` | 20. Warm color temperature classification, 21. Cool color temperature classification, 22. Neutral temperature, 23. Brightness and contrast ratio accuracy. |
| `TestComposition` | 24. Rule-of-thirds power third alignment, 25. Negative space ratio calculation, 26. Text-subject overlap detection, 27. YouTube duration badge conflict detection. |
| `TestMobileReadability` | 28. Concrete readability score on high-contrast text vs low-contrast text, 29. Mobile clarity score calculation from measurable metrics. |
| `TestVideoContext` | 30. Deterministic metadata & transcript keyword frequency extraction, 31. Missing transcript graceful handling. |
| `TestEvidenceSeparation` | 32. Transcript entity NOT claimed as visual object, 33. Evidence sources properly tagged. |
| `TestPersistenceAndSafety` | 34. Atomic write and cache hit/miss, 35. Corrupted cache recovery, 36. Partial stage failure degradation, 37. Top-level never-raise safety boundary. |

---

## 25. Module 5 Integration Contract

Module 5 (**Redesign Strategy Engine**) directly consumes `ThumbnailUnderstanding`:

```python
# Module 4 Output -> Module 5 Input
understanding: ThumbnailUnderstanding = understand_thumbnail(thumbnail_data)
redesign_spec: RedesignSpecification = generate_redesign_specification(understanding)
```

Module 5 interprets Module 4's objective measurements:
- Module 5 inspects `understanding.object_analysis.subject_candidates` and decides which candidate to focus on for redesign.
- If `composition_analysis.text_subject_overlap_detected == True` $\rightarrow$ Module 5 designates an unoccupied safe zone for text overlay.
- If `composition_analysis.youtube_badge_conflict_detected == True` $\rightarrow$ Module 5 shifts elements out of the bottom-right zone.
- If `mobile_readability.subject_area_ratio < 0.15` $\rightarrow$ Module 5 sets `crop_tighter = True`.
- If `color_analysis.contrast_ratio < 0.40` $\rightarrow$ Module 5 sets target contrast to $0.65$.

---

## 26. Future Gemini Compatibility

Module 4 produces **semantic, structured facts** that are completely provider-agnostic. When Module 6 compiles instructions for the Gemini App:
- Visual evidence (`face_analysis`, `object_analysis`, `color_analysis`) translates cleanly into natural language visual descriptions.
- Video context (`video_context.top_thematic_keywords`) provides narrative grounding for Gemini's image editing understanding.
- Zero Gemini-specific syntax or proprietary prompt formats exist in Module 4.

---

## 27. Implementation Checklist (For Future Implementation Phase)

- [ ] Add `ThumbnailUnderstanding` and its associated sub-models to `modules/models.py`.
- [ ] Add Module 4 configuration constants (`DEFAULT_ANALYSIS_DIR`, `ANALYSIS_FILENAME_TEMPLATE`, thresholds) to `modules/config.py`.
- [ ] Create `modules/thumbnail_understanding.py` implementing `understand_thumbnail()`, all analysis stages, evidence tagging, and atomic persistence.
- [ ] Create `tests/test_thumbnail_understanding.py` implementing all 37 behavioral test cases.
- [ ] Run full pytest regression to ensure all 207 foundation tests + new Module 4 tests pass with 100% success.
- [ ] Verify 0 external network requests and 0 cloud API costs.

---

## 28. Acceptance Criteria

- [ ] `understand_thumbnail()` consumes `ThumbnailData` and returns frozen `ThumbnailUnderstanding`.
- [ ] Operates 100% locally with 0 cloud API calls and 0 Gemini calls.
- [ ] Measures image dimensions, format, file size, and sharpness score.
- [ ] Extracts text regions with normalized bounding boxes, confidence, and coverage ratio via EasyOCR.
- [ ] Reports subject candidates (`subject_candidates`) with normalized coordinates $[0.0, 1.0]$, area ratios, and centrality without person naming or demographic inference.
- [ ] Computes dominant color palette, brightness, contrast, saturation, and color temperature.
- [ ] Evaluates rule-of-thirds alignment, negative space, visual clutter index, text-subject overlap, and YouTube duration badge conflict.
- [ ] Evaluates concrete mobile viewport readability diagnostics (`text_readability_score`, `mobile_clarity_score`).
- [ ] Extracts verified video context via deterministic rule-based tokenization while strictly keeping visual evidence segregated from transcript claims.
- [ ] Employs atomic JSON persistence to `data/analysis/{video_id}.json` with graceful cache fallback.
- [ ] Outer safety boundary ensures `understand_thumbnail()` never raises unhandled exceptions.
- [ ] All unit tests pass with 100% success without external network dependencies.
- [ ] All 207 existing tests across Modules 1–3 continue passing.
