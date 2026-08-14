import easyocr

reader = easyocr.Reader(['en'], gpu=False)
results = reader.readtext('data/generated_thumbnails/Ey_SfwEZPR0.png')
print(f'Found {len(results)} text regions:')
for bbox, text, prob in results:
    print(f'  Text: "{text}", Prob: {prob:.4f}, BBox: {bbox}')
