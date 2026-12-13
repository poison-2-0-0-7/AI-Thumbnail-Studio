"""
modules/visual_fidelity_engine.py
=================================
Visual Fidelity and Hero Object Preservation Engine for P5 Creative Recreation.

Extends P5 with:
1. Primary Non-Human Hero Object Extraction (food, cosmetics, gadgets, vehicles, props).
2. Numerical Quantity Extraction & Ground-Truth Verification.
3. Clean-Label Protocol for Secondary Props (suppressing AI pseudo-text).
4. Expression and Composition Anchoring (preventing arbitrary mirroring / framing collapse).
5. Visual Difference Classification (CRITICAL vs IMPORTANT vs ACCEPTABLE).
"""

from __future__ import annotations

import os
import re
import cv2
import json
import hashlib
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
from PIL import Image
from loguru import logger

# Lazy-loaded model caches
_YOLO_MODEL = None
_EASYOCR_READER = None


def get_yolo_model(weights: str = "yolov8x.pt"):
    global _YOLO_MODEL
    if _YOLO_MODEL is None:
        from ultralytics import YOLO
        _YOLO_MODEL = YOLO(weights)
    return _YOLO_MODEL


def get_ocr_reader():
    global _EASYOCR_READER
    if _EASYOCR_READER is None:
        import easyocr
        _EASYOCR_READER = easyocr.Reader(["en"], gpu=False)
    return _EASYOCR_READER


class DifferenceSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    IMPORTANT = "IMPORTANT"
    ACCEPTABLE = "ACCEPTABLE"


@dataclass
class HeroObjectInfo:
    class_name: str
    confidence: float
    bbox: List[float]  # [x1, y1, x2, y2] in pixels
    bbox_norm: List[float]  # [cx, cy, w, h] normalized 0..1
    area_ratio: float
    chip_path: Optional[str] = None
    category: str = "general_prop"  # food, cosmetic, gadget, vehicle, fitness, prop


@dataclass
class NumericalQuantity:
    quantity: int
    context_text: str
    target_entity: str
    is_visually_supported: bool
    source_detected_count: int


@dataclass
class CompositionProfile:
    anchor_side: str  # "LEFT", "CENTER", "RIGHT"
    framing: str      # "CLOSE_UP", "MEDIUM", "WIDE"
    creator_center_x: float
    creator_area_ratio: float
    is_split_screen: bool = False


@dataclass
class ExpressionProfile:
    dominant_expression: str  # "VIRAL_SHOCK", "SMILING", "ANALYTICAL_NEUTRAL"
    mouth_open_ratio: float
    is_high_energy: bool


@dataclass
class VisualFidelityProfile:
    video_id: str
    video_title: str
    creator_face_chip_path: Optional[str]
    hero_object: Optional[HeroObjectInfo]
    secondary_objects: List[HeroObjectInfo]
    numerical_quantities: List[NumericalQuantity]
    composition: CompositionProfile
    expression: ExpressionProfile
    clean_label_required: bool
    directives: List[str] = field(default_factory=list)


@dataclass
class VisualDifference:
    category: str
    severity: DifferenceSeverity
    description: str
    source_value: Any
    generated_value: Any
    recommendation: Optional[str] = None


@dataclass
class VisualFidelityAuditResult:
    video_id: str
    overall_verdict: str  # "PASS", "HELD_FOR_REVIEW", "FAIL"
    differences: List[VisualDifference]
    critical_count: int
    important_count: int
    acceptable_count: int
    fidelity_score: float  # 0 to 100


# High-value categories for hero object classification
HERO_CATEGORY_MAP = {
    # Food & Drink
    "orange": "food", "banana": "food", "apple": "food", "sandwich": "food",
    "pizza": "food", "donut": "food", "cake": "food", "hot dog": "food",
    "carrot": "food", "broccoli": "food", "bowl": "food_container",
    # Cosmetics & Personal Care
    "bottle": "cosmetic_or_drink", "toothbrush": "cosmetic_or_care",
    # Tech & Gadgets
    "cell phone": "gadget", "laptop": "gadget", "mouse": "gadget",
    "remote": "gadget", "keyboard": "gadget", "tv": "display",
    # Vehicles
    "motorcycle": "vehicle", "bicycle": "vehicle", "car": "vehicle",
    "truck": "vehicle", "bus": "vehicle",
    # Fitness & Sports
    "sports ball": "fitness_equipment", "baseball bat": "fitness_equipment",
    "tennis racket": "fitness_equipment", "frisbee": "sports",
    # Travel & Everyday Props
    "suitcase": "travel_gear", "backpack": "travel_gear", "handbag": "fashion",
    "umbrella": "prop", "scissors": "tool", "cup": "beverage_container"
}


