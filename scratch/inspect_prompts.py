import json
from pathlib import Path

for v in ['video_1', 'video_2']:
    print(f'############################################################')
    print(f'                  PROMPTS FOR {v.upper()}')
    print(f'############################################################')
    vdir = Path('output/phase8_validation') / v
    base_pkg = json.loads((vdir / 'prompt_package.json').read_text(encoding='utf-8'))
    print('--- BASE GEMINI PROMPT ---')
    print(base_pkg['gemini_prompt'])
    for p in sorted(vdir.glob('qa/**/prompt_package_*.json')):
        print(f'\n--- ADAPTED PROMPT ({p.name}) ---')
        data = json.loads(p.read_text(encoding='utf-8'))
        print(data['gemini_prompt'])
