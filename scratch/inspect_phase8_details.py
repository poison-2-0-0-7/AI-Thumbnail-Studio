import json
from pathlib import Path

for vname in ['video_1', 'video_2']:
    print('========================================================================')
    print('                             ' + vname.upper())
    print('========================================================================')
    vdir = Path('output/phase8_validation') / vname
    sum_data = json.loads((vdir / 'validation_summary.json').read_text(encoding='utf-8'))
    
    for att in sum_data.get('attempts', []):
        att_num = att['attempt_number']
        print(f'\n--- ATTEMPT {att_num} ---')
        print(f'Tech QA Status: {att.get("qa_status")}, Tech Score: {att.get("qa_score")}')
        print(f'Creative Decision: {att.get("creative_decision")}, Creative Score: {att.get("creative_score")}')
        print(f'Action: {att.get("action_taken")}')
        print(f'Reason: {att.get("decision_reason")}')
        print(f'Failures: {att.get("failure_categories")}')
        
        # Read creative report if exists
        cr_path = att.get('creative_qa_report_path')
        if cr_path and Path(cr_path).exists():
            cr = json.loads(Path(cr_path).read_text(encoding='utf-8'))
            print(f'Design Type: {cr.get("thumbnail_design_type")}')
            print('Rubric Scores:')
            for k, val in cr.get('scores', {}).items():
                if isinstance(val, dict):
                    print(f'  - {k}: {val.get("score")} (fix: {val.get("actionable_fix")})')
                else:
                    print(f'  - {k}: {val}')
            print('Acceptance Blockers:', cr.get('acceptance_blockers'))
            print('Issues:')
            for iss in cr.get('issues', []):
                print(f'  [{iss.get("severity").upper()}] {iss.get("category")}: {iss.get("description")}')
        
        # Read prompt correction if exists
        if att.get('prompt_correction'):
            print('Regeneration Correction Applied:')
            print(att.get('prompt_correction'))
