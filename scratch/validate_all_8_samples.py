import json
import sys
from pathlib import Path

analysis_files = sorted(Path("data/analysis").glob("*.json"))

report_lines = []
report_lines.append("=" * 80)
report_lines.append("AI THUMBNAIL STUDIO — M5 vs M6 COMPILER BOUNDARY AUDIT")
report_lines.append("=" * 80)

all_clean = True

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
    m5_action_recs = [a.get("recommendation", "") for a in all_m5_actions]

    compiled_p = pkg.get("compiled_prompt", "")
    lines = [l.strip().lstrip("- ").strip() for l in compiled_p.splitlines() if l.strip().startswith("- ")]

    # Collect non-universal M6 actions and verify they map to M5 decisions
    m6_only_actions = []
    for l in lines:
        # Universal preservation & constraints & provider framing
        if l.startswith("Preserve creator facial") or l.startswith("Preserve exact detected") or l.startswith("Preserve key prop"):
            continue
        if l.startswith("Do NOT") or l.startswith("Avoid") or l.startswith("Output") or l.startswith("High resolution") or l.startswith("Mobile-optimized"):
            continue
        if l.startswith("Verified Video Title Data") or l.startswith("Note: Use verified video"):
            continue
        if l.startswith("Text content in source image is uncertain") or l.startswith("No high-confidence text detected"):
            continue
        if l.startswith("Design Intent: If adding a headline overlay"):
            continue
        if l.startswith("Preserve detected OCR text overlay") and strat.get("text_strategy", {}).get("has_text_to_preserve"):
            continue
        if l.startswith("Increase font scale and outline drop-shadow contrast") and strat.get("text_strategy", {}).get("contrast_enhancement_needed"):
            continue

        # Check if line corresponds to M5 goal, action, or explicit strategy field
        sub_strat = strat.get("subject_strategy", {})
        txt_strat = strat.get("text_strategy", {})
        col_strat = strat.get("color_strategy", {})
        light_strat = strat.get("lighting_strategy", {})
        bg_strat = strat.get("background_strategy", {})

        is_in_m5 = (
            any(l.lower() in rec.lower() or rec.lower() in l.lower() for rec in m5_action_recs) or
            any(l.lower() in g.lower() or g.lower() in l.lower() for g in strat.get("primary_redesign_goals", [])) or
            any(rel.get("description") == l for rel in sub_strat.get("subject_relationships", [])) or
            (sub_strat.get("framing_recommendation") == l) or
            ("Align overall color harmony" in l and col_strat.get("target_dominant_palette") and any(a.get("category") == "color" for a in all_m5_actions)) or
            ("Preserve the established overall color palette" in l and col_strat.get("preserve_color_character")) or
            ("Position text overlay" in l and txt_strat.get("has_text_to_preserve") and txt_strat.get("reposition_needed")) or
            ("Keep all text and face elements out of the bottom-right" in l and any(a.get("target_element") == "safe_zone_exclusion" or "bottom-right" in a.get("recommendation", "").lower() for a in strat.get("reposition_actions", []))) or
            ("Apply subtle directional depth blur" in l and (bg_strat.get("increase_depth_separation") or any(a.get("category") == "background" for a in all_m5_actions))) or
            ("Simplify background texture" in l and (bg_strat.get("simplify_background") or any(a.get("category") in ("background", "composition") for a in strat.get("removal_actions", [])))) or
            ("Ensure clear focal hierarchy" in l and any(a.get("category") == "mobile" or a.get("target_element") in ("mobile_clarity", "subject_prominence") for a in strat.get("improvement_actions", [])))
        )
        if not is_in_m5:
            m6_only_actions.append(l)

    if m6_only_actions:
        all_clean = False

    has_sz = any("bottom-right" in l or "safe zone" in l or "duration badge" in l for l in lines)
    has_text_place = any("Position text" in l or "Resolve text placement" in l for l in lines)
    has_lighting = any("rim lighting" in l or "backlight glow" in l for l in lines)
    has_bg = any("depth blur" in l or "background texture" in l or "Simplify" in l for l in lines)

    report_lines.append(f"VIDEO_ID: {vid}")
    report_lines.append(f"ARCHETYPE(S): {strat.get('visual_archetypes')}")
    report_lines.append(f"M5 ACTIONS ({len(all_m5_actions)}): {m5_action_recs}")
    report_lines.append(f"M6 ACTIONS ({len(lines)}): {lines}")
    report_lines.append(f"M6-ONLY ACTIONS: {m6_only_actions}")
    report_lines.append(f"SAFE-ZONE: {'YES' if has_sz else 'NO'}")
    report_lines.append(f"TEXT PLACEMENT: {'YES' if has_text_place else 'NO'}")
    report_lines.append(f"LIGHTING ACTION: {'YES' if has_lighting else 'NO'}")
    report_lines.append(f"BACKGROUND ACTION: {'YES' if has_bg else 'NO'}")
    report_lines.append("-" * 80)

report_lines.append(f"ALL 8 SAMPLES M6-ONLY ACTIONS EMPTY: {all_clean}")
report_lines.append("=" * 80)

out_text = "\n".join(report_lines)
Path("scratch/report_8_samples.txt").write_text(out_text, encoding="utf-8")
print("Report written to scratch/report_8_samples.txt")
print("ALL 8 SAMPLES M6-ONLY ACTIONS EMPTY:", all_clean)
