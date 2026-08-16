from bs4 import BeautifulSoup
from pathlib import Path

for fn in ["Ey_SfwEZPR0_generation_failed_20260816_130652.html", "Ey_SfwEZPR0_generation_failed_attempt_2_20260816_131146.html"]:
    p = Path("data/gemini_automation_debug") / fn
    if p.exists():
        html = p.read_text(encoding="utf-8")
        soup = BeautifulSoup(html, "html.parser")
        print(f"=== {fn} ({len(html)} bytes) ===")
        # Check text in messages
        text = soup.get_text()
        print("Text snippet (first 500 chars):", repr(text[:300].strip()))
        
        # Check all img tags
        imgs = soup.find_all("img")
        print(f"Found {len(imgs)} img tags:")
        for img in imgs:
            src = img.get("src", "")[:80]
            alt = img.get("alt", "")[:50]
            cls = img.get("class", [])
            print(f"  img: class={cls}, alt={alt}, src={src}")
            
        # Check alerts or errors
        alerts = soup.find_all("div", attrs={"role": "alert"})
        for al in alerts:
            print(f"  ALERT: {al.get_text().strip()}")
            
        # Check if generating indicator exists
        for sel in ['button[aria-label*="Stop"]', 'mat-progress-spinner', 'div.sparkle-animation']:
            found = soup.select(sel)
            if found:
                print(f"  GENERATING INDICATOR FOUND ({sel}): {len(found)}")
