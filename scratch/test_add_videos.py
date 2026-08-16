from modules.csv_reader import Creator
from modules.youtube_metadata import process_video

test_urls = [
    "https://www.youtube.com/watch?v=bZ67m-y-9gQ",  # Automotive / Car review
    "https://www.youtube.com/watch?v=rN9XCgDcwY8",  # Cooking / Recipe tutorial
]

for url in test_urls:
    try:
        c = Creator(email="test_batch@gmail.com", video_url=url)
        meta = process_video(c, enable_oembed_fallback=True)
        print(f"Success: {meta.video_id} -> {meta.title} ({meta.uploader})")
    except Exception as exc:
        print(f"Error for {url}: {exc}")
