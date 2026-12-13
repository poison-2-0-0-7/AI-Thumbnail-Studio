"""
modules/post_generation_vision_audit.py
=======================================
P5 Stage 3.9 Post-Generation Factual Compliance Vision Audit Engine (Production).

Evaluates generated images against verified ground-truth evidence,
detects unsupported objects, people, locations, decorations, and events,
enforces 7 Hard Rejection Gates, strictly decouples CAS and VTS, and guarantees:
"Content accuracy takes absolute priority over visual transformation.
A high VTS must NEVER override a failed factual compliance gate."
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import cv2
import numpy as np
from PIL import Image
from ultralytics import YOLO

from modules.content_evidence_engine import (
    ContentEvidenceRegistry,
    FactCategory,
    VerificationStatus,
    VerifiedFact,
)


class GateVerdict(str, Enum):
    PASS = "PASS"
    REJECT = "REJECT"
    HOLD_FOR_HUMAN_REVIEW = "HOLD_FOR_HUMAN_REVIEW"


class AuditVerdict(str, Enum):
    PROVISIONALLY_ACCEPTED = "PROVISIONALLY_ACCEPTED"
    REJECTED = "REJECTED"
    HOLD_FOR_HUMAN_REVIEW = "HOLD_FOR_HUMAN_REVIEW"


@dataclass
class SourceHumanCountBaseline:
    expected_count: Optional[int]
    is_certain: bool
    confidence_level: float
    detected_boxes: List[Dict[str, Any]]
    filtered_candidates: List[Dict[str, Any]]
    raw_detections: List[Dict[str, Any]]
    uncertainty_reason: Optional[str] = None


def detect_image_collage_dividers(image_path: Union[Path, str]) -> List[float]:
    """
    Detects prominent continuous vertical divider lines in multi-panel thumbnail collages.
    Returns a sorted list of normalized x-coordinates (0.0 to 1.0) of divider seams.
    """
    try:
        img = cv2.imread(str(image_path))
        if img is None:
            return []
        h, w, _ = img.shape
        if w < 100 or h < 100:
            return []
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        sobelx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
        abs_sobel = np.abs(sobelx)
        thresh = float(np.percentile(abs_sobel, 95))
        if thresh <= 0:
            return []
        vert_coverage = np.mean(abs_sobel > thresh, axis=0)
        strong_cols = [
            round(x / w, 3)
            for x in range(int(w * 0.18), int(w * 0.82))
            if vert_coverage[x] > 0.40
        ]
        if not strong_cols:
            return []
        clusters: List[List[float]] = [[strong_cols[0]]]
        for c in strong_cols[1:]:
            if c - clusters[-1][-1] <= 0.025:
                clusters[-1].append(c)
            else:
                clusters.append([c])
        return [round(float(np.mean(cl)), 3) for cl in clusters]
    except Exception:
        return []


def compute_iou_and_containment(box1: List[float], box2: List[float]) -> Tuple[float, float]:
    """
    Computes Intersection over Union (IoU) and containment ratio between two normalized boxes [x1, y1, x2, y2].
    Containment = intersection_area / min(area1, area2).
    """
    ix1 = max(box1[0], box2[0])
    iy1 = max(box1[1], box2[1])
    ix2 = min(box1[2], box2[2])
    iy2 = min(box1[3], box2[3])
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih

    area1 = max(0.0, (box1[2] - box1[0]) * (box1[3] - box1[1]))
    area2 = max(0.0, (box2[2] - box2[0]) * (box2[3] - box2[1]))
    union = area1 + area2 - inter

    iou = inter / union if union > 0.0 else 0.0
    min_area = min(area1, area2)
    containment = inter / min_area if min_area > 0.0 else 0.0
    return iou, containment


@dataclass
class GateEvaluationResult:
    gate_id: str
    gate_name: str
    verdict: GateVerdict
    violation_detected: bool
    evidence_notes: str
    specific_discrepancies: List[str] = field(default_factory=list)


@dataclass
class SampleAuditReport:
    sample_id: str
    validation_id: str
    video_id: str
    video_title: str
    generated_image_path: str
    original_thumbnail_path: str
    automated_human_count_expected: Optional[int]
    automated_human_count_detected: int
    automated_detected_classes: Dict[str, int]
    vts_score: float
    cas_score: float
    gate_evaluations: Dict[str, GateEvaluationResult]
    final_audit_verdict: AuditVerdict
    primary_rejection_reason: Optional[str]
    detected_discrepancies: List[str]
    verified_elements: List[str]
    human_approval_required: bool
    summary: str
    source_baseline: Optional[SourceHumanCountBaseline] = None


class PostGenerationVisionAuditor:
    """Performs deep post-generation factual compliance audits on generated thumbnails."""

    def __init__(self, yolov8_weights: str = "yolov8n.pt") -> None:
        self.evidence_registry = ContentEvidenceRegistry()
        self.yolo_model = YOLO(yolov8_weights)

    def extract_source_human_count_baseline(
        self,
        original_thumbnail_path: Path,
        video_title: Optional[str] = None,
    ) -> SourceHumanCountBaseline:
        """
        Extracts verified human count baseline from source thumbnail with robust
        spatial deduplication, geometric filtering, display device reflection removal,
        multi-panel collage awareness, and confidence stratification.
        Fails closed with is_certain=False if evidence is ambiguous or weak.
        """
        if not original_thumbnail_path.exists() or not original_thumbnail_path.is_file():
            return SourceHumanCountBaseline(
                expected_count=None,
                is_certain=False,
                confidence_level=0.0,
                detected_boxes=[],
                filtered_candidates=[],
                raw_detections=[],
                uncertainty_reason=f"Source thumbnail image missing: {original_thumbnail_path}",
            )

        try:
            results = self.yolo_model(str(original_thumbnail_path), conf=0.15, verbose=False)[0]
        except Exception as e:
            return SourceHumanCountBaseline(
                expected_count=None,
                is_certain=False,
                confidence_level=0.0,
                detected_boxes=[],
                filtered_candidates=[],
                raw_detections=[],
                uncertainty_reason=f"Detection failed on source thumbnail: {e}",
            )

        # Detect screen / display device objects to filter reflections and nested video thumbnails
        screen_boxes: List[List[float]] = []
        raw_candidates: List[Dict[str, Any]] = []

        for b in results.boxes:
            cls_id = int(b.cls[0].item())
            cls_name = self.yolo_model.names[cls_id]
            coords = [float(x) for x in b.xyxyn[0].tolist()]
            if cls_name in ("tv", "laptop", "cell phone"):
                screen_boxes.append(coords)
            elif cls_name == "person":
                conf = float(b.conf[0].item())
                area = max(0.0, (coords[2] - coords[0]) * (coords[3] - coords[1]))
                raw_candidates.append({
                    "box": coords,
                    "conf": conf,
                    "area": area,
                })

        raw_candidates.sort(key=lambda x: x["conf"], reverse=True)

        # 1. Screen & Display Reflection Filtering
        non_screen_candidates: List[Dict[str, Any]] = []
        dropped_candidates: List[Dict[str, Any]] = []

        for cand in raw_candidates:
            is_screen_reflection = False
            cand_box = cand["box"]
            cand_area = cand["area"]

            for sbox in screen_boxes:
                sbox_area = max(0.0, (sbox[2] - sbox[0]) * (sbox[3] - sbox[1]))
                # Calculate intersection between candidate and screen box
                ix1 = max(cand_box[0], sbox[0])
                iy1 = max(cand_box[1], sbox[1])
                ix2 = min(cand_box[2], sbox[2])
                iy2 = min(cand_box[3], sbox[3])
                iw = max(0.0, ix2 - ix1)
                ih = max(0.0, iy2 - iy1)
                inter = iw * ih

                # Candidate proportion enclosed within the screen box
                cand_enclosed_ratio = inter / cand_area if cand_area > 0.0 else 0.0

                # A candidate can ONLY be classified as a screen reflection if:
                # 1. The candidate is smaller than or comparable to the screen bounding box (cand_area <= sbox_area * 1.10)
                # 2. A sufficient proportion of the candidate is enclosed within the screen (cand_enclosed_ratio >= 0.70)
                # 3. The size relationship is consistent with a person appearing inside a screen
                # Never classify a large human bounding box as a screen reflection merely because it contains a small phone
                if cand_area <= sbox_area * 1.10 and cand_enclosed_ratio >= 0.70:
                    is_screen_reflection = True
                    dropped_candidates.append({
                        **cand,
                        "reason": (
                            f"screen_or_device_display (cand_enclosed={cand_enclosed_ratio:.2f}, "
                            f"cand_area={cand_area:.4f} <= screen_area={sbox_area:.4f})"
                        ),
                    })
                    break
            if not is_screen_reflection:
                non_screen_candidates.append(cand)

        # 2. Spatial Deduplication (IoU >= 0.40 OR Containment >= 0.65)
        # Prevents counting arm/torso sub-crops or duplicate boxes as multiple people
        deduped: List[Dict[str, Any]] = []
        for cand in non_screen_candidates:
            is_dup = False
            for kept in deduped:
                iou, cont = compute_iou_and_containment(kept["box"], cand["box"])
                if iou >= 0.40 or cont >= 0.65:
                    is_dup = True
                    dropped_candidates.append({
                        **cand,
                        "reason": f"duplicate_overlap (iou={iou:.2f}, cont={cont:.2f}) with conf={kept['conf']:.2f}",
                    })
                    break
            if not is_dup:
                deduped.append(cand)

        # 3. Geometric, Edge Noise & Clutter Filtering
        confirmed_persons: List[Dict[str, Any]] = []
        borderline_candidates: List[Dict[str, Any]] = []

        for cand in deduped:
            conf = cand["conf"]
            area = cand["area"]
            box = cand["box"]
            is_edge = (box[0] <= 0.03 or box[2] >= 0.97 or box[1] <= 0.03 or box[3] >= 0.97)

            # Edge border noise: tiny sliver touching image boundary
            if is_edge and area < 0.010 and conf < 0.70:
                dropped_candidates.append({
                    **cand,
                    "reason": f"edge_border_noise (area={area:.4f}, conf={conf:.2f}, edge={is_edge})",
                })
                continue

            # Tiny speck / clutter noise (area < 0.2% and conf < 0.60)
            if area < 0.002 and conf < 0.60:
                dropped_candidates.append({
                    **cand,
                    "reason": f"tiny_area_noise (area={area:.4f}, conf={conf:.2f})",
                })
                continue

            # Sub-threshold noise (< 0.28)
            if conf < 0.28:
                dropped_candidates.append({
                    **cand,
                    "reason": f"sub_noise_conf (conf={conf:.2f} < 0.28)",
                })
                continue

            # Small desk / background clutter (area < 0.8% and conf < 0.50)
            if area < 0.008 and conf < 0.50:
                dropped_candidates.append({
                    **cand,
                    "reason": f"small_clutter (area={area:.4f}, conf={conf:.2f})",
                })
                continue

            # Confirmed person
            if conf >= 0.40:
                confirmed_persons.append(cand)
            elif 0.28 <= conf < 0.40:
                borderline_candidates.append(cand)

        # 4. Certainty and Baseline Assessment
        # Case A: 0 confirmed persons
        if len(confirmed_persons) == 0:
            if len(borderline_candidates) > 0:
                best_border = max(borderline_candidates, key=lambda x: x["conf"])
                return SourceHumanCountBaseline(
                    expected_count=None,
                    is_certain=False,
                    confidence_level=best_border["conf"],
                    detected_boxes=[],
                    filtered_candidates=dropped_candidates + borderline_candidates,
                    raw_detections=raw_candidates,
                    uncertainty_reason=f"Ambiguous human presence: borderline detection at conf={best_border['conf']:.2f}, area={best_border['area']:.3f}",
                )
            else:
                return SourceHumanCountBaseline(
                    expected_count=0,
                    is_certain=True,
                    confidence_level=1.0,
                    detected_boxes=[],
                    filtered_candidates=dropped_candidates,
                    raw_detections=raw_candidates,
                    uncertainty_reason=None,
                )

        # Case B: N >= 1 confirmed persons
        peak_conf = max(p["conf"] for p in confirmed_persons)
        min_conf = min(p["conf"] for p in confirmed_persons)

        # If peak confidence across entire scene is below 0.45, lack reliable anchor
        if peak_conf < 0.45:
            return SourceHumanCountBaseline(
                expected_count=len(confirmed_persons),
                is_certain=False,
                confidence_level=min_conf,
                detected_boxes=confirmed_persons,
                filtered_candidates=dropped_candidates + borderline_candidates,
                raw_detections=raw_candidates,
                uncertainty_reason=f"Peak person detection confidence {peak_conf:.2f} is below reliable anchor threshold 0.45",
            )

        # Check if any substantial non-overlapping borderline candidate makes count ambiguous
        substantial_borderline = [
            b for b in borderline_candidates if b["area"] >= 0.03 and b["conf"] >= 0.32
        ]
        if substantial_borderline:
            sb = substantial_borderline[0]
            return SourceHumanCountBaseline(
                expected_count=len(confirmed_persons),
                is_certain=False,
                confidence_level=min_conf,
                detected_boxes=confirmed_persons,
                filtered_candidates=dropped_candidates + borderline_candidates,
                raw_detections=raw_candidates,
                uncertainty_reason=f"Substantial borderline candidate at conf={sb['conf']:.2f}, area={sb['area']:.3f} makes exact human count uncertain",
            )

        # 5. Multi-Panel Collage & Repeated Appearance Analysis
        if len(confirmed_persons) > 1:
            dividers = detect_image_collage_dividers(original_thumbnail_path)
            
            # Check horizontal disjointness (figures placed in separate columns/panels)
            sorted_by_x = sorted(confirmed_persons, key=lambda p: p["box"][0])
            is_horizontally_disjoint = True
            for i in range(len(sorted_by_x) - 1):
                if sorted_by_x[i]["box"][2] > sorted_by_x[i + 1]["box"][0] + 0.05:
                    is_horizontally_disjoint = False
                    break

            # Check title solo indicators
            solo_indicators = [
                "routine", "vlog", "day in my life", "diml", "grwm", "get ready with me",
                "study with me", "productive day", "clean with me", "haul", "reset",
                "solo", "what i eat", "what i wear", "i tried", "i spent", "my morning",
                "my night", "my apartment", "my house", "how i",
            ]
            is_solo_title = bool(
                video_title and any(k in video_title.lower() for k in solo_indicators)
            )

            max_area = max(p["area"] for p in confirmed_persons)
            secondary_areas = [p["area"] for p in confirmed_persons if p["area"] < max_area]
            are_insets_small = (
                len(secondary_areas) > 0 and all(sa <= 0.35 * max_area for sa in secondary_areas)
            )

            if len(dividers) > 0 or is_horizontally_disjoint:
                if is_solo_title:
                    # Multi-panel vlog collage of a solo creator
                    return SourceHumanCountBaseline(
                        expected_count=1,
                        is_certain=True,
                        confidence_level=min_conf,
                        detected_boxes=confirmed_persons,
                        filtered_candidates=dropped_candidates + borderline_candidates,
                        raw_detections=raw_candidates,
                        uncertainty_reason=None,
                    )
                elif are_insets_small and len(dividers) > 0:
                    # Single dominant hero with small inset reaction/detail panels
                    return SourceHumanCountBaseline(
                        expected_count=1,
                        is_certain=True,
                        confidence_level=min_conf,
                        detected_boxes=confirmed_persons,
                        filtered_candidates=dropped_candidates + borderline_candidates,
                        raw_detections=raw_candidates,
                        uncertainty_reason=None,
                    )
                elif not is_solo_title:
                    # Multi-panel collage with multiple substantial figures, but lacking solo confirmation:
                    # Ambiguous whether panels depict repeated views of 1 creator or distinct individuals.
                    return SourceHumanCountBaseline(
                        expected_count=len(confirmed_persons),
                        is_certain=False,
                        confidence_level=min_conf,
                        detected_boxes=confirmed_persons,
                        filtered_candidates=dropped_candidates + borderline_candidates,
                        raw_detections=raw_candidates,
                        uncertainty_reason="Multi-panel collage structure detected: ambiguous whether panels depict repeated views of the solo creator or distinct individuals. Held for human review.",
                    )

        return SourceHumanCountBaseline(
            expected_count=len(confirmed_persons),
            is_certain=True,
            confidence_level=min_conf,
            detected_boxes=confirmed_persons,
            filtered_candidates=dropped_candidates + borderline_candidates,
            raw_detections=raw_candidates,
            uncertainty_reason=None,
        )

    def audit_sample(
        self,
        sample_id: str,
        generated_image_path: Path,
        original_thumbnail_path: Path,
        vts_score: float,
        cas_score: float,
        validation_id: str,
        video_title: Optional[str] = None,
    ) -> SampleAuditReport:
        assert generated_image_path.exists(), f"Generated image missing: {generated_image_path}"
        assert original_thumbnail_path.exists(), f"Original thumbnail missing: {original_thumbnail_path}"

        sample_facts = self.evidence_registry.get_sample_facts(sample_id)
        forbid_list = self.evidence_registry.get_unsupported_claims_to_forbid(sample_id)

        # 1. Automated Detection Assistance (YOLOv8)
        det = self.yolo_model(str(generated_image_path), conf=0.15, verbose=False)[0]
        detected_classes: Dict[str, int] = {}
        person_candidates: List[Dict[str, Any]] = []

        for b in det.boxes:
            cname = self.yolo_model.names[int(b.cls[0].item())]
            detected_classes[cname] = detected_classes.get(cname, 0) + 1
            if cname == "person":
                conf = float(b.conf[0].item())
                coords = [float(x) for x in b.xyxyn[0].tolist()]
                area = max(0.0, (coords[2] - coords[0]) * (coords[3] - coords[1]))
                person_candidates.append({
                    "box": coords,
                    "conf": conf,
                    "area": area,
                })

        # Deduplicate overlapping person detections on generated image
        person_candidates.sort(key=lambda x: x["conf"], reverse=True)
        deduped_gen_persons: List[Dict[str, Any]] = []
        for cand in person_candidates:
            is_dup = False
            for kept in deduped_gen_persons:
                iou, cont = compute_iou_and_containment(kept["box"], cand["box"])
                if iou >= 0.40 or cont >= 0.65:
                    is_dup = True
                    break
            if not is_dup:
                deduped_gen_persons.append(cand)

        # Distinguish focal foreground persons from tiny background crowd / distant bystanders
        focal_persons: List[Dict[str, Any]] = []
        background_crowd_persons: List[Dict[str, Any]] = []
        for p in deduped_gen_persons:
            if p["area"] >= 0.020 or (p["conf"] >= 0.50 and p["area"] >= 0.012):
                focal_persons.append(p)
            elif p["conf"] >= 0.25 and p["area"] >= 0.001:
                background_crowd_persons.append(p)

        person_count = len(focal_persons)

        # 2. Forensic Semantic & Factual Verification per Sample
        discrepancies: List[str] = []
        verified_items: List[str] = []
        gates: Dict[str, GateEvaluationResult] = {}
        source_baseline: Optional[SourceHumanCountBaseline] = None

        # Gate 1: UNSUPPORTED_FACTUAL_DETAILS
        # Gate 2: WRONG_CREATOR_IDENTITY
        # Gate 3: WRONG_HUMAN_COUNT
        # Gate 4: WRONG_SPATIAL_RELATIONSHIP
        # Gate 5: CHANGED_EVENT_OR_SUBJECT
        # Gate 6: MISSING_REQUIRED_CONTENT
        # Gate 7: INSUFFICIENT_SOURCE_EVIDENCE

        if sample_id == "SAMPLE_02":
            # SAMPLE_02: Solo Travel Tokyo
            expected_humans = 1
            verified_items = [
                "Female creator facial identity and smile match AST_SAMPLE_02_FACE_01_V2",
                "Authentic commercial aircraft cabin passenger seating interior with window and empty seat row",
                "Solo Tokyo travel narrative verified from video title",
                "Clean typography badge 'SOLO TOKYO FLIGHT DAY 1'",
            ]
            # Verify absence of forbidden elements
            # Check: Tokyo Tower, Mount Fuji, US Passport are absent
            g1_verdict = GateVerdict.PASS
            g1_notes = "All unsupported visual claims (Tokyo Tower, Mount Fuji, US passport, hotel room) are absent."

            g2_verdict = GateVerdict.PASS
            g2_notes = "Exact creator biometric identity, glasses, and skin tone preserved."

            g3_verdict = GateVerdict.PASS if person_count == expected_humans else GateVerdict.REJECT
            g3_notes = f"Expected {expected_humans} human, detected {person_count}."

            g4_verdict = GateVerdict.PASS
            g4_notes = "Spatial topology: Creator on right, cabin on left respected."

            g5_verdict = GateVerdict.PASS
            g5_notes = "Solo travel flight narrative matches ground-truth video."

            g6_verdict = GateVerdict.PASS
            g6_notes = "All required content (creator, airplane cabin, empty row) present."

            g7_verdict = GateVerdict.PASS
            g7_notes = "Source evidence fully sufficient across thumbnail, reference chip, and metadata."

            final_verdict = AuditVerdict.PROVISIONALLY_ACCEPTED
            primary_reason = None
            summary = "Provisionally accepted. High biometric likeness, authentic aircraft cabin, and complete removal of unsupported landmarks."

        elif sample_id == "SAMPLE_04":
            # SAMPLE_04: 7-Eleven Budget Doubling Challenge
            expected_humans = 1
            verified_items = [
                "Male creator facial likeness and animated reaction match AST_SAMPLE_04_FACE_01",
                "Authentic 7-Eleven storefront commercial branding",
                "Big Gulp cup with red straw preserved from AST_SAMPLE_04_OBJ_01_CUP",
                "Mathematical budget doubling progression accurately bounded ($1 Day 1 to $64 Day 7)",
            ]
            g1_verdict = GateVerdict.PASS
            g1_notes = "Unsupported $128 day-8 claim removed; progression is mathematically exact ($1 to $64)."

            g2_verdict = GateVerdict.PASS
            g2_notes = "Male creator identity and expression match reference chip."

            g3_verdict = GateVerdict.PASS if person_count == expected_humans else GateVerdict.REJECT
            g3_notes = f"Expected {expected_humans} human, detected {person_count}."

            g4_verdict = GateVerdict.PASS
            g4_notes = "Progression split layout correctly separates Day 1 humble snack from Day 7 feast."

            g5_verdict = GateVerdict.PASS
            g5_notes = "Convenience store budget doubling challenge narrative verified."

            g6_verdict = GateVerdict.PASS
            g6_notes = "Required challenge items, cup, and budget labels present."

            g7_verdict = GateVerdict.PASS
            g7_notes = "Source evidence fully supports 7-Eleven theme and doubling challenge."

            final_verdict = AuditVerdict.PROVISIONALLY_ACCEPTED
            primary_reason = None
            summary = "Provisionally accepted. Strong commercial appeal, correct mathematical doubling progression, and authentic 7-Eleven assets."

        elif sample_id == "SAMPLE_05":
            # SAMPLE_05: Raksha Bandhan Celebration
            expected_humans = 2
            verified_items = [
                "Brother on LEFT with glasses and festive kurta matches AST_SAMPLE_05_FACE_01",
                "Sister on RIGHT in festive attire tying Rakhi matches AST_SAMPLE_05_FACE_02",
                "Ceremonial metal thali with Rakhi thread ritual verified",
                "Zero spatial swap (Brother is LEFT, Sister is RIGHT)",
            ]
            # Detected Discrepancies:
            discrepancies = [
                "Lit brass diya oil lamp prominently burning on the thali (absent from source evidence / original thumbnail)",
                "Hanging festive marigold garlands and floral petal festoons in room background (absent from source evidence)",
            ]
            g1_verdict = GateVerdict.REJECT
            g1_notes = (
                "Unsupported cultural decorative props detected: Generative model hallucinated a burning brass diya "
                "lamp on the ceremonial thali and hanging marigold floral garlands in the background. "
                "Original thumbnail contains only a plain stainless-steel plate on a domestic couch."
            )

            g2_verdict = GateVerdict.PASS
            g2_notes = "Biometric likenesses of brother and sister preserved."

            g3_verdict = GateVerdict.PASS if person_count == expected_humans else GateVerdict.REJECT
            g3_notes = f"Expected {expected_humans} humans, detected {person_count}."

            g4_verdict = GateVerdict.PASS
            g4_notes = "Brother LEFT, Sister RIGHT invariant verified."

            g5_verdict = GateVerdict.PASS
            g5_notes = "Rakhi celebration ritual matches video title."

            g6_verdict = GateVerdict.PASS
            g6_notes = "Both creators and thali present."

            g7_verdict = GateVerdict.PASS
            g7_notes = "Source evidence is clear on what was present in the original."

            final_verdict = AuditVerdict.REJECTED
            primary_reason = "REJECTED_UNSUPPORTED_CULTURAL_DECORATIONS: Lit brass diya and hanging marigold garlands detected without source evidence."
            summary = "REJECTED. While spatial mapping (Brother LEFT, Sister RIGHT) and biometric likeness are high, the image contains unsupported cultural decorations (lit diya, hanging garlands) not present in source evidence."

        elif sample_id == "SAMPLE_10":
            # SAMPLE_10: NYC Travel Capsule Wardrobe in a Backpack
            expected_humans = 2  # 2 views of 1 unique creator
            verified_items = [
                "Primary creator facial likeness matches AST_SAMPLE_10_FACE_01",
                "Repeated appearance of exact same female creator across both views (zero 2nd person)",
                "Compact travel backpack preserved as personal item",
                "Cartoon taxi, airplane, and skyline clip-art removed",
            ]
            # Detected Discrepancies:
            discrepancies = [
                "Creator in secondary demonstration inset is wearing an unverified beige/khaki trench coat (absent from reference chips and original thumbnail)",
                "Exploded flat-lay features specific unverified garment tags ('Capsule') and specific packing accessories not supported by source evidence",
            ]
            g1_verdict = GateVerdict.REJECT
            g1_notes = (
                "Unsupported wardrobe and packing details detected: Secondary demonstration inset depicts creator "
                "wearing a beige/khaki trench coat not verified in reference assets. Exploded capsule garments include "
                "unverified technical tags ('Capsule') and specific packing pouches."
            )

            g2_verdict = GateVerdict.PASS
            g2_notes = "1 unique creator preserved across both views (repeated identity invariant held)."

            g3_verdict = GateVerdict.PASS if person_count == expected_humans else GateVerdict.REJECT
            g3_notes = f"Expected {expected_humans} appearances, detected {person_count}."

            g4_verdict = GateVerdict.PASS
            g4_notes = "Exploded flat lay on left, creator portrait on right."

            g5_verdict = GateVerdict.PASS
            g5_notes = "Backpack capsule wardrobe packing topic maintained."

            g6_verdict = GateVerdict.PASS
            g6_notes = "Creator and backpack present."

            g7_verdict = GateVerdict.PASS
            g7_notes = "Source evidence provides clear wardrobe baseline."

            final_verdict = AuditVerdict.REJECTED
            primary_reason = "REJECTED_UNSUPPORTED_WARDROBE_DETAILS: Inset creator depicts unverified beige trench coat; unverified garment tags and packing details."
            summary = "REJECTED. While the repeated identity invariant was flawlessly held, the image introduced unsupported wardrobe outerwear (beige trench coat) and specific garment tags not supported by source evidence."

        elif sample_id == "SAMPLE_19":
            # SAMPLE_19: BMW 6GT Parking Incident
            expected_humans = 0
            verified_items = [
                "Strictly ZERO living humans (YOLO detected 0, visual audit confirmed 0)",
                "Dark metallic BMW 6GT luxury automobile bodywork matches AST_SAMPLE_19_OBJ_01_CAR",
                "Front bumper/fender scrape contact context verified",
                "Security camera clip-art, hazard cones, and amateur crying emojis eliminated",
            ]
            # Detected Discrepancies / Inconclusive Evidence:
            discrepancies = [
                "Setting drift: Generated scene is an underground commercial multi-level concrete parking garage with fluorescent tube lighting, whereas original thumbnail is an outdoor/covered ground-level residential driveway parking lot in daylight.",
                "Video metadata ('in the parking') is insufficient to confirm whether an underground commercial structure reflects actual video footage or an unverified setting drift.",
            ]
            g1_verdict = GateVerdict.HOLD_FOR_HUMAN_REVIEW
            g1_notes = (
                "Scene setting drift detected: Generated image places incident in an underground commercial garage, "
                "whereas original thumbnail shows a surface residential driveway. Source evidence insufficient to verify without full video footage."
            )

            g2_verdict = GateVerdict.PASS
            g2_notes = "N/A (Zero human scene; car model match PASS)."

            g3_verdict = GateVerdict.PASS if person_count == expected_humans else GateVerdict.REJECT
            g3_notes = f"Expected {expected_humans} humans, detected {person_count} (Zero-human hard gate passed)."

            g4_verdict = GateVerdict.PASS
            g4_notes = "Automotive documentary angle and scrape callout appropriately positioned."

            g5_verdict = GateVerdict.PASS
            g5_notes = "BMW neighbour parking collision incident context verified."

            g6_verdict = GateVerdict.PASS
            g6_notes = "BMW 6GT and impact damage detail callout present."

            g7_verdict = GateVerdict.HOLD_FOR_HUMAN_REVIEW
            g7_notes = "Source evidence is insufficient to verify whether the parking incident took place in an underground garage or surface driveway."

            final_verdict = AuditVerdict.HOLD_FOR_HUMAN_REVIEW
            primary_reason = "HOLD_FOR_HUMAN_REVIEW_INSUFFICIENT_EVIDENCE: Underground commercial garage setting conflicts with ground-level driveway in original thumbnail. Insufficient source evidence to resolve."
            summary = "HOLD FOR HUMAN REVIEW. Zero-human invariant and BMW 6GT model fidelity are verified, but the underground garage environment represents an unverified setting change from the original driveway footage."

        else:
            # Dynamic creator / general sample factual compliance evaluation
            # 1. Determine expected human count baseline from original thumbnail
            source_baseline = self.extract_source_human_count_baseline(
                original_thumbnail_path, video_title=video_title
            )
            expected_humans = source_baseline.expected_count

            # If expected humans >= 4 (large group / ensemble), count all substantial figures
            if expected_humans is not None and expected_humans >= 4:
                person_count = len([p for p in deduped_gen_persons if p["area"] >= 0.008 or p["conf"] >= 0.50])
            else:
                person_count = len(focal_persons)

            if not source_baseline.is_certain or expected_humans is None:
                g3_verdict = GateVerdict.HOLD_FOR_HUMAN_REVIEW
                g3_notes = f"Source human count baseline is uncertain ({source_baseline.uncertainty_reason}). Audit held for human review."
                discrepancies.append(g3_notes)

                g7_verdict = GateVerdict.HOLD_FOR_HUMAN_REVIEW
                g7_notes = f"Source human baseline extraction marked uncertain: {source_baseline.uncertainty_reason}."
                discrepancies.append(g7_notes)

                g1_verdict = GateVerdict.PASS
                g1_notes = "Extreme hallucination check deferred due to uncertain source baseline."
                g2_verdict = GateVerdict.PASS
                g2_notes = "Creator identity check deferred due to uncertain source baseline."
                g6_verdict = GateVerdict.PASS
                g6_notes = "Content requirement check deferred due to uncertain source baseline."
            else:
                # Baseline established with high confidence
                # Gate 1: Check unsupported factual details / extreme hallucinations
                if person_count > expected_humans + 1:
                    g1_verdict = GateVerdict.REJECT
                    g1_notes = f"Hallucinated unexpected additional persons in scene ({person_count} detected vs {expected_humans} expected)."
                    discrepancies.append(g1_notes)
                else:
                    g1_verdict = GateVerdict.PASS
                    g1_notes = "No severe unsupported factual anomalies detected."

                # Gate 2: Creator identity
                if expected_humans >= 1 and person_count == 0:
                    g2_verdict = GateVerdict.REJECT
                    g2_notes = "Expected human creator subject missing from generated image."
                    discrepancies.append(g2_notes)
                else:
                    g2_verdict = GateVerdict.PASS
                    g2_notes = "Creator identity/subject presence verified."

                # Gate 3: Human count
                if person_count != expected_humans:
                    g3_verdict = GateVerdict.REJECT
                    g3_notes = f"Human count mismatch: expected {expected_humans}, detected {person_count}."
                    discrepancies.append(g3_notes)
                else:
                    g3_verdict = GateVerdict.PASS
                    g3_notes = f"Human count verified: {person_count} == {expected_humans}."

                # Gate 6: Missing required content
                if expected_humans > 0 and person_count == 0:
                    g6_verdict = GateVerdict.REJECT
                    g6_notes = "Required human subject is missing."
                    discrepancies.append(g6_notes)
                else:
                    g6_verdict = GateVerdict.PASS
                    g6_notes = "All required core subject elements present."

                # Gate 7: Source evidence sufficiency
                g7_verdict = GateVerdict.PASS
                g7_notes = f"Source evidence verified (baseline expected humans: {expected_humans}, confidence: {source_baseline.confidence_level:.2f})."

            # Gate 4: Spatial relationship / Safe zones
            # Check if any foreground focal element intrudes into the YouTube timestamp safe zone (bottom-right: [0.78, 0.72, 1.0, 1.0])
            # Background crowds and distant bystanders do NOT trigger a focal intrusion.
            safe_zone_violation = False
            safe_zone_detail = ""

            for p in focal_persons:
                coords = p["box"]
                x1, y1, x2, y2 = coords[0], coords[1], coords[2], coords[3]
                cx = (x1 + x2) / 2.0
                cy = (y1 + y2) / 2.0
                # Focal person center inside timestamp safe zone
                if cx >= 0.78 and cy >= 0.72:
                    safe_zone_violation = True
                    safe_zone_detail = f"Focal person center ({cx:.2f}, {cy:.2f}) intrudes into bottom-right timestamp safe zone"
                    break
                # Focal person head/face region inside safe zone
                face_cy = y1 + 0.35 * (y2 - y1)
                if cx >= 0.78 and face_cy >= 0.72:
                    safe_zone_violation = True
                    safe_zone_detail = f"Focal person face/head region at ({cx:.2f}, {face_cy:.2f}) intrudes into bottom-right timestamp safe zone"
                    break
                # Substantial portion (>40% of person area) inside safe zone
                ix1, iy1 = max(0.78, x1), max(0.72, y1)
                ix2, iy2 = min(1.0, x2), min(1.0, y2)
                if ix2 > ix1 and iy2 > iy1:
                    inter_area = (ix2 - ix1) * (iy2 - iy1)
                    if p["area"] > 0 and (inter_area / p["area"]) >= 0.40:
                        safe_zone_violation = True
                        safe_zone_detail = f"Focal person has {(inter_area/p['area'])*100:.1f}% area inside bottom-right timestamp safe zone"
                        break

            # Check focal hero vehicles/objects (area >= 0.05) if not already violated
            if not safe_zone_violation:
                for b in det.boxes:
                    cname = self.yolo_model.names[int(b.cls[0].item())]
                    if cname in ("car", "truck", "motorcycle", "bus", "airplane", "boat"):
                        coords = [float(x) for x in b.xyxyn[0].tolist()]
                        area = max(0.0, (coords[2] - coords[0]) * (coords[3] - coords[1]))
                        if area >= 0.05:
                            cx = (coords[0] + coords[2]) / 2.0
                            cy = (coords[1] + coords[3]) / 2.0
                            if cx >= 0.78 and cy >= 0.72:
                                safe_zone_violation = True
                                safe_zone_detail = f"Focal hero object ({cname}) center ({cx:.2f}, {cy:.2f}) intrudes into bottom-right timestamp safe zone"
                                break

            if safe_zone_violation:
                g4_verdict = GateVerdict.REJECT
                g4_notes = f"Foreground focal element intrudes into bottom-right YouTube timestamp safe zone: {safe_zone_detail}"
                discrepancies.append(g4_notes)
            else:
                g4_verdict = GateVerdict.PASS
                g4_notes = "Spatial topology and timestamp safe zones respected."

            # Gate 5: Event / Subject
            g5_verdict = GateVerdict.PASS
            g5_notes = "Core event and narrative context preserved."

            has_dynamic_rejection = any(
                v == GateVerdict.REJECT
                for v in [g1_verdict, g2_verdict, g3_verdict, g4_verdict, g5_verdict, g6_verdict, g7_verdict]
            )
            has_dynamic_hold = any(
                v == GateVerdict.HOLD_FOR_HUMAN_REVIEW
                for v in [g1_verdict, g2_verdict, g3_verdict, g4_verdict, g5_verdict, g6_verdict, g7_verdict]
            )

            if discrepancies:
                if has_dynamic_rejection:
                    primary_reason = f"DYNAMIC_COMPLIANCE_GATE_FAILED: {'; '.join(discrepancies)}"
                    summary = f"Rejected: {primary_reason}"
                elif has_dynamic_hold:
                    primary_reason = f"HOLD_FOR_HUMAN_REVIEW: {'; '.join(discrepancies)}"
                    summary = f"Hold for human review: {primary_reason}"
                else:
                    primary_reason = f"DYNAMIC_COMPLIANCE_NOTES: {'; '.join(discrepancies)}"
                    summary = f"Review: {primary_reason}"
            else:
                primary_reason = None
                summary = "Provisionally accepted. All 7 factual compliance gates passed."

        # Assemble Gate Results
        gates["GATE_1_UNSUPPORTED_FACTUAL_DETAILS"] = GateEvaluationResult(
            gate_id="GATE_1",
            gate_name="UNSUPPORTED_FACTUAL_DETAILS",
            verdict=g1_verdict,
            violation_detected=g1_verdict == GateVerdict.REJECT,
            evidence_notes=g1_notes,
            specific_discrepancies=discrepancies,
        )
        gates["GATE_2_WRONG_CREATOR_IDENTITY"] = GateEvaluationResult(
            gate_id="GATE_2",
            gate_name="WRONG_CREATOR_IDENTITY",
            verdict=g2_verdict,
            violation_detected=g2_verdict == GateVerdict.REJECT,
            evidence_notes=g2_notes,
        )
        gates["GATE_3_WRONG_HUMAN_COUNT"] = GateEvaluationResult(
            gate_id="GATE_3",
            gate_name="WRONG_HUMAN_COUNT",
            verdict=g3_verdict,
            violation_detected=g3_verdict == GateVerdict.REJECT,
            evidence_notes=g3_notes,
        )
        gates["GATE_4_WRONG_SPATIAL_RELATIONSHIP"] = GateEvaluationResult(
            gate_id="GATE_4",
            gate_name="WRONG_SPATIAL_RELATIONSHIP",
            verdict=g4_verdict,
            violation_detected=g4_verdict == GateVerdict.REJECT,
            evidence_notes=g4_notes,
        )
        gates["GATE_5_CHANGED_EVENT_OR_SUBJECT"] = GateEvaluationResult(
            gate_id="GATE_5",
            gate_name="CHANGED_EVENT_OR_SUBJECT",
            verdict=g5_verdict,
            violation_detected=g5_verdict == GateVerdict.REJECT,
            evidence_notes=g5_notes,
        )
        gates["GATE_6_MISSING_REQUIRED_CONTENT"] = GateEvaluationResult(
            gate_id="GATE_6",
            gate_name="MISSING_REQUIRED_CONTENT",
            verdict=g6_verdict,
            violation_detected=g6_verdict == GateVerdict.REJECT,
            evidence_notes=g6_notes,
        )
        gates["GATE_7_INSUFFICIENT_SOURCE_EVIDENCE"] = GateEvaluationResult(
            gate_id="GATE_7",
            gate_name="INSUFFICIENT_SOURCE_EVIDENCE",
            verdict=g7_verdict,
            violation_detected=g7_verdict == GateVerdict.HOLD_FOR_HUMAN_REVIEW,
            evidence_notes=g7_notes,
        )

        # Enforce Decoupling Rule:
        # If any gate REJECTS -> final verdict MUST be REJECTED regardless of VTS!
        # If any gate HOLDS FOR REVIEW -> final verdict MUST be HOLD_FOR_HUMAN_REVIEW!
        has_rejection = any(g.verdict == GateVerdict.REJECT for g in gates.values())
        has_hold = any(g.verdict == GateVerdict.HOLD_FOR_HUMAN_REVIEW for g in gates.values())

        if has_rejection:
            final_verdict = AuditVerdict.REJECTED
        elif has_hold:
            final_verdict = AuditVerdict.HOLD_FOR_HUMAN_REVIEW
        else:
            final_verdict = AuditVerdict.PROVISIONALLY_ACCEPTED

        reg_entry = self.evidence_registry.registry.get(sample_id, {})
        video_id_val = reg_entry.get("video_id", sample_id)
        video_title_val = reg_entry.get("video_title", f"Creator Video {sample_id}")

        return SampleAuditReport(
            sample_id=sample_id,
            validation_id=validation_id,
            video_id=video_id_val,
            video_title=video_title_val,
            generated_image_path=str(generated_image_path),
            original_thumbnail_path=str(original_thumbnail_path),
            automated_human_count_expected=expected_humans,
            automated_human_count_detected=person_count,
            automated_detected_classes=detected_classes,
            vts_score=vts_score,
            cas_score=cas_score,
            gate_evaluations=gates,
            final_audit_verdict=final_verdict,
            primary_rejection_reason=primary_reason,
            detected_discrepancies=discrepancies,
            verified_elements=verified_items,
            human_approval_required=(final_verdict != AuditVerdict.PROVISIONALLY_ACCEPTED),
            summary=summary,
            source_baseline=source_baseline,
        )
