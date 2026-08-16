import json
from pathlib import Path

meta_dir = Path("data/metadata")
for p in meta_dir.glob("*.json"):
    data = json.loads(p.read_text(encoding="utf-8"))
    title = str(data.get("title")).encode("ascii", "replace").decode()
    uploader = str(data.get("uploader")).encode("ascii", "replace").decode()
    desc = str(data.get("description", ""))[:100].encode("ascii", "replace").decode()
    print(f"ID: {p.stem} | Title: {title} | Uploader: {uploader}")
