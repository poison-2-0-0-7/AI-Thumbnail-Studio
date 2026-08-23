"""
injector.py
===========
Asset loader, DOM overlay script injector, and deep real-time UI visibility inspector for Module 0B.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict
from loguru import logger
from playwright.sync_api import Page

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
CSS_PATH = ASSETS_DIR / "selector_overlay.css"
JS_PATH = ASSETS_DIR / "selector_overlay.js"


def get_overlay_css() -> str:
    """Read selector_overlay.css content."""
    if CSS_PATH.exists():
        return CSS_PATH.read_text(encoding="utf-8")
    return ""


def get_overlay_js() -> str:
    """Read selector_overlay.js content."""
    if JS_PATH.exists():
        return JS_PATH.read_text(encoding="utf-8")
    return ""


def inject_selector_overlay(page: Page, bridge: Optional[Any] = None) -> Dict[str, Any]:
    """
    Inject CSS and JavaScript selection overlay into the Playwright Page context.
    Executes deep DOM visibility, bounding box, elementFromPoint, and z-index inspection.
    Rehydrates persistent selection state from Module0BIntakeBridge if provided.
    """
    url = getattr(page, "url", "unknown")

    css_ok = False
    js_ok = False

    try:
        is_already_loaded = page.evaluate("() => !!window.__taiOverlayScriptLoaded")
        if not is_already_loaded:
            css_content = get_overlay_css()
            if css_content:
                page.add_style_tag(content=css_content)
                css_ok = True

            js_content = get_overlay_js()
            if js_content:
                page.evaluate(js_content)
                js_ok = True
        else:
            css_ok = True
            js_ok = True

        if bridge:
            try:
                auth_cnt = len(getattr(bridge, "selected_candidates", [])) if hasattr(bridge, "selected_candidates") else 0
                ver_num = getattr(bridge, "selection_version", 0) if hasattr(bridge, "selection_version") else 0
                logger.info(f"[MODULE0B][BRIDGE_LIFECYCLE] event=INJECTION_BRIDGE bridge_id={id(bridge)} selected_count={auth_cnt} version={ver_num} url={url}")
                payload = bridge.get_state_payload() if hasattr(bridge, "get_state_payload") else bridge.get_selected_candidates_payload()
                synced = page.evaluate(
                    "(payload) => { if (typeof window.__taiSyncFromPayloads === 'function') { window.__taiSyncFromPayloads(payload, 'PYTHON_INJECTOR'); return true; } return false; }",
                    payload,
                )
                auth_count = payload.get("authoritative_selected_count", len(payload.get("selected_candidates", []))) if isinstance(payload, dict) else len(payload)
                ver = payload.get("version", 0) if isinstance(payload, dict) else 0
                if synced:
                    logger.info(f"[MODULE0B][SELECTION_STATE] event=HYDRATION_COMPLETE url={url} authoritative_selected_count={auth_count} version={ver}")
                else:
                    logger.debug(f"[MODULE0B][SELECTION_STATE] event=HYDRATION_WAITING url={url} attempt=1 reason=JS_SYNC_FN_NOT_READY")
            except Exception as sync_exc:
                logger.debug(f"[MODULE0B][INJECTOR] State rehydration sync exception: {sync_exc}")

        # Execute deep DOM visibility inspection script
        ui_diagnostics = page.evaluate("""() => {
            if (typeof window.__taiScanCards === 'function') {
                window.__taiScanCards();
            }

            const overlayRoot = document.getElementById('tai-module0b-overlay-root');
            const overlayRootAttached = !!overlayRoot;

            const widget = document.getElementById('tai-selected-counter-chip') || document.getElementById('tai-module0b-selection-counter') || document.getElementById('tai-widget-root');
            let widgetExists = !!widget;
            let widgetVisible = false;
            let widgetBox = { x: 0, y: 0, width: 0, height: 0 };
            let widgetDisplay = 'none';
            let widgetVisibility = 'hidden';
            let widgetOpacity = '0';
            let widgetZIndex = 'auto';

            if (widget) {
                const style = window.getComputedStyle(widget);
                widgetDisplay = style.display;
                widgetVisibility = style.visibility;
                widgetOpacity = style.opacity;
                widgetZIndex = style.zIndex;

                const rect = widget.getBoundingClientRect();
                widgetBox = { x: Math.round(rect.x), y: Math.round(rect.y), width: Math.round(rect.width), height: Math.round(rect.height) };
                widgetVisible = widgetDisplay !== 'none' && widgetVisibility !== 'hidden' && parseFloat(widgetOpacity) > 0 && rect.width > 0 && rect.height > 0;
            }

            // Inspect SELECT buttons
            const btns = Array.from(document.querySelectorAll('.tai-select-btn'));
            let btnsCreated = btns.length;
            let btnsVisible = 0;
            let btnsNonZero = 0;
            let btnsUnobscured = 0;

            let firstBtnRect = null;
            let firstBtnElementFromPoint = null;
            let firstBtnDisplay = 'none';
            let firstBtnVisibility = 'hidden';
            let firstBtnOpacity = '0';
            let firstBtnZIndex = 'auto';

            btns.forEach((btn, idx) => {
                const style = window.getComputedStyle(btn);
                const rect = btn.getBoundingClientRect();

                const isVisible = style.display !== 'none' && style.visibility !== 'hidden' && parseFloat(style.opacity) > 0;
                if (isVisible) btnsVisible++;

                const hasBounds = rect.width > 0 && rect.height > 0;
                if (hasBounds) btnsNonZero++;

                let topElemName = null;
                if (isVisible && hasBounds) {
                    const cx = rect.left + rect.width / 2;
                    const cy = rect.top + rect.height / 2;
                    if (cx >= 0 && cy >= 0 && cx <= window.innerWidth && cy <= window.innerHeight) {
                        const topElem = document.elementFromPoint(cx, cy);
                        if (topElem) {
                            topElemName = topElem.tagName + (topElem.className ? '.' + topElem.className : '');
                            if (topElem === btn || btn.contains(topElem) || topElem.contains(btn)) {
                                btnsUnobscured++;
                            }
                        }
                    }
                }

                if (idx === 0) {
                    firstBtnRect = { x: Math.round(rect.x), y: Math.round(rect.y), width: Math.round(rect.width), height: Math.round(rect.height) };
                    firstBtnElementFromPoint = topElemName;
                    firstBtnDisplay = style.display;
                    firstBtnVisibility = style.visibility;
                    firstBtnOpacity = style.opacity;
                    firstBtnZIndex = style.zIndex;
                }
            });

            const cardSelectors = [
                'ytd-rich-item-renderer',
                'ytd-video-renderer',
                'ytd-grid-video-renderer',
                'ytd-compact-video-renderer',
                'ytd-playlist-video-renderer',
                'ytd-reel-item-renderer',
                'ytd-lockup-view-model',
                'yt-lockup-view-model'
            ];
            const cardsFound = document.querySelectorAll(cardSelectors.join(', ')).length;

            return {
                overlayRootAttached: overlayRootAttached,
                widgetExists: widgetExists,
                widgetVisible: widgetVisible,
                widgetBox: widgetBox,
                widgetDisplay: widgetDisplay,
                widgetVisibility: widgetVisibility,
                widgetOpacity: widgetOpacity,
                widgetZIndex: widgetZIndex,
                cardsFound: cardsFound,
                btnsCreated: btnsCreated,
                btnsVisible: btnsVisible,
                btnsNonZero: btnsNonZero,
                btnsUnobscured: btnsUnobscured,
                firstBtnRect: firstBtnRect,
                firstBtnElementFromPoint: firstBtnElementFromPoint,
                firstBtnDisplay: firstBtnDisplay,
                firstBtnVisibility: firstBtnVisibility,
                firstBtnOpacity: firstBtnOpacity,
                firstBtnZIndex: firstBtnZIndex
            };
        }""")

        if not isinstance(ui_diagnostics, dict):
            ui_diagnostics = {}

        logger.info(f"[MODULE0B][REAL_BROWSER] Target page confirmed: {url}")
        logger.info(f"[MODULE0B][REAL_BROWSER] Cards detected: {ui_diagnostics.get('cardsFound', 0)}")
        logger.info(f"[MODULE0B][REAL_BROWSER] Overlay root attached: {'YES' if ui_diagnostics.get('overlayRootAttached') else 'NO'}")
        logger.info(f"[MODULE0B][REAL_BROWSER] Visible SELECT buttons: {ui_diagnostics.get('btnsVisible', 0)}")
        logger.info(f"[MODULE0B][REAL_BROWSER] Counter visible: {'YES' if ui_diagnostics.get('widgetVisible') else 'NO'}")
        logger.info(f"[MODULE0B][REAL_BROWSER] First button rect: {ui_diagnostics.get('firstBtnRect')}")
        logger.info(f"[MODULE0B][REAL_BROWSER] First button elementFromPoint: {ui_diagnostics.get('firstBtnElementFromPoint')}")
        logger.info(f"[MODULE0B][REAL_BROWSER] First button computed display: {ui_diagnostics.get('firstBtnDisplay')}")
        logger.info(f"[MODULE0B][REAL_BROWSER] First button computed visibility: {ui_diagnostics.get('firstBtnVisibility')}")
        logger.info(f"[MODULE0B][REAL_BROWSER] First button computed opacity: {ui_diagnostics.get('firstBtnOpacity')}")
        logger.info(f"[MODULE0B][REAL_BROWSER] First button computed z-index: {ui_diagnostics.get('firstBtnZIndex')}")

        return {
            "css_injected": css_ok,
            "js_injected": js_ok,
            "overlay_root_attached": ui_diagnostics.get("overlayRootAttached", False),
            "widget_exists": ui_diagnostics.get("widgetExists", False),
            "widget_visible": ui_diagnostics.get("widgetVisible", False),
            "cards_found": ui_diagnostics.get("cardsFound", 0),
            "btns_created": ui_diagnostics.get("btnsCreated", 0),
            "btns_visible": ui_diagnostics.get("btnsVisible", 0),
            "btns_unobscured": ui_diagnostics.get("btnsUnobscured", 0),
        }

    except Exception as exc:
        logger.warning(f"[MODULE0B][INJECTOR] Injection diagnostic exception on {url}: {exc}")
        return {
            "css_injected": css_ok,
            "js_injected": js_ok,
            "overlay_root_attached": False,
            "widget_exists": False,
            "widget_visible": False,
            "cards_found": 0,
            "btns_created": 0,
            "btns_visible": 0,
            "btns_unobscured": 0,
            "error": str(exc),
        }
