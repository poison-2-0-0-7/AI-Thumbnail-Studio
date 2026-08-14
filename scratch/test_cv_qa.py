import cv2
import numpy as np
import insightface
from ultralytics import YOLO

# 1. Test YOLO on generated image
yolo = YOLO("yolov8n.pt")
results = yolo("data/generated_thumbnails/Ey_SfwEZPR0.png", verbose=False)
print("YOLO Detections on Generated Image:")
for r in results:
    for box in r.boxes:
        cls_id = int(box.cls[0])
        name = yolo.names[cls_id]
        conf = float(box.conf[0])
        xyxy = box.xyxy[0].tolist()
        print(f"  {name}: conf={conf:.4f}, bbox={[round(c, 1) for c in xyxy]}")

# 2. Test InsightFace face similarity
app = insightface.app.FaceAnalysis(name="buffalo_sc", providers=["CPUExecutionProvider"])
app.prepare(ctx_id=0, det_size=(640, 640))

src_img = cv2.imread("data/thumbnails/Ey_SfwEZPR0.jpg")
gen_img = cv2.imread("data/generated_thumbnails/Ey_SfwEZPR0.png")

src_faces = app.get(src_img)
gen_faces = app.get(gen_img)

print(f"Found {len(src_faces)} face(s) in source, {len(gen_faces)} face(s) in generated.")
if src_faces and gen_faces:
    src_emb = src_faces[0].normed_embedding
    gen_emb = gen_faces[0].normed_embedding
    sim = float(np.dot(src_emb, gen_emb))
    print(f"Face Cosine Similarity: {sim:.4f}")
