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

    print("=" * 80)
    print(f"VIDEO_ID: {vid}")
    print(f"ARCHETYPE(S): {strat.get('visual_archetypes')}")
    sub_strat = strat.get('subject_strategy', {})
    print(f"SUBJECT ROLES: {[a['label'] + ': ' + str(a['role']) for a in sub_strat.get('subject_assignments', [])]}")
    if sub_strat.get('subject_relationships'):
        print(f"SUBJECT RELATIONSHIPS: {[r['description'] for r in sub_strat.get('subject_relationships', [])]}")

    p_changes = strat.get('prioritized_changes', [])
    print("TOP PRIORITIZED CHANGES:")
    for pc in p_changes[:3]:
        print(f"  - [{pc.get('priority').upper()}] {pc.get('recommendation')} (Rationale: {pc.get('rationale')})")

    # Mobile-Clarity Intervention check
    mob_act = [a for a in strat.get('improvement_actions', []) if a.get('category') == 'mobile' or 'mobile clarity' in a.get('recommendation', '').lower()]
    mob_yes_no = "YES" if mob_act else "NO"
    mob_why = mob_act[0]['rationale'] if mob_act else "No unaddressed mobile clarity weakness measured"
    print(f"MOBILE-CLARITY INTERVENTION: {mob_yes_no} | Rationale: {mob_why}")

    # Safe-Zone Intervention check
    sz_act = [a for a in strat.get('reposition_actions', []) if a.get('target_element') == 'safe_zone_exclusion']
    sz_yes_no = "YES" if sz_act else "NO"
    sz_why = sz_act[0]['rationale'] if sz_act else "No text, face, or subject candidate overlaps bottom-right safe zone"
    print(f"SAFE-ZONE INTERVENTION: {sz_yes_no} | Rationale: {sz_why}")

    txt_strat = strat.get('text_strategy', {})
    print(f"TEXT STRATEGY: preserve='{txt_strat.get('text_content_to_preserve')}', conf={txt_strat.get('confidence_level')}, zone={txt_strat.get('target_grid_zone')}")

    # M6 Duplicates check
    compiled_p = pkg.get('compiled_prompt', '')
    lines = [l.strip() for l in compiled_p.splitlines() if l.strip().startswith('- ')]
    seen = set()
    has_dups = False
    for l in lines:
        if l in seen:
            has_dups = True
            break
        seen.add(l)
    print(f"M6 DUPLICATES: {'YES' if has_dups else 'NO'}")
    print("-" * 40)
    print("M6 COMPILED PROMPT:")
    print(compiled_p)
    print()
