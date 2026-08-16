from modules.csv_reader import Creator
from modules.youtube_metadata import process_video
from modules.thumbnail_downloader import process_thumbnail

candidates = [
    "dQw4w9WgXcQ",  # Music / Historic Pop
    "jNQXAC9IVRw",  # Vlog / Landmark
]

for vid in candidates:
    url = f"https://www.youtube.com/watch?v={vid}"
    try:
        c = Creator(email=f"{vid}@example.com", video_url=url)
        meta = process_video(c, enable_oembed_fallback=True)
        thumb = process_thumbnail(meta)
        print(f"Success: {vid} -> Title: '{meta.title}', Thumb: {thumb.thumbnail_path}")
    except Exception as exc:
        print(f"Error {vid}: {exc}")
