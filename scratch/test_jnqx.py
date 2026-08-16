from pathlib import Path
from modules.thumbnail_downloader import process_thumbnail
from modules.youtube_metadata import load_cached_metadata
from modules.qwen_thumbnail_prompt import process_qwen_prompt

vid = "jNQXAC9IVRw"
meta = load_cached_metadata(vid)
print("Metadata:", meta.title)
thumb_data = process_thumbnail(meta)

try:
    pkg = process_qwen_prompt(thumb_data, force_refresh=True)
    print("Success! Prompt package created with blueprint primary subject:", pkg.blueprint.source.primary_subject if pkg.blueprint else "None")
except Exception as exc:
    print("Error:", exc)
