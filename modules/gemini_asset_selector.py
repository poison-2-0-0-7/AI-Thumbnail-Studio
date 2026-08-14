"""
gemini_asset_selector.py
========================

Phase 3 — Asset Selection, Role Labeling & Prompt Compilation for Gemini Web App.

Selects the highest-value, non-redundant set of real extracted source assets from the Phase 2
manifest, establishes semantic role mappings, and compiles an asset-aware Gemini prompt.

Key Principles:
- Original thumbnail is ALWAYS Image 1 (Authoritative Ground-Truth Source).
- Additional attachments (Images 2..N) are REAL source crops extracted from Image 1.
- Avoids redundant duplication (e.g. prefers interaction_001 over separate person+vehicle).
- Explicitly establishes asset roles and strict preservation rules.
- Deterministic, zero-hallucination asset selection.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger

from modules.models import (
    AssetManifest,
    ExtractedAsset,
    RedesignBlueprint,
)


# ---------------------------------------------------------------------------
# Asset Selection Logic
# ---------------------------------------------------------------------------


def select_assets_for_upload(
    blueprint: Optional[RedesignBlueprint],
    manifest: Optional[AssetManifest],
    max_assets: int = 4,
) -> List[ExtractedAsset]:
    """
    Select an ordered, non-redundant subset of extracted source assets for upload to Gemini Web.

    Selection Priority:
    1. Interaction Region (`interaction_001`): Highest value composite reference.
       When selected, avoids separate redundant person and vehicle crops.
    2. Primary Face (`face_001`): High-value facial identity reference.
    3. Primary Person (`person_001`): Selected if no interaction region exists.
    4. Primary Vehicle (`vehicle_001`): Selected if no interaction region exists.
    5. Story-Critical Objects (`object_001` / traffic cones / props): Tier 1.
    6. Story-Critical Environment (`environment_001` / yellow markings): Tier 1.
    7. Contextual Assets (Tier 2): Selected only if slots remain under max_assets.
    8. Tier 3 assets are NEVER selected.

    Parameters:
        blueprint: Structured redesign blueprint from Qwen.
        manifest: Extracted assets manifest from Phase 2 / 2.1.
        max_assets: Maximum number of extra asset attachments (default: 4).

    Returns:
        Ordered list of selected ExtractedAsset instances.
    """
    if manifest is None or not manifest.assets:
        return []

    # Filter to valid extracted assets whose files actually exist on disk
    valid_assets: List[ExtractedAsset] = []
    for asset in manifest.assets:
        if asset.status in ("extracted", "crop_fallback", "partially_extracted") and asset.path:
            p = Path(asset.path)
            if p.exists() and p.is_file() and p.stat().st_size > 50:
                valid_assets.append(asset)

    if not valid_assets:
        return []

    # Map by type and asset_id for easy lookup
    interaction_assets = [a for a in valid_assets if a.type == "interaction"]
    face_assets = [a for a in valid_assets if a.type == "face" and a.tier == 1]
    person_tier1 = [a for a in valid_assets if a.type == "person" and a.tier == 1]
    vehicle_tier1 = [a for a in valid_assets if a.type == "vehicle" and a.tier == 1]
    object_tier1 = [a for a in valid_assets if a.type == "object" and a.tier == 1]
    env_tier1 = [a for a in valid_assets if a.type == "environment" and a.tier == 1]
    tier2_assets = [a for a in valid_assets if a.tier == 2]

    selected: List[ExtractedAsset] = []
    selected_ids = set()

    def _try_add(asset: ExtractedAsset) -> bool:
        if len(selected) >= max_assets:
            return False
        if asset.asset_id not in selected_ids:
            selected.append(asset)
            selected_ids.add(asset.asset_id)
            return True
        return False

    # 1. Check for Composite Interaction Region
    has_interaction = len(interaction_assets) > 0
    if has_interaction:
        _try_add(interaction_assets[0])
        # Include face for high-detail facial expression / identity
        if face_assets:
            _try_add(face_assets[0])
    else:
        # No interaction region: select individual person, face, and vehicle
        if person_tier1:
            _try_add(person_tier1[0])
        if face_assets:
            _try_add(face_assets[0])
        if vehicle_tier1:
            _try_add(vehicle_tier1[0])

    # 2. Critical Objects (e.g. traffic cones)
    for obj in object_tier1:
        _try_add(obj)

    # 3. Critical Environment Markings (e.g. yellow circular line)
    for env in env_tier1:
        _try_add(env)

    # 4. Contextual Tier 2 Assets (if slots remain)
    for t2 in tier2_assets:
        _try_add(t2)

    logger.debug(
        "Selected {count}/{total} extracted assets for Gemini upload: {ids}",
        count=len(selected),
        total=len(valid_assets),
        ids=[a.asset_id for a in selected],
    )
    return selected


# ---------------------------------------------------------------------------
# Asset Role Labeling & Prompt Compilation
# ---------------------------------------------------------------------------


def generate_preservation_instruction(asset: ExtractedAsset) -> str:
    """
    Generate role-specific preservation instructions based on asset type and description.
    """
    t = asset.type.lower()
    desc = asset.description

    if t == "interaction":
        return (
            f"Preserve this exact physical relationship, riding posture, handlebar grip, "
            f"and vehicle interaction without altering the subject's anatomy or the vehicle's controls."
        )
    elif t == "person":
        return (
            f"Preserve this exact person's identity, facial features, hair, clothing, "
            f"body proportions, and skin tones. Do not substitute with an AI-generated person."
        )
    elif t == "face":
        return (
            f"Preserve this exact facial identity, expression, eyes, hair contour, and headgear. "
            f"Maintain full authentic human likeness."
        )
    elif t == "vehicle":
        return (
            f"Preserve this exact vehicle make, model, handlebars, front wheel, frame, "
            f"and mechanical details from the original photograph."
        )
    elif t == "object":
        return (
            f"Preserve the authentic appearance, color saturation, and physical placement of these {desc}."
        )
    elif t == "environment":
        return (
            f"Preserve the authentic real-world road markings, pavement texture, and track context of this {desc}."
        )
    else:
        return f"Preserve the authentic real-world appearance of {desc}."


def compile_asset_aware_gemini_prompt(
    base_gemini_prompt: str,
    blueprint: Optional[RedesignBlueprint],
    selected_assets: List[ExtractedAsset],
) -> str:
    """
    Compile an asset-aware Gemini prompt referencing all uploaded image attachments.

    Parameters:
        base_gemini_prompt: Original authoritative Gemini prompt generated by Qwen.
        blueprint: Redesign blueprint containing preservation directives.
        selected_assets: Ordered list of ExtractedAsset instances being uploaded.

    Returns:
        Structured asset-aware prompt string.
    """
    if not selected_assets:
        return base_gemini_prompt

    sections: List[str] = []

    # 1. Header & Source Image Role Definition
    sections.append("=" * 80)
    sections.append("IMAGE ATTACHMENT MAPPING & ASSET ROLES:")
    sections.append("=" * 80)
    sections.append("IMAGE 1 (PRIMARY SOURCE THUMBNAIL):")
    sections.append(
        "This is the complete original source thumbnail photograph. "
        "It is the authoritative ground-truth reference for the overall scene, subjects, "
        "lighting, environment, and authentic action."
    )
    sections.append("")

    # 2. Additional Reference Assets Mapping
    sections.append("ADDITIONAL SOURCE ASSET REFERENCES (Real Crops Extracted from Image 1):")
    for idx, asset in enumerate(selected_assets, start=2):
        tier_label = "Immutable / Must Preserve" if asset.tier == 1 else "Context / Preserve if Useful"
        instruction = generate_preservation_instruction(asset)

        sections.append(f"IMAGE {idx} — {asset.type.upper()} REFERENCE ({asset.asset_id}):")
        sections.append(f"- Category: {asset.type.capitalize()} (Tier {asset.tier} — {tier_label})")
        sections.append(f"- Description: {asset.description}")
        sections.append(f"- Preservation Rule: {instruction}")
        sections.append("")

    # 3. Core Qwen Redesign Blueprint & Instructions
    sections.append("=" * 80)
    sections.append("REDESIGN OBJECTIVE & COMPOSITION INSTRUCTIONS:")
    sections.append("=" * 80)
    sections.append(base_gemini_prompt.strip())
    sections.append("")

    # 4. Mandatory Preservation Directives
    sections.append("=" * 80)
    sections.append("MANDATORY ASSET-AWARE EDITING RULES:")
    sections.append("=" * 80)
    sections.append("1. EDIT WORKFLOW: Perform a compositional redesign around Image 1 and the reference assets above. Do NOT generate a disconnected fictional scene.")
    sections.append("2. SOURCE FIDELITY: All Tier 1 subjects, faces, vehicles, and objects shown in Images 2+ must visually match the exact real entities from Image 1.")
    sections.append("3. ZERO GENERATIVE REPLACEMENT: Do not invent new faces, replace the rider, or substitute different vehicle models.")
    sections.append("4. PHOTOREALISM: Maintain 100% authentic photorealism, natural lens depth, and authentic textures throughout.")

    return "\n".join(sections)
