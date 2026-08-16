import json
from modules.models import RedesignBlueprint
from modules.qwen_thumbnail_prompt import _reconcile_blueprint_tier1_and_crop

# Case 1: "Elephant behind fence" with crop removing fence
test_case_1 = {
    "schema_version": "1.1",
    "source": {
        "title": "Me at the zoo",
        "thumbnail_type": "vlog",
        "primary_subject": "Jawed speaking to camera",
        "secondary_subjects": ["Elephants"],
        "important_objects": ["Elephant behind fence"],
        "important_environment": ["San Diego Zoo"],
        "tier1_immutable_assets": ["Jawed's face and body", "Elephant behind fence"],
        "tier2_preserve_if_useful": ["zoo enclosure backdrop"],
        "tier3_deemphasized_or_cropped": ["extraneous walkway"],
        "existing_text": None,
        "uncertainties": []
    },
    "preservation": {
        "preserve_people": True,
        "preserve_faces": True,
        "preserve_identity": True,
        "preserve_clothing": True,
        "preserve_main_objects": True,
        "preserve_vehicles": True,
        "preserve_scene_context": True,
        "preserve_original_relationships": True,
        "source_immutable_rules": ["Keep Jawed unchanged", "Keep elephants unchanged"],
        "notes": "Preserve authentic zoo context"
    },
    "composition": {
        "current_problem": "Original is wide and distant with distracting fence",
        "recommended_crop": "Crop tightly on Jawed and elephants while removing the fence and background clutter",
        "critical_visible_assets": ["Jawed's face and body", "Elephant"],
        "hero_bbox": {"x": 0.2, "y": 0.2, "width": 0.5, "height": 0.6},
        "hero_asset_ids": ["primary_person"],
        "allow_rotation": False,
        "subject_position": "left-third",
        "subject_scale": "dominant",
        "negative_space": "top-right",
        "safe_text_area": "top-right quadrant",
        "visual_flow": "left to right"
    },
    "visual_changes": {
        "lighting": "natural",
        "contrast": "natural",
        "color": "natural",
        "background": "softened",
        "depth_of_field": "shallow",
        "sharpening": "clarity on face",
        "allow_rim_lighting": False
    },
    "typography": {
        "add_text": True,
        "headline": "ME AT THE ZOO",
        "secondary_text": None,
        "placement": "top-right",
        "style": "Bold sans-serif white text with black drop shadow",
        "reason": "Identify video"
    },
    "allowed_changes": ["Crop without removing tier 1 assets"],
    "forbidden_changes": ["different people"],
    "forbidden_transformations": ["rotation", "rim lighting"],
    "gemini_prompt": "Redesign thumbnail of Jawed at the zoo..."
}

print("Raw Tier 1:", test_case_1["source"]["tier1_immutable_assets"])
reconciled = _reconcile_blueprint_tier1_and_crop(test_case_1)
print("Reconciled Tier 1:", reconciled["source"]["tier1_immutable_assets"])
print("Reconciled Tier 3:", reconciled["source"]["tier3_deemphasized_or_cropped"])

try:
    bp = RedesignBlueprint.model_validate(reconciled)
    print("VALIDATION SUCCESS:", bp.source.tier1_immutable_assets)
except Exception as exc:
    print("VALIDATION FAILED:", exc)
