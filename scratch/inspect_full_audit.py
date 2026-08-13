import json
from pathlib import Path

vids = [
    '0EyJaqz8xyw',
    '2zC2viCb_Ck',
    'eWzsmjA1vOo',
    'Ey_SfwEZPR0',
    'I-bnBd5lCew',
    'k9Tdx6ddOPQ',
    'O0Y-oLarao4',
    'vIWkN-2J0ic',
]

out = []
for vid in vids:
    out.append('='*80)
    out.append(f'SAMPLE: {vid}')
    m4 = json.loads(Path(f'data/analysis/{vid}.json').read_text(encoding='utf-8'))
    m5 = json.loads(Path(f'data/redesign_strategies/{vid}.json').read_text(encoding='utf-8'))
    m6 = json.loads(Path(f'data/prompt_packages/{vid}.json').read_text(encoding='utf-8'))

    out.append('--- M4 DIAGNOSTICS ---')
    out.append(f"Title: {m4.get('video_context', {}).get('verified_title')}")
    out.append(f"OCR has_text: {m4.get('ocr_analysis', {}).get('has_text')}, Text: {m4.get('ocr_analysis', {}).get('full_extracted_text')}")
    out.append(f"Face count: {m4.get('face_analysis', {}).get('face_count')}")
    out.append(f"Objects: {[o.get('label') for o in m4.get('object_analysis', {}).get('detected_objects', [])]}")
    out.append(f"Contrast ratio: {m4.get('color_analysis', {}).get('contrast_ratio')}")
    out.append(f"FG/BG contrast: {m4.get('color_analysis', {}).get('foreground_background_contrast')}")
    out.append(f"Clutter index: {m4.get('composition_analysis', {}).get('clutter_index')}")
    out.append(f"Badge conflict: {m4.get('composition_analysis', {}).get('youtube_badge_conflict_detected')}")
    out.append(f"Text-subject overlap: {m4.get('composition_analysis', {}).get('text_subject_overlap_detected')}")
    out.append(f"Subject area ratio: {m4.get('mobile_readability', {}).get('subject_area_ratio')}")

    out.append('--- M5 STRATEGY ---')
    out.append(f"Archetypes: {m5.get('visual_archetypes')}")
    out.append(f"Primary Goals: {m5.get('primary_redesign_goals')}")

    pres_acts = [a.get('category', '') + '/' + a.get('target_element', '') + ': ' + a.get('recommendation', '') for a in m5.get('preserve_actions', [])]
    out.append(f"Preserve Actions: {pres_acts}")

    imp_acts = [a.get('category', '') + '/' + a.get('target_element', '') + ': ' + a.get('recommendation', '') for a in m5.get('improvement_actions', [])]
    out.append(f"Improvement Actions: {imp_acts}")

    rep_acts = [a.get('category', '') + '/' + a.get('target_element', '') + ': ' + a.get('recommendation', '') for a in m5.get('reposition_actions', [])]
    out.append(f"Reposition Actions: {rep_acts}")

    rem_acts = [a.get('category', '') + '/' + a.get('target_element', '') + ': ' + a.get('recommendation', '') for a in m5.get('removal_actions', [])]
    out.append(f"Removal Actions: {rem_acts}")

    res_acts = [a.get('category', '') + '/' + a.get('target_element', '') + ': ' + a.get('recommendation', '') for a in m5.get('resize_actions', [])]
    out.append(f"Resize Actions: {res_acts}")

    out.append(f"Lighting Strat: {m5.get('lighting_strategy')}")
    out.append(f"Background Strat: {m5.get('background_strategy')}")
    out.append(f"Text Strat: {m5.get('text_strategy')}")
    out.append(f"Comp Strat: {m5.get('composition_strategy')}")
    out.append(f"Color Strat: {m5.get('color_strategy')}")
    out.append(f"Subject Strat Framing: {m5.get('subject_strategy', {}).get('framing_recommendation')}")
    out.append(f"Subject Strat Relationships: {[r.get('description') for r in m5.get('subject_strategy', {}).get('subject_relationships', [])]}")

    out.append('--- M6 COMPILED PROMPT SECTIONS ---')
    out.append(m6.get('compiled_prompt', ''))
    out.append('\n')

Path('scratch/full_audit_output.txt').write_text('\n'.join(out), encoding='utf-8')
print('Audit dump written to scratch/full_audit_output.txt')
