import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

analysis_files = sorted(Path("data/analysis").glob("*.json"))

for f in analysis_files:
    vid = f.stem
    strat_path = Path(f"data/redesign_strategies/{vid}.json")
    prompt_path = Path(f"data/prompt_packages/{vid}.json")

    d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    strat = json.loads(strat_path.read_text(encoding="utf-8")) if strat_path.exists() else {}
    pkg = json.loads(prompt_path.read_text(encoding="utf-8")) if prompt_path.exists() else {}

    all_m5_actions = (
        strat.get("preserve_actions", []) +
        strat.get("improvement_actions", []) +
        strat.get("reposition_actions", []) +
        strat.get("removal_actions", []) +
        strat.get("resize_actions", [])
    )
    m5_action_recs = set(a.get("recommendation", "") for a in all_m5_actions)

    compiled_p = pkg.get("compiled_prompt", "")
    lines = [l.strip().lstrip("- ").strip() for l in compiled_p.splitlines() if l.strip().startswith("- ")]

    # Identify non-universal M6 lines and check if they map to an M5 action or M5 strategy field
    m6_only_actions = []
    for l in lines:
        if l.startswith("Preserve creator facial") or l.startswith("Preserve exact detected") or l.startswith("Preserve key prop"):
            continue
        if l.startswith("Do NOT") or l.startswith("Avoid") or l.startswith("Output") or l.startswith("High resolution") or l.startswith("Mobile-optimized"):
            continue
        if l.startswith("Verified Video Title Data") or l.startswith("Note: Use verified video"):
            continue
        if l.startswith("Text content in source image is uncertain") or l.startswith("No high-confidence text detected"):
            continue
        
        # Check if line corresponds to M5 goal, action, or explicit strategy field
        sub_strat = strat.get("subject_strategy", {})
        txt_strat = strat.get("text_strategy", {})
        col_strat = strat.get("color_strategy", {})
        light_strat = strat.get("lighting_strategy", {})
        bg_strat = strat.get("background_strategy", {})

        is_in_m5 = (
            any(l in rec or rec in l for rec in m5_action_recs) or
            any(l in g or g in l for g in strat.get("primary_redesign_goals", [])) or
            any(rel.get("description") == l for rel in sub_strat.get("subject_relationships", [])) or
            (sub_strat.get("framing_recommendation") == l) or
            ("Align overall color harmony" in l and col_strat.get("target_dominant_palette") and any(a.get("category") == "color" for a in all_m5_actions)) or
            ("Preserve the established overall color palette" in l and col_strat.get("preserve_color_character")) or
            ("Position text overlay" in l and txt_strat.get("reposition_needed")) or
            ("Keep all text and face elements out of the bottom-right" in l and any(a.get("target_element") == "safe_zone_exclusion" for a in all_m5_actions)) or
            ("Clean contextual background" in l and bg_strat.get("background_treatment") == l and any(a.get("category") == "background" for a in all_m5_actions))
        )
        if not is_in_m5:
            m6_only_actions.append(l)

    has_sz = any("bottom-right" in l or "safe zone" in l for l in lines)
    has_text_place = any("Position text" in l or "Resolve text placement" in l for l in lines)
    has_lighting = any("rim lighting" in l or "backlight glow" in l for l in lines)
    has_bg = any("depth blur" in l or "Simplify cluttered background" in l for l in lines)

    print("=" * 80)
    print(f"VIDEO_ID: {vid}")
    print(f"ARCHETYPE(S): {strat.get('visual_archetypes')}")
    print(f"M5 ACTIONS ({len(all_m5_actions)}): {[a.get('recommendation') for a in all_m5_actions]}")
    print(f"M6 ACTIONS ({len(lines)}): {lines}")
    print(f"M6-ONLY ACTIONS: {m6_only_actions}")
    print(f"SAFE-ZONE: {'YES' if has_sz else 'NO'}")
    print(f"TEXT PLACEMENT: {'YES' if has_text_place else 'NO'}")
    print(f"LIGHTING ACTION: {'YES' if has_lighting else 'NO'}")
    print(f"BACKGROUND ACTION: {'YES' if has_bg else 'NO'}")
    print()

