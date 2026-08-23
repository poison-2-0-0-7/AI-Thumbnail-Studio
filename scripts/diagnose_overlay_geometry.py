"""
diagnose_overlay_geometry.py
=============================
Real browser geometry diagnostic tool for Module 0B YouTube Selector Overlay.
Executes deep bounding box, computed style, elementFromPoint, and counter geometry logging across all YouTube video cards.
"""

import json
import sys
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import MODULE0B_BROWSER_PROFILE_DIR
from modules.module_0.prospect_0b.injector import get_overlay_js, get_overlay_css

DEBUG_DIR = PROJECT_ROOT / "data" / "debug" / "module0b"
DEBUG_DIR.mkdir(parents=True, exist_ok=True)


def run_geometry_diagnosis(url: str = "https://www.youtube.com/results?search_query=mrbeast"):
    profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n==================================================")
    print(f"MODULE 0B OVERLAY GEOMETRY DIAGNOSTIC RUN")
    print(f"Profile: {profile_dir}")
    print(f"Target URL: {url}")
    print(f"==================================================\n")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--no-first-run", "--no-default-browser-check"]
        )
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on("console", lambda msg: print(f"[CONSOLE] {msg.text}") if "POS LOG" in msg.text or "POS REASON" in msg.text or "MODULE0B" in msg.text else None)

        print(f"[*] Navigating to {url}...")
        page.goto(url, wait_until="domcontentloaded")
        time.sleep(3.0)

        # Inject CSS & JS
        css_text = get_overlay_css()
        js_text = get_overlay_js()

        page.add_style_tag(content=css_text)
        page.evaluate(js_text)

        # Trigger overlay reconciliation
        page.evaluate("window.__taiReconcileOverlays && window.__taiReconcileOverlays();")
        time.sleep(0.5)

        # Select 3 candidates to test selection counter badge rendering (e.g. 🎯 3 SELECTED)
        print("[*] Selecting 3 candidates to verify selection counter text updates...")
        page.evaluate("""() => {
            const btns = Array.from(document.querySelectorAll('.tai-select-btn')).slice(0, 3);
            btns.forEach(b => b.click());
        }""")
        time.sleep(0.5)

        # Scroll down 600px to test dynamic scrolling geometry
        print("[*] Scrolling down 600px...")
        page.evaluate("window.scrollBy(0, 600);")
        page.evaluate("window.dispatchEvent(new Event('scroll'));")
        time.sleep(0.5)

        # Deep Geometry Inspection JS Payload
        diag_js = """() => {
            const result = {
                windowInner: { w: window.innerWidth, h: window.innerHeight, scrollX: window.scrollX, scrollY: window.scrollY },
                overlayRoot: null,
                counter: null,
                table: [],
                debugPanel: null
            };

            // 1. Overlay Root Geometry & Computed Styles
            const root = document.getElementById('tai-module0b-overlay-root');
            if (root) {
                const r = root.getBoundingClientRect();
                const st = window.getComputedStyle(root);
                result.overlayRoot = {
                    rect: { x: r.x, y: r.y, w: r.width, h: r.height, top: r.top, left: r.left },
                    computed: { position: st.position, top: st.top, left: st.left, inset: st.inset, transform: st.transform, display: st.display, zIndex: st.zIndex },
                    parentName: root.parentElement ? root.parentElement.tagName + '#' + root.parentElement.id : 'NONE'
                };
            }

            // 2. Counter Widget Geometry & Computed Styles & elementFromPoint
            const widget = document.getElementById('tai-module0b-selection-counter') || document.getElementById('tai-widget-root');
            const badge = document.getElementById('tai-widget-badge') || (widget ? widget.querySelector('.tai-counter-badge') : null);

            if (widget && badge) {
                const r = badge.getBoundingClientRect();
                const st = window.getComputedStyle(badge);
                const cx = r.left + r.width / 2;
                const cy = r.top + r.height / 2;
                let hitName = 'out_of_bounds';
                if (cx >= 0 && cy >= 0 && cx <= window.innerWidth && cy <= window.innerHeight) {
                    const hit = document.elementFromPoint(cx, cy);
                    hitName = hit ? hit.tagName + '#' + hit.id + '.' + (hit.className || '') : 'null';
                }
                result.counter = {
                    tagName: widget.tagName,
                    id: widget.id,
                    className: widget.className,
                    textContent: badge.textContent ? badge.textContent.trim() : '',
                    outerHTMLSnippet: badge.outerHTML.slice(0, 500),
                    rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), top: Math.round(r.top), left: Math.round(r.left), right: Math.round(r.right), bottom: Math.round(r.bottom) },
                    computed: { position: st.position, top: st.top, left: st.left, right: st.right, bottom: st.bottom, transform: st.transform, display: st.display, visibility: st.visibility, opacity: st.opacity, zIndex: st.zIndex },
                    elementFromPoint: hitName
                };
            }

            // 3. Debug Panel Content
            const panel = document.getElementById('tai-module0b-debug-panel');
            if (panel) {
                result.debugPanel = panel.textContent;
            }

            // 4. Per-Button & Per-Card Geometry Table
            for (const [vid, rec] of window.__taiOverlaysByVideoId.entries()) {
                const btn = rec.button;
                const card = rec.card;
                const targetEl = rec.targetEl;

                const cardR = card ? card.getBoundingClientRect() : { x: 0, y: 0, width: 0, height: 0 };
                const targetR = targetEl ? targetEl.getBoundingClientRect() : { x: 0, y: 0, width: 0, height: 0 };
                const btnR = btn ? btn.getBoundingClientRect() : { x: 0, y: 0, width: 0, height: 0 };

                let btnComp = {};
                let btnHit = 'none';
                if (btn) {
                    const st = window.getComputedStyle(btn);
                    btnComp = { position: st.position, top: st.top, left: st.left, transform: st.transform, display: st.display, visibility: st.visibility, opacity: st.opacity, zIndex: st.zIndex };
                    const bx = btnR.left + btnR.width / 2;
                    const by = btnR.top + btnR.height / 2;
                    if (bx >= 0 && by >= 0 && bx <= window.innerWidth && by <= window.innerHeight) {
                        const hit = document.elementFromPoint(bx, by);
                        btnHit = hit ? hit.tagName + '#' + hit.id + '.' + (hit.className || '') : 'null';
                    }
                }

                let thumbHit = 'none';
                if (targetEl) {
                    const tx = targetR.left + 20;
                    const ty = targetR.top + 20;
                    if (tx >= 0 && ty >= 0 && tx <= window.innerWidth && ty <= window.innerHeight) {
                        const hit = document.elementFromPoint(tx, ty);
                        thumbHit = hit ? hit.tagName + '#' + hit.id + '.' + (hit.className || '') : 'null';
                    }
                }

                result.table.push({
                    video_id: vid,
                    cardTag: card ? card.tagName : 'NONE',
                    cardId: card ? card.id : '',
                    cardClass: card ? card.className : '',
                    cardRect: { x: Math.round(cardR.x), y: Math.round(cardR.y), w: Math.round(cardR.width), h: Math.round(cardR.height) },
                    targetTag: targetEl ? targetEl.tagName : 'NONE',
                    targetId: targetEl ? targetEl.id : '',
                    targetClass: targetEl ? targetEl.className : '',
                    targetRect: { x: Math.round(targetR.x), y: Math.round(targetR.y), w: Math.round(targetR.width), h: Math.round(targetR.height) },
                    btnRect: { x: Math.round(btnR.x), y: Math.round(btnR.y), w: Math.round(btnR.width), h: Math.round(btnR.height) },
                    btnComputed: btnComp,
                    btnHit: btnHit,
                    thumbHit: thumbHit
                });
            }

            return result;
        }"""

        geometry_report = page.evaluate(diag_js)

        # Save screenshot
        ts = time.strftime("%Y%m%d_%H%M%S")
        ss_path = DEBUG_DIR / f"geometry_diag_{ts}.png"
        page.screenshot(path=str(ss_path))
        print(f"[OK] Screenshot saved to: {ss_path}")

        browser.close()

    print("\n==================================================")
    print("OVERLAY ROOT GEOMETRY & COMPUTED STYLES")
    print("==================================================")
    print(json.dumps(geometry_report.get("overlayRoot"), indent=2))

    print("\n==================================================")
    print("COUNTER WIDGET GEOMETRY & COMPUTED STYLES")
    print("==================================================")
    print(json.dumps(geometry_report.get("counter"), indent=2))

    print("\n==================================================")
    print("DEBUG PANEL:")
    debug_text = str(geometry_report.get('debugPanel', '')).encode('ascii', 'ignore').decode('ascii')
    print(f"  {debug_text}")
    print("==================================================")

    print("\n========================================================================================================================")
    print("COMPACT OVERLAY BUTTON GEOMETRY TABLE")
    print("========================================================================================================================")
    print(f"{'VIDEO_ID':<12} | {'CARD_X':<6} | {'CARD_Y':<6} | {'CARD_W':<6} | {'CARD_H':<6} | {'TARGET_X':<8} | {'TARGET_Y':<8} | {'BTN_X':<6} | {'BTN_Y':<6} | {'BTN_W':<6} | {'BTN_H':<6} | {'COMP_TOP':<8} | {'COMP_LEFT':<9}")
    print("-" * 125)

    for item in geometry_report.get("table", []):
        vid = item["video_id"]
        c = item["cardRect"]
        t = item["targetRect"]
        b = item["btnRect"]
        comp = item.get("btnComputed", {})
        print(f"{vid:<12} | {c['x']:<6} | {c['y']:<6} | {c['w']:<6} | {c['h']:<6} | {t['x']:<8} | {t['y']:<8} | {b['x']:<6} | {b['y']:<6} | {b['w']:<6} | {b['h']:<6} | {comp.get('top', ''):<8} | {comp.get('left', ''):<9}")

    print("========================================================================================================================\n")

    # Detailed inspection of first 5 videos
    print("==================================================")
    print("DETAILED GEOMETRY INSPECTION FOR FIRST 5 VIDEOS")
    print("==================================================")
    for idx, item in enumerate(geometry_report.get("table", [])[:5]):
        print(f"\n--- VIDEO #{idx+1}: {item['video_id']} ---")
        print(f"  Card Tag/Id/Class:   {item['cardTag']} #{item['cardId']} .{item['cardClass']}")
        print(f"  Card Rect:           {item['cardRect']}")
        print(f"  Target Tag/Id/Class: {item['targetTag']} #{item['targetId']} .{item['targetClass']}")
        print(f"  Target Rect:         {item['targetRect']}")
        print(f"  Button Rect:         {item['btnRect']}")
        print(f"  Button Computed:     {item['btnComputed']}")
        print(f"  Button hit element:  {item['btnHit']}")
        print(f"  Thumb hit element:   {item['thumbHit']}")

    return geometry_report


if __name__ == "__main__":
    run_geometry_diagnosis()
