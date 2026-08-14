import traceback
import easyocr

try:
    reader = easyocr.Reader(['en'], gpu=False)
    raw_ocr = reader.readtext("data/generated_thumbnails/Ey_SfwEZPR0.png")
    print(f"raw_ocr count: {len(raw_ocr)}")
    for item in raw_ocr:
        print("item type:", type(item), "len:", len(item))
        box_points, text, prob = item
        print("box_points:", box_points)
        print("text:", text)
        print("prob:", prob)
except Exception as e:
    traceback.print_exc()
