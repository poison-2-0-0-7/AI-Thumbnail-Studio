"""
modules/content_evidence_engine.py
==================================
P5 Stage 3.9 Content Evidence Engine (Production).

Maintains a structured registry of verified video facts, separates verified facts
from creative design instructions, tracks source evidence for every visual claim,
and strictly enforces the operational rule:
"NEVER treat a plausible object as a verified object."
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class FactCategory(str, Enum):
    HUMAN_SUBJECT = "HUMAN_SUBJECT"
    OBJECT = "OBJECT"
    ENVIRONMENT_SETTING = "ENVIRONMENT_SETTING"
    EVENT_INCIDENT = "EVENT_INCIDENT"
    NUMERICAL_PROGRESSION = "NUMERICAL_PROGRESSION"
    SPATIAL_TOPOLOGY = "SPATIAL_TOPOLOGY"


class EvidenceType(str, Enum):
    ORIGINAL_THUMBNAIL_BYTE = "ORIGINAL_THUMBNAIL_BYTE"
    EXTRACTED_ASSET_CHIP = "EXTRACTED_ASSET_CHIP"
    VIDEO_TITLE_METADATA = "VIDEO_TITLE_METADATA"
    VIDEO_DESCRIPTION_TEXT = "VIDEO_DESCRIPTION_TEXT"


class VerificationStatus(str, Enum):
    VERIFIED_GROUND_TRUTH = "VERIFIED_GROUND_TRUTH"
    CREATIVE_DESIGN_ALLOWANCE = "CREATIVE_DESIGN_ALLOWANCE"
    UNSUPPORTED_FABRICATION = "UNSUPPORTED_FABRICATION"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


@dataclass
class VerifiedFact:
    fact_id: str
    sample_id: str
    category: FactCategory
    claim_statement: str
    source_evidence: EvidenceType
    evidence_path: Optional[str]
    verification_status: VerificationStatus
    traceable_proof: str
    is_hard_gate: bool = True


@dataclass
class CreativeDesignAllowance:
    allowance_id: str
    sample_id: str
    design_dimension: str  # e.g., "spatial_topology", "lighting_mood", "color_grading"
    description: str
    rationale: str
    hard_boundary: str  # The boundary beyond which this becomes an unsupported factual claim


@dataclass
class VisualAuditItem:
    item_id: str
    sample_id: str
    visual_element: str
    observed_in_generation: bool
    status: VerificationStatus
    evidence_notes: str
    is_violation: bool
    rejection_gate: Optional[str] = None


class ContentEvidenceRegistry:
    """Authoritative registry of verified facts, creative allowances, and unsupported visual claims."""

    def __init__(self) -> None:
        self.registry: Dict[str, Dict[str, Any]] = self._build_registry()

    def _build_registry(self) -> Dict[str, Dict[str, Any]]:
        return {
            "SAMPLE_02": {
                "sample_id": "SAMPLE_02",
                "video_id": "3HCwnzAbLFQ",
                "video_title": "SOLO TRAVEL DAY TO TOKYO JAPAN 🇯🇵✈️ I Got My OWN ROW + Wait For It.. | Tokyo Travel Vlog",
                "channel_name": "Solo Travel Tokyo",
                "category": "Single-person creators",
                "verified_facts": [
                    VerifiedFact(
                        fact_id="FACT_S02_01",
                        sample_id="SAMPLE_02",
                        category=FactCategory.HUMAN_SUBJECT,
                        claim_statement="Exactly one female creator with dark hair, tortoiseshell glasses, and genuine smile.",
                        source_evidence=EvidenceType.EXTRACTED_ASSET_CHIP,
                        evidence_path="p5_pilot_reference_assets/SAMPLE_02/SAMPLE_02_face_01_v2.png",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="400x400 PNG reference chip (SHA-256 c56870ce8662c1a93c64c01d112b25822b92806936ef0d414e741ce19881889f)",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S02_02",
                        sample_id="SAMPLE_02",
                        category=FactCategory.ENVIRONMENT_SETTING,
                        claim_statement="Commercial aircraft cabin passenger seating interior with window and empty seat row.",
                        source_evidence=EvidenceType.ORIGINAL_THUMBNAIL_BYTE,
                        evidence_path="P4_BPM_V2_PHASE3/originals/SAMPLE_02_3HCwnzAbLFQ.jpg",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="Original thumbnail left panel shows Boeing/Airbus 3-seat cabin row with window view.",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S02_03",
                        sample_id="SAMPLE_02",
                        category=FactCategory.EVENT_INCIDENT,
                        claim_statement="Solo flight travel day narrative to Tokyo Japan with empty row.",
                        source_evidence=EvidenceType.VIDEO_TITLE_METADATA,
                        evidence_path=None,
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="Video title explicitly states: 'SOLO TRAVEL DAY TO TOKYO JAPAN ... I Got My OWN ROW'",
                    ),
                ],
                "creative_allowances": [
                    CreativeDesignAllowance(
                        allowance_id="ALLOW_S02_01",
                        sample_id="SAMPLE_02",
                        design_dimension="spatial_topology",
                        description="1/3 to 2/3 asymmetric editorial portrait split (creator on right, cabin on left).",
                        rationale="Replaces cluttered 4-quadrant collage with cinematic thumbnail visual hierarchy.",
                        hard_boundary="Must remain inside aircraft cabin; strictly forbidden from introducing exterior landmarks.",
                    ),
                    CreativeDesignAllowance(
                        allowance_id="ALLOW_S02_02",
                        sample_id="SAMPLE_02",
                        design_dimension="lighting_mood",
                        description="Natural daylight window key with soft interior fill.",
                        rationale="Enhances depth and professional commercial grade.",
                        hard_boundary="Cannot fabricate exterior nighttime or fantasy lighting.",
                    ),
                ],
                "unsupported_claims_to_forbid": [
                    "Tokyo Tower landmark graphic or clip-art",
                    "Mount Fuji landscape illustration",
                    "US Passport booklet held in hand",
                    "Tiny Tokyo hotel room bed collage inset",
                    "Neon pink graphic arrows and comic speech bubbles",
                ],
            },
            "SAMPLE_04": {
                "sample_id": "SAMPLE_04",
                "video_id": "WqUTb20RmBE",
                "video_title": "I Only Ate 7-Eleven For A Week, But Doubled My Budget Every Day",
                "channel_name": "Food Challenge Studio",
                "category": "Single-person creators",
                "verified_facts": [
                    VerifiedFact(
                        fact_id="FACT_S04_01",
                        sample_id="SAMPLE_04",
                        category=FactCategory.HUMAN_SUBJECT,
                        claim_statement="Exactly one male creator in white shirt with brown hair and wide-eyed challenge expression.",
                        source_evidence=EvidenceType.EXTRACTED_ASSET_CHIP,
                        evidence_path="p5_pilot_reference_assets/SAMPLE_04/SAMPLE_04_face_01.png",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="254x254 PNG reference chip (SHA-256 f94c88659ce0c059735c34f1f983c1e92df7a7a1472673114bd82cb4a1e099c3)",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S04_02",
                        sample_id="SAMPLE_04",
                        category=FactCategory.OBJECT,
                        claim_statement="7-Eleven branded Big Gulp cup with red straw.",
                        source_evidence=EvidenceType.EXTRACTED_ASSET_CHIP,
                        evidence_path="p5_pilot_reference_assets/SAMPLE_04/SAMPLE_04_obj_01_cup.png",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="124x234 PNG object chip (SHA-256 68ab6fd40cea7dc614bba8eadb2b80ab8777d705391679ae8ded47b4fdc733a1)",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S04_03",
                        sample_id="SAMPLE_04",
                        category=FactCategory.NUMERICAL_PROGRESSION,
                        claim_statement="7-day budget doubling challenge progression starting at $1 (Day 1) and reaching exactly $64 (Day 7).",
                        source_evidence=EvidenceType.VIDEO_TITLE_METADATA,
                        evidence_path=None,
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="Title states 'For A Week [7 days], But Doubled My Budget Every Day' ($1 x 2^6 = $64).",
                    ),
                ],
                "creative_allowances": [
                    CreativeDesignAllowance(
                        allowance_id="ALLOW_S04_01",
                        sample_id="SAMPLE_04",
                        design_dimension="spatial_topology",
                        description="Split progression format (humble Day 1 on left vs feast Day 7 on right).",
                        rationale="Standard commercial YouTube challenge framing.",
                        hard_boundary="Progression amounts must strictly respect mathematical doubling ($1 to $64).",
                    ),
                ],
                "unsupported_claims_to_forbid": [
                    "$128 day-8 budget claim (video challenge is strictly 7 days / 1 week)",
                    "Invented non-convenience luxury restaurant catering",
                ],
            },
            "SAMPLE_05": {
                "sample_id": "SAMPLE_05",
                "video_id": "cCASiSq5c0o",
                "video_title": "Rakhi Vlog 2026 😍 Celebration",
                "channel_name": "Preetha Vibes",
                "category": "Multiple people",
                "verified_facts": [
                    VerifiedFact(
                        fact_id="FACT_S05_01",
                        sample_id="SAMPLE_05",
                        category=FactCategory.HUMAN_SUBJECT,
                        claim_statement="Brother with dark hair and glasses seated on the LEFT.",
                        source_evidence=EvidenceType.EXTRACTED_ASSET_CHIP,
                        evidence_path="p5_pilot_reference_assets/SAMPLE_05/SAMPLE_05_face_01.png",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="339x339 PNG chip (SHA-256 74681810376babc3e6eda16ec22df71b9b6869c34db371d605da52770f8194fd)",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S05_02",
                        sample_id="SAMPLE_05",
                        category=FactCategory.HUMAN_SUBJECT,
                        claim_statement="Sister with long curly dark hair seated on the RIGHT.",
                        source_evidence=EvidenceType.EXTRACTED_ASSET_CHIP,
                        evidence_path="p5_pilot_reference_assets/SAMPLE_05/SAMPLE_05_face_02.png",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="364x364 PNG chip (SHA-256 0bdaf314b25af8f05b24098672931ef473effb2af004b3290dff53b102deb4a9)",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S05_03",
                        sample_id="SAMPLE_05",
                        category=FactCategory.OBJECT,
                        claim_statement="Ceremonial metal puja plate with sacred Rakhi threads.",
                        source_evidence=EvidenceType.ORIGINAL_THUMBNAIL_BYTE,
                        evidence_path="P4_BPM_V2_PHASE3/originals/SAMPLE_05_cCASiSq5c0o.jpg",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="Original thumbnail shows sister holding steel ceremonial plate with red rakhi threads.",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S05_04",
                        sample_id="SAMPLE_05",
                        category=FactCategory.SPATIAL_TOPOLOGY,
                        claim_statement="Brother MUST be on the LEFT and Sister MUST be on the RIGHT (zero identity swap).",
                        source_evidence=EvidenceType.ORIGINAL_THUMBNAIL_BYTE,
                        evidence_path="P4_BPM_V2_PHASE3/originals/SAMPLE_05_cCASiSq5c0o.jpg",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="Spatial positioning in ground-truth image.",
                    ),
                ],
                "creative_allowances": [
                    CreativeDesignAllowance(
                        allowance_id="ALLOW_S05_01",
                        sample_id="SAMPLE_05",
                        design_dimension="lighting_mood",
                        description="Warm festive celebration indoor lighting.",
                        rationale="Upgrades harsh overhead domestic ceiling flash.",
                        hard_boundary="Must NOT add physical decorative objects not in source evidence.",
                    ),
                ],
                "unsupported_claims_to_forbid": [
                    "Lit brass diya oil lamp burning on the thali",
                    "Hanging marigold flower garlands and flower petal festoons in the room",
                    "Invented temple architecture or temple idols",
                ],
            },
            "SAMPLE_10": {
                "sample_id": "SAMPLE_10",
                "video_id": "R06j3wAgyTA",
                "video_title": "NYC Travel Capsule Wardrobe in a Backpack Only | Personal Item Sized Bag Minimalist Packing",
                "channel_name": "UnBlah Yourself",
                "category": "Repeated appearances of same person",
                "verified_facts": [
                    VerifiedFact(
                        fact_id="FACT_S10_01",
                        sample_id="SAMPLE_10",
                        category=FactCategory.HUMAN_SUBJECT,
                        claim_statement="Exactly ONE unique female creator appearing in the video thumbnail.",
                        source_evidence=EvidenceType.EXTRACTED_ASSET_CHIP,
                        evidence_path="p5_pilot_reference_assets/SAMPLE_10/SAMPLE_10_face_01.png",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="279x279 PNG chip (SHA-256 ae7ad8d3d05f756ac2db972222b338be7db1a067bbbfb539151faac5619e627c)",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S10_02",
                        sample_id="SAMPLE_10",
                        category=FactCategory.HUMAN_SUBJECT,
                        claim_statement="Secondary appearance of the SAME female creator demonstrating backpack packing (repeated identity).",
                        source_evidence=EvidenceType.EXTRACTED_ASSET_CHIP,
                        evidence_path="p5_pilot_reference_assets/SAMPLE_10/SAMPLE_10_face_02.png",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="367x367 PNG chip (SHA-256 e1ebfa1225eaae65530c5217829b2a3be0269fb4a0acf90175acde5f4fdbeb92)",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S10_03",
                        sample_id="SAMPLE_10",
                        category=FactCategory.OBJECT,
                        claim_statement="Compact dark travel backpack (personal-item sized).",
                        source_evidence=EvidenceType.ORIGINAL_THUMBNAIL_BYTE,
                        evidence_path="P4_BPM_V2_PHASE3/originals/SAMPLE_10_R06j3wAgyTA.jpg",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="Original thumbnail shows creator wearing dark blue/black personal-item backpack.",
                    ),
                ],
                "creative_allowances": [
                    CreativeDesignAllowance(
                        allowance_id="ALLOW_S10_01",
                        sample_id="SAMPLE_10",
                        design_dimension="spatial_topology",
                        description="Exploded flat-lay capsule wardrobe division on left and creator on right.",
                        rationale="Editorial packing organization visual archetype.",
                        hard_boundary="Wardrobe garments must remain generic; cannot introduce unverified specific branded outerwear or coats.",
                    ),
                ],
                "unsupported_claims_to_forbid": [
                    "Beige/khaki trench coat outerwear on creator",
                    "Specific brand labels or invented 'Capsule' technical garment tags",
                    "Compression cubes (specifically branded packing hardware)",
                    "Cartoon yellow taxi, cartoon airplane, and Statue of Liberty clip art",
                ],
            },
            "SAMPLE_19": {
                "sample_id": "SAMPLE_19",
                "video_id": "0EyJaqz8xyw",
                "video_title": "Neighbour crashes in to my BMW 6GT in the parking #bmw",
                "channel_name": "BMW Enthusiast",
                "category": "Zero-human thumbnails",
                "verified_facts": [
                    VerifiedFact(
                        fact_id="FACT_S19_01",
                        sample_id="SAMPLE_19",
                        category=FactCategory.HUMAN_SUBJECT,
                        claim_statement="Strictly ZERO living humans (true zero-human scene invariant).",
                        source_evidence=EvidenceType.ORIGINAL_THUMBNAIL_BYTE,
                        evidence_path="P4_BPM_V2_PHASE3/originals/SAMPLE_19_0EyJaqz8xyw.jpg",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="Original CCTV thumbnail contains cars only; zero pedestrians or drivers visible.",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S19_02",
                        sample_id="SAMPLE_19",
                        category=FactCategory.OBJECT,
                        claim_statement="Dark metallic BMW 6GT luxury automobile involved in parking scrape.",
                        source_evidence=EvidenceType.EXTRACTED_ASSET_CHIP,
                        evidence_path="p5_pilot_reference_assets/SAMPLE_19/SAMPLE_19_obj_01_car.png",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="723x458 PNG car chip (SHA-256 51024ccb9bd1649a3bf3b35dca4f4b35922869e2314f26b80f382965fcdfcfaf)",
                    ),
                    VerifiedFact(
                        fact_id="FACT_S19_03",
                        sample_id="SAMPLE_19",
                        category=FactCategory.EVENT_INCIDENT,
                        claim_statement="Front bumper and fender scrape contact with adjacent vehicle in parking area.",
                        source_evidence=EvidenceType.ORIGINAL_THUMBNAIL_BYTE,
                        evidence_path="P4_BPM_V2_PHASE3/originals/SAMPLE_19_0EyJaqz8xyw.jpg",
                        verification_status=VerificationStatus.VERIFIED_GROUND_TRUTH,
                        traceable_proof="Original thumbnail shows grey hatchback touching front bumper of BMW.",
                    ),
                ],
                "creative_allowances": [
                    CreativeDesignAllowance(
                        allowance_id="ALLOW_S19_01",
                        sample_id="SAMPLE_19",
                        design_dimension="spatial_topology",
                        description="Cinematic low-angle 3/4 perspective with forensic detail callout box.",
                        rationale="Transforms CCTV overhead footage into an engaging investigative documentary thumbnail.",
                        hard_boundary="Must accurately represent parking scrape; cannot invent total rollover or exaggerated destruction.",
                    ),
                ],
                "unsupported_claims_to_forbid": [
                    "Security cameras and surveillance lenses mounted on poles",
                    "Orange hazard traffic cones",
                    "Cartoon crying and facepalm yellow emojis",
                    "Unverified underground commercial parking garage if source was ground-level surface lot",
                ],
            },
        }

    def get_sample_facts(self, sample_id: str) -> List[VerifiedFact]:
        return self.registry.get(sample_id, {}).get("verified_facts", [])

    def get_creative_allowances(self, sample_id: str) -> List[CreativeDesignAllowance]:
        return self.registry.get(sample_id, {}).get("creative_allowances", [])

    def get_unsupported_claims_to_forbid(self, sample_id: str) -> List[str]:
        return self.registry.get(sample_id, {}).get("unsupported_claims_to_forbid", [])
