import json
from pathlib import Path

for v in ['video_1', 'video_2']:
    print(f'=== {v.upper()} OCR & VISUAL DETAILS ===')
    vdir = Path('output/phase8_validation') / v
    for qaf in sorted(vdir.glob('qa/**/qa_report.json')):
        data = json.loads(qaf.read_text(encoding='utf-8'))
        chk = data.get("checks", {})
        txt_chk = chk.get("text_layer", {})
        t1_chk = chk.get("tier1_assets", {})
        id_chk = chk.get("identity_preservation", {})
        print(f'{qaf.relative_to(vdir)}:')
        print(f'  Extracted Text: {txt_chk.get("extracted_texts")}')
        print(f'  OCR Conf: {txt_chk.get("ocr_confidence")}')
        print(f'  Tier1 Detected: {t1_chk.get("detected_classes")}')
        print(f'  Face Similarity: {id_chk.get("similarity")}')