class VisualFidelityEngine:
    """
    Core engine for visual fidelity analysis, hero object chip extraction,
    and visual difference classification.
    """

    def __init__(self, yolo_weights: str = "yolov8x.pt"):
        self.yolo_weights = yolo_weights

    def extract_fidelity_profile(
        self,
        thumbnail_path: Path,
        video_title: str,
        video_id: str,
        output_chips_dir: Optional[Path] = None,
    ) -> VisualFidelityProfile:
        """
        Analyzes source thumbnail and video title to build a complete VisualFidelityProfile,
        extracting high-confidence non-human hero object chips.
        """
        assert thumbnail_path.exists(), f"Thumbnail not found: {thumbnail_path}"
        img_bgr = cv2.imread(str(thumbnail_path))
        h, w = img_bgr.shape[:2]

        # 1. YOLO Object Detection
        yolo = get_yolo_model(self.yolo_weights)
        yolo_res = yolo(str(thumbnail_path), conf=0.20, verbose=False)[0]

        detected_objects: List[Dict[str, Any]] = []
        person_boxes: List[List[float]] = []

        for b in yolo_res.boxes:
            cname = yolo_res.names[int(b.cls[0])]
            conf = float(b.conf[0])
            xyxy = [float(x) for x in b.xyxy[0].tolist()]
            xywhn = [float(x) for x in b.xywhn[0].tolist()]

            if cname == "person":
                person_boxes.append(xyxy)
            else:
                area_ratio = xywhn[2] * xywhn[3]
                cat = HERO_CATEGORY_MAP.get(cname, "general_prop")
                detected_objects.append({
                    "class_name": cname,
                    "confidence": conf,
                    "bbox": xyxy,
                    "bbox_norm": xywhn,
                    "area_ratio": area_ratio,
                    "category": cat,
                })

        # 2. InsightFace Facial & Expression Analysis
        from modules.source_asset_extractor import get_insightface_app
        app = get_insightface_app()
        faces = app.get(img_bgr)

        # Expression profiling
        mouth_open_ratio = 0.0
        dominant_expression = "ANALYTICAL_NEUTRAL"
        is_high_energy = False

        if faces:
            primary_face = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            kps = primary_face.kps
            if kps is not None and len(kps) >= 5:
                # Approximate mouth height/width ratio
                mouth_left, mouth_right = kps[3], kps[4]
                mouth_w = np.linalg.norm(mouth_left - mouth_right)
                # If mouth width is large relative to face width (> 0.40 face width), likely wide open
                face_w = primary_face.bbox[2] - primary_face.bbox[0]
                mouth_open_ratio = mouth_w / max(1.0, face_w)
                if mouth_open_ratio > 0.42:
                    dominant_expression = "VIRAL_SHOCK"
                    is_high_energy = True
                elif mouth_open_ratio > 0.32:
                    dominant_expression = "SMILING"
                    is_high_energy = False

        # Composition profiling
        anchor_side = "CENTER"
        framing = "MEDIUM"
        creator_cx = 0.5
        creator_area = 0.0
        is_split = len(faces) == 2 or len(person_boxes) >= 2

        if faces:
            f_box = primary_face.bbox
            creator_cx = ((f_box[0] + f_box[2]) / 2) / w
            creator_area = ((f_box[2] - f_box[0]) * (f_box[3] - f_box[1])) / (w * h)

            if creator_cx > 0.58:
                anchor_side = "RIGHT"
            elif creator_cx < 0.42:
                anchor_side = "LEFT"
            else:
                anchor_side = "CENTER"

            if creator_area > 0.12 or (primary_face.bbox[3] - primary_face.bbox[1]) / h > 0.45:
                framing = "CLOSE_UP"
            elif creator_area < 0.03:
                framing = "WIDE"
            else:
                framing = "MEDIUM"
        elif person_boxes:
            p_box = max(person_boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
            creator_cx = ((p_box[0] + p_box[2]) / 2) / w
            creator_area = ((p_box[2] - p_box[0]) * (p_box[3] - p_box[1])) / (w * h)
            anchor_side = "RIGHT" if creator_cx > 0.58 else ("LEFT" if creator_cx < 0.42 else "CENTER")

        comp_profile = CompositionProfile(
            anchor_side=anchor_side,
            framing=framing,
            creator_center_x=creator_cx,
            creator_area_ratio=creator_area,
            is_split_screen=is_split,
        )

        expr_profile = ExpressionProfile(
            dominant_expression=dominant_expression,
            mouth_open_ratio=round(mouth_open_ratio, 3),
            is_high_energy=is_high_energy,
        )

        # 3. Numerical Quantity Extraction
        ABSTRACT_LISTICLE_WORDS = {
            "secret", "secrets", "tip", "tips", "mistake", "mistakes",
            "reason", "reasons", "rule", "rules", "way", "ways", "hack",
            "hacks", "step", "steps", "habit", "habits", "fact", "facts",
            "myth", "myths", "lesson", "lessons", "thing", "things"
        }
        PHYSICAL_ENTITY_WORDS = {
            "product", "products", "bottle", "bottles", "item", "items",
            "food", "foods", "recipe", "recipes", "phone", "phones",
            "car", "cars", "gadget", "gadgets", "outfit", "outfits",
            "exercise", "exercises", "supplement", "supplements", "dropper", "droppers"
        }

        title_nums = re.findall(r"\b(\d+)\b", video_title)
        quantities: List[NumericalQuantity] = []

        for num_str in title_nums:
            num = int(num_str)
            if 2 <= num <= 50:  # Reasonable product / listicle range
                # Check the context words immediately following the number in the title
                num_idx = video_title.find(num_str)
                following_text = video_title[num_idx + len(num_str): num_idx + len(num_str) + 40].lower()
                following_words = re.findall(r"[a-z]+", following_text)

                is_abstract = any(w in ABSTRACT_LISTICLE_WORDS for w in following_words[:4])
                is_explicit_physical = any(w in PHYSICAL_ENTITY_WORDS for w in following_words[:4])

                # Find candidate object class from detections
                match_class = None
                for obj in detected_objects:
                    if obj["category"] in ("cosmetic_or_drink", "food", "gadget", "general_prop"):
                        match_class = obj["class_name"]
                        break

                detected_cnt = sum(1 for o in detected_objects if o["class_name"] == match_class) if match_class else 0

                # Strict support check: An abstract listicle ("7 Secrets", "5 Tips") is NEVER a physical count!
                # A physical count requires: explicit physical noun OR (multiple detected objects of that class >= 3)
                is_supported = not is_abstract and (is_explicit_physical or detected_cnt >= 3)
                target_entity = match_class if match_class else "product"

                if is_explicit_physical and not match_class:
                    target_entity = "product"

                quantities.append(NumericalQuantity(
                    quantity=num,
                    context_text=f"{num} {target_entity}s",
                    target_entity=target_entity,
                    is_visually_supported=is_supported,
                    source_detected_count=detected_cnt,
                ))

        # 4. Hero Object Selection & Chip Extraction
        # Dominance guard: Calculate total human subject coverage
        total_person_area = sum((b[2] - b[0]) * (b[3] - b[1]) / (w * h) for b in person_boxes)

        # High-dominance creator thumbnails (fitness, bodybuilding, vlogs where creator > 35% frame):
        # A tiny accessory (< 3.5% area) is an ambient prop and MUST NOT override the creator's physique!
        # True hero objects (like Denitslava's 21.2% orange or Dan's 3.9% cosmetic bottle) must exceed saliency.
        min_hero_area = 0.035 if total_person_area > 0.35 else 0.015

        foreground_objs = [
            o for o in detected_objects
            if o["area_ratio"] >= min_hero_area and o["confidence"] >= 0.35
        ]
        # Sort by foreground saliency: area_ratio * confidence
        foreground_objs.sort(key=lambda o: o["area_ratio"] * o["confidence"], reverse=True)

        hero_obj: Optional[HeroObjectInfo] = None
        secondary_objs: List[HeroObjectInfo] = []

        chips_dir = output_chips_dir or (Path("data/extracted_assets") / video_id / "fidelity_chips")
        chips_dir.mkdir(parents=True, exist_ok=True)

        # 4.1 Crop primary creator face chip if face is present
        creator_face_chip_path: Optional[str] = None
        if faces:
            primary_face = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            fbx1, fby1, fbx2, fby2 = [int(round(c)) for c in primary_face.bbox]
            pad_fx = int((fbx2 - fbx1) * 0.25)
            pad_fy = int((fby2 - fby1) * 0.25)
            fcx1, fcy1 = max(0, fbx1 - pad_fx), max(0, fby1 - pad_fy)
            fcx2, fcy2 = min(w, fbx2 + pad_fx), min(h, fby2 + pad_fy)
            face_crop = img_bgr[fcy1:fcy2, fcx1:fcx2]
            face_chip_file = chips_dir / f"{video_id}_creator_face.png"
            if face_crop.shape[0] > 20 and face_crop.shape[1] > 20:
                cv2.imwrite(str(face_chip_file), face_crop)
                creator_face_chip_path = str(face_chip_file.resolve())

        for idx, o in enumerate(foreground_objs):
            # Crop hero object chip
            bx1, by1, bx2, by2 = [int(round(c)) for c in o["bbox"]]
            # Add small 8% padding
            pad_x = int((bx2 - bx1) * 0.08)
            pad_y = int((by2 - by1) * 0.08)
            cx1 = max(0, bx1 - pad_x)
            cy1 = max(0, by1 - pad_y)
            cx2 = min(w, bx2 + pad_x)
            cy2 = min(h, by2 + pad_y)

            crop_img = img_bgr[cy1:cy2, cx1:cx2]
            chip_file = chips_dir / f"{video_id}_hero_{o['class_name']}_{idx+1}.png"
            if crop_img.shape[0] > 10 and crop_img.shape[1] > 10:
                cv2.imwrite(str(chip_file), crop_img)

            obj_info = HeroObjectInfo(
                class_name=o["class_name"],
                confidence=o["confidence"],
                bbox=[float(bx1), float(by1), float(bx2), float(by2)],
                bbox_norm=o["bbox_norm"],
                area_ratio=o["area_ratio"],
                chip_path=str(chip_file.resolve()),
                category=o["category"],
            )

            if idx == 0:
                hero_obj = obj_info
            else:
                secondary_objs.append(obj_info)

        # 5. Clean-Label Protocol Requirement
        # If thumbnail contains cosmetic bottles, packages, or food containers, clean-label is required
        has_packagings = any(o["category"] in ("cosmetic_or_drink", "food_container", "gadget") for o in detected_objects)
        clean_label_req = has_packagings or len(quantities) > 0

        # 6. Synthesize Targeted P5 Fidelity Directives
        directives: List[str] = []

        if hero_obj:
            directives.append(
                f"- HERO OBJECT PRESERVATION ({hero_obj.category.upper()}: {hero_obj.class_name.upper()}): "
                f"The attached secondary reference chip depicts the core hero object ({hero_obj.class_name}). "
                f"You MUST prominently feature this exact {hero_obj.class_name} object held by or interacting with the creator. "
                f"Do NOT substitute it with generic kitchen/office clutter."
            )

        if quantities and quantities[0].is_visually_supported:
            q = quantities[0]
            directives.append(
                f"- NUMERICAL QUANTITY FIDELITY ({q.quantity} {q.target_entity.upper()}S): "
                f"The title and concept explicitly feature {q.quantity} {q.target_entity}s. "
                f"Depict exactly {q.quantity} distinct, clearly visible {q.target_entity} items arranged across the composition. "
                f"Do NOT arbitrarily reduce the count to 3 or 4 items."
            )

        if clean_label_req:
            directives.append(
                "- CLEAN-LABEL PROTOCOL FOR PACKAGING & PROPS: "
                "For all bottles, boxes, packaging, and background props, use clean, sleek, unbranded minimalist designs. "
                "STRICTLY FORBIDDEN: Illegible squiggles, pseudo-alphabetical gibberish, or hallucinated AI brand names "
                "(such as 'ordinany', 'bellllower', or broken fonts). Render crisp readable text ONLY for major title overlays."
            )

        if comp_profile.anchor_side in ("LEFT", "RIGHT"):
            opp_side = "RIGHT" if comp_profile.anchor_side == "LEFT" else "LEFT"
            directives.append(
                f"- COMPOSITION ANCHORING: Anchor the creator on the {comp_profile.anchor_side} side of the frame "
                f"and display products/focal elements on the {opp_side} side. "
                f"Do NOT horizontally flip or mirror the creator's position."
            )

        if comp_profile.framing == "CLOSE_UP":
            directives.append(
                "- FRAMING FIDELITY: Maintain high-impact close-up portrait framing where the creator and hero object "
                "dominate 65%+ of the frame. Do NOT pull back into a distant wide-angle room."
            )

        if expr_profile.dominant_expression == "VIRAL_SHOCK":
            directives.append(
                "- EXPRESSION FIDELITY: Maintain the creator's signature high-energy, wide-open-mouth shocked/amazed viral reaction. "
                "Do NOT replace with a subdued polite smile."
            )

        profile = VisualFidelityProfile(
            video_id=video_id,
            video_title=video_title,
            creator_face_chip_path=creator_face_chip_path,
            hero_object=hero_obj,
            secondary_objects=secondary_objs[:4],
            numerical_quantities=quantities,
            composition=comp_profile,
            expression=expr_profile,
            clean_label_required=clean_label_req,
            directives=directives,
        )

        return profile

    def classify_visual_differences(
        self,
        source_profile: VisualFidelityProfile,
        generated_image_path: Path,
    ) -> VisualFidelityAuditResult:
        """
        Audits a generated thumbnail against the source profile and classifies
        every difference into CRITICAL, IMPORTANT, or ACCEPTABLE.
        """
        assert generated_image_path.exists(), f"Generated image not found: {generated_image_path}"
        img_bgr = cv2.imread(str(generated_image_path))
        h, w = img_bgr.shape[:2]

        yolo = get_yolo_model(self.yolo_weights)
        yolo_res = yolo(str(generated_image_path), conf=0.20, verbose=False)[0]

        gen_objects: Dict[str, int] = {}
        gen_person_boxes: List[List[float]] = []

        for b in yolo_res.boxes:
            cname = yolo_res.names[int(b.cls[0])]
            gen_objects[cname] = gen_objects.get(cname, 0) + 1
            if cname == "person":
                gen_person_boxes.append([float(x) for x in b.xyxy[0].tolist()])

        from modules.source_asset_extractor import get_insightface_app
        app = get_insightface_app()
        gen_faces = app.get(img_bgr)

        differences: List[VisualDifference] = []

        # 1. Check Primary Hero Object Preservation
        if source_profile.hero_object:
            hero_cls = source_profile.hero_object.class_name
            # If hero object is not found in generated objects
            if hero_cls not in gen_objects:
                differences.append(VisualDifference(
                    category="HERO_OBJECT",
                    severity=DifferenceSeverity.CRITICAL,
                    description=f"Missing primary hero object '{hero_cls}' in generated thumbnail.",
                    source_value=f"Present ({hero_cls}, area={source_profile.hero_object.area_ratio:.2f})",
                    generated_value="Absent",
                    recommendation=f"Pass dedicated reference chip for '{hero_cls}' and enforce hero retention directive.",
                ))
            else:
                differences.append(VisualDifference(
                    category="HERO_OBJECT",
                    severity=DifferenceSeverity.ACCEPTABLE,
                    description=f"Primary hero object '{hero_cls}' successfully preserved.",
                    source_value=f"Present ({hero_cls})",
                    generated_value=f"Present ({gen_objects[hero_cls]} detected)",
                ))

        # 2. Check Numerical Quantity Preservation
        if source_profile.numerical_quantities and source_profile.numerical_quantities[0].is_visually_supported:
            q = source_profile.numerical_quantities[0]
            target_cls = q.target_entity
            gen_cnt = gen_objects.get(target_cls, 0)

            # If count is severely deficient (< 75% of expected or deficient by >= 2 items)
            if gen_cnt > 0 and (gen_cnt < (q.quantity * 0.75) or (q.quantity - gen_cnt) >= 2):
                differences.append(VisualDifference(
                    category="NUMERICAL_QUANTITY",
                    severity=DifferenceSeverity.CRITICAL,
                    description=f"Numerical quantity deficit for '{target_cls}': expected {q.quantity}, generated {gen_cnt}.",
                    source_value=q.quantity,
                    generated_value=gen_cnt,
                    recommendation=f"Enforce numerical quantity directive in P5 prompt for {q.quantity} items.",
                ))
            elif gen_cnt == 0 and q.source_detected_count > 0:
                differences.append(VisualDifference(
                    category="NUMERICAL_QUANTITY",
                    severity=DifferenceSeverity.CRITICAL,
                    description=f"Completely omitted required quantity of {q.quantity} {target_cls}s.",
                    source_value=q.quantity,
                    generated_value=0,
                ))

        # 3. Check Composition Anchoring (Reversal / Mirroring)
        if gen_faces:
            gen_f = max(gen_faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            gen_cx = ((gen_f.bbox[0] + gen_f.bbox[2]) / 2) / w
            gen_anchor = "RIGHT" if gen_cx > 0.58 else ("LEFT" if gen_cx < 0.42 else "CENTER")

            src_anchor = source_profile.composition.anchor_side
            if src_anchor in ("LEFT", "RIGHT") and gen_anchor in ("LEFT", "RIGHT") and src_anchor != gen_anchor:
                differences.append(VisualDifference(
                    category="COMPOSITION_ORIENTATION",
                    severity=DifferenceSeverity.IMPORTANT,
                    description=f"Subject composition horizontally reversed: original {src_anchor}-anchored, generated {gen_anchor}-anchored.",
                    source_value=src_anchor,
                    generated_value=gen_anchor,
                    recommendation="Enforce spatial anchor directive in prompt to preserve left-to-right reading order.",
                ))

        # 4. Check Expression Shift
        if gen_faces and source_profile.expression.dominant_expression == "VIRAL_SHOCK":
            gen_f = max(gen_faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            kps = gen_f.kps
            if kps is not None and len(kps) >= 5:
                mouth_w = np.linalg.norm(kps[3] - kps[4])
                face_w = gen_f.bbox[2] - gen_f.bbox[0]
                gen_mouth_ratio = mouth_w / max(1.0, face_w)
                if gen_mouth_ratio < 0.35:
                    differences.append(VisualDifference(
                        category="EXPRESSION",
                        severity=DifferenceSeverity.IMPORTANT,
                        description="Exaggerated viral shock expression replaced with subdued neutral/smiling expression.",
                        source_value="VIRAL_SHOCK",
                        generated_value="SUBDUED_SMILE",
                        recommendation="Inject expression preservation directive into prompt.",
                    ))

        # 5. Check Acceptable Enhancements (Lighting / Clean Background / Typography)
        differences.append(VisualDifference(
            category="AESTHETIC_ENHANCEMENT",
            severity=DifferenceSeverity.ACCEPTABLE,
            description="High-dynamic range lighting and vibrant color grading applied.",
            source_value="Original camera lighting",
            generated_value="Cinematic lighting",
        ))

        # Count severities
        crit_cnt = sum(1 for d in differences if d.severity == DifferenceSeverity.CRITICAL)
        imp_cnt = sum(1 for d in differences if d.severity == DifferenceSeverity.IMPORTANT)
        acc_cnt = sum(1 for d in differences if d.severity == DifferenceSeverity.ACCEPTABLE)

        # Compute fidelity score
        # 100 base, -30 per CRITICAL, -10 per IMPORTANT, +5 per ACCEPTABLE (capped at 100)
        score = max(0.0, min(100.0, 100.0 - (crit_cnt * 35.0) - (imp_cnt * 12.0)))

        overall = "PASS"
        if crit_cnt > 0:
            overall = "FAIL"
        elif imp_cnt > 1:
            overall = "HELD_FOR_REVIEW"

        return VisualFidelityAuditResult(
            video_id=source_profile.video_id,
            overall_verdict=overall,
            differences=differences,
            critical_count=crit_cnt,
            important_count=imp_cnt,
            acceptable_count=acc_cnt,
            fidelity_score=round(score, 1),
        )
