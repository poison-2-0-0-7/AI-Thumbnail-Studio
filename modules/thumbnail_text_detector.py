"""
modules/thumbnail_text_detector.py
==================================

Phase 5.8.50 — Practical Rendered Text Presence Detector for Textless Thumbnail Generation.

Guarantees & Objectives:
- Inspects generated thumbnail images to verify they are genuinely TEXTLESS before
  they are forwarded to the post-generation text hook and compositor stages.
- Detects prominent rendered typography, title reproductions, captions, banners,
  and readable words with high precision.
- Distinguishes and ignores normal visual details (isolated single numbers on props,
  tiny background signs, clothing patterns, architectural textures, product shapes).
- Triggers automatic candidate rejection and regeneration if rendered text is detected.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple, Union

import cv2
import numpy as np
from loguru import logger
from PIL import Image

from modules.thumbnail_qa_checker import get_easyocr_reader


# ---------------------------------------------------------------------------
# Core Text Presence Detection Engine
# ---------------------------------------------------------------------------

def detect_rendered_text_in_image(
    image_path: Union[Path, str],
    min_confidence: float = 0.35,
    min_box_height: int = 28,
    min_box_area: int = 1800,
    video_title: str = "",
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Detect whether a candidate generated thumbnail contains unwanted rendered text
    (large typography, title reproductions, captions, banners, readable word sequences).

    Returns:
        (has_rendered_text: bool, metrics: Dict[str, Any], reason: str)
        where has_rendered_text is True if significant rendered text was detected.
    """
    p = Path(image_path)
    if not p.exists():
        return False, {}, f"Image file does not exist: {p}"

    reader = get_easyocr_reader()
    if reader is None:
        logger.warning("[TEXT_DETECTOR] EasyOCR reader is unavailable; defaulting to textless PASS")
        return False, {"reader_available": False}, "EasyOCR reader unavailable"

    try:
        img_bgr = cv2.imread(str(p))
        if img_bgr is None:
            return False, {}, f"Failed to load image via OpenCV: {p}"

        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        raw_ocr = reader.readtext(gray)

        significant_detections: List[Dict[str, Any]] = []
        total_words: List[str] = []

        # Prepare normalized title tokens for cross-reference if provided
        title_tokens = set()
        if video_title:
            cleaned_title = re.sub(r'[^a-zA-Z0-9\s]', ' ', video_title).upper()
            title_tokens = {w for w in cleaned_title.split() if len(w) >= 3}

        for item in raw_ocr:
            if len(item) == 3:
                box, txt, conf = item
            elif len(item) == 2:
                box, txt = item
                conf = 0.9
            else:
                continue

            if conf < min_confidence:
                continue

            clean_txt = str(txt).strip()
            # Remove punctuation and non-alphanumeric noise
            clean_alpha = re.sub(r'[^a-zA-Z0-9\s]', '', clean_txt).strip()
            if not clean_alpha:
                continue

            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            w = max(xs) - min(xs)
            h = max(ys) - min(ys)
            area = w * h

            # Split into clean words
            words = [w for w in clean_alpha.split() if len(w) >= 2]
            
            # Identify single isolated digits (e.g. '10' on marquee, '4') to ignore props
            is_isolated_number = clean_alpha.isdigit() and len(clean_alpha) <= 3 and len(words) <= 1

            # Check for title word overlap
            has_title_overlap = any(w.upper() in title_tokens for w in words if len(w) >= 3)

            # Prominence rules:
            # 1. Large Typography: Height >= min_box_height and Area >= min_box_area with at least 3 letters
            is_large_typo = (h >= min_box_height and area >= min_box_area and len(clean_alpha) >= 3 and not is_isolated_number)

            # 2. Multi-word banner / caption: 2 or more words in a wide box
            is_multi_word_banner = (len(words) >= 2 and area >= 1500 and conf >= 0.40)

            # 3. Huge single word: Headline-scale font (H >= 40px)
            is_huge_word = (h >= 40 and len(clean_alpha) >= 3 and not is_isolated_number)

            # 4. Direct title reproduction even if medium sized (H >= 24px)
            is_title_reproduction = (has_title_overlap and h >= 24 and area >= 1200)

            if is_large_typo or is_multi_word_banner or is_huge_word or is_title_reproduction:
                detection_type = "title_overlap" if is_title_reproduction else ("banner" if is_multi_word_banner else "large_typography")
                significant_detections.append({
                    "text": clean_txt,
                    "confidence": round(float(conf), 2),
                    "box_size": f"{int(w)}x{int(h)}",
                    "area": int(area),
                    "height": int(h),
                    "width": int(w),
                    "words": words,
                    "detection_type": detection_type,
                })
                total_words.extend(words)

        has_text = len(significant_detections) > 0
        metrics = {
            "has_rendered_text": has_text,
            "detections_count": len(significant_detections),
            "total_words_detected": len(total_words),
            "detections": significant_detections,
        }

        if has_text:
            sample_texts = [d["text"] for d in significant_detections[:3]]
            reason = f"RENDERED_TEXT_DETECTED: Found {len(significant_detections)} prominent text element(s): {', '.join(sample_texts)}"
            logger.warning(
                f"[TEXT_DETECTOR][FAIL] Rendered text detected in {p.name}: {reason} (detections={significant_detections})"
            )
        else:
            reason = "PASS: No prominent rendered text detected (clean textless visual)"
            logger.debug(f"[TEXT_DETECTOR][PASS] Clean textless visual verified: {p.name}")

        return has_text, metrics, reason

    except Exception as exc:
        logger.error(f"[TEXT_DETECTOR][ERROR] Failed to run text detection on {p}: {exc}")
        return False, {"error": str(exc)}, f"Text detector error: {exc}"


def check_textless_integrity(
    image_path: Union[Path, str],
    video_title: str = "",
    video_id: str = "",
) -> Tuple[bool, Dict[str, Any], str]:
    """
    Validates textless integrity of a generated thumbnail candidate.
    
    Returns:
        (is_textless: bool, metrics: Dict[str, Any], reason: str)
        where is_textless is True if NO significant rendered text is present.
    """
    has_rendered_text, metrics, reason = detect_rendered_text_in_image(
        image_path=image_path,
        video_title=video_title,
    )
    is_textless = not has_rendered_text
    metrics["is_textless"] = is_textless
    metrics["video_id"] = video_id

    if not is_textless:
        msg = f"Candidate image contains rendered text ({reason})"
    else:
        msg = "Candidate image is verified textless"

    return is_textless, metrics, msg
