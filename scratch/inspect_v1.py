import json
from pathlib import Path

vdir = Path('output/phase8_validation/video_1')
sum_data = json.loads((vdir / 'validation_summary.json').read_text(encoding='utf-8'))
for att in sum_data.get('attempts', []):
    print(f'=== V1 ATTEMPT {att["attempt_number"]} ===')
    cr_path = att.get('creative_qa_report_path')
    if cr_path and Path(cr_path).exists():
        cr = json.loads(Path(cr_path).read_text(encoding='utf-8'))
        print(f'Creative Score: {cr.get("scores", {}).get("overall_creative_score")}')
        print(f'Decision: {cr.get("decision")}')
        print(f'Design Type: {cr.get("thumbnail_design_type")}')
        print('Rubric scores:')
        for k, v in cr.get("scores", {}).items():
            if isinstance(v, dict):
                print(f'  {k}: {v.get("score")}')
        print('Issues:')
        for iss in cr.get("issues", []):
            print(f'  [{iss.get("severity")}] {iss.get("category")}: {iss.get("description")}')
    if att.get('prompt_correction'):
        print('Prompt Correction:\n', att.get('prompt_correction'))
