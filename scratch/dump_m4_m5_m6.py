import json
import glob
import sys
import io
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

analysis_files = sorted(glob.glob('data/analysis/*.json'))

print(f"FOUND ANALYSES: {len(analysis_files)}")

for f in analysis_files:
    path = Path(f)
    vid = path.stem
    d = json.loads(path.read_text(encoding='utf-8'))
    strat_path = Path(f'data/redesign_strategies/{vid}.json')
    prompt_path = Path(f'data/prompt_packages/{vid}.json')

    strat = json.loads(strat_path.read_text(encoding='utf-8')) if strat_path.exists() else {}
    pkg = json.loads(prompt_path.read_text(encoding='utf-8')) if prompt_path.exists() else {}

    print("=" * 80)
    print(f"VIDEO_ID: {vid}")
    print(f"ARCHETYPE(S): {strat.get('visual_archetypes')}")
    sub_strat = strat.get('subject_strategy', {})
    print(f"SUBJECT ROLES: {[a['label'] + ': ' + str(a['role']) for a in sub_strat.get('subject_assignments', [])]}")

    if sub_strat.get('subject_relationships'):
        print(f"SUBJECT RELATIONSHIPS: {[r['description'] for r in sub_strat.get('subject_relationships', [])]}")
    txt_strat = strat.get('text_strategy', {})
    print(f"TEXT STRATEGY: preserve='{txt_strat.get('text_content_to_preserve')}', conf={txt_strat.get('confidence_level')}, zone={txt_strat.get('target_grid_zone')}")
    comp_strat = strat.get('composition_strategy', {})
    print(f"COMPOSITION STRATEGY: clutter_reduction={comp_strat.get('clutter_reduction_needed')}, badge_enforced={comp_strat.get('badge_safe_zone_enforced')}")
    print(f"LIGHTING STRATEGY: rim_lighting={strat.get('lighting_strategy', {}).get('apply_rim_lighting')}")
    p_changes = strat.get('prioritized_changes', [])
    print(f"TOP 3 PRIORITIZED CHANGES:")
    for pc in p_changes[:3]:
        print(f"  - [{pc.get('priority').upper()}] {pc.get('recommendation')} (Rationale: {pc.get('rationale')})")
    preserves = strat.get('preserve_actions', [])
    print(f"PRESERVATION REQUIREMENTS:")
    for pa in preserves:
        print(f"  - {pa.get('recommendation')}")
    print("-" * 40)
    print("M6 GENERATED PROMPT:")
    print(pkg.get('compiled_prompt'))
    print()


