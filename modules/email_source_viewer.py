"""
modules/email_source_viewer.py
==============================
Playwright-powered intelligent source webpage navigation and email locator for Email Research.

Capabilities:
1. Reusable managed browser context (avoids spawning separate browser processes per click).
2. Strict isolation: Dedicated browser profile, does not touch Module 0B or Gemini workers.
3. Intelligent locator strategy:
   - Exact case-insensitive matching with boundary guards.
   - Visibility filtering (skips hidden elements, scripts, styles, off-screen nodes).
   - Priority scoring for main content, contact/about sections, and mailto links.
   - Innermost element specificity.
4. Dynamic content readiness & YouTube description expander handling.
5. High-contrast, reversible CSS outline & pulsing highlight (auto-cleans after 12s).
6. Non-blocking on-page fallback notification with copy & retry controls when email is not found.
7. Safe URL verification and fail-safe exception handling.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from loguru import logger
from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from modules.config import EMAIL_SOURCE_VIEWER_HEADLESS, EMAIL_SOURCE_VIEWER_PROFILE_DIR, PROJECT_ROOT
from modules.control_center.pipeline_state import sanitize_browser_profile_locks_and_crash_state


def is_safe_http_url(url: Optional[str]) -> bool:
    """Validates that a URL is a valid, safe HTTP or HTTPS URL."""
    if not url or not isinstance(url, str):
        return False
    u = url.strip()
    lower = u.lower()
    if lower.startswith(("javascript:", "data:", "file:", "vbscript:", "blob:", "ftp:", "about:")):
        return False
    if not (lower.startswith("http://") or lower.startswith("https://")):
        return False
    try:
        import urllib.parse
        parsed = urllib.parse.urlsplit(u)
        return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


# Client-side JavaScript locator & highlighter script
LOCATOR_AND_HIGHLIGHT_SCRIPT = r"""
(args) => {
  const targetEmail = (args.email || '').trim();
  if (!targetEmail) {
    return { success: false, found: false, count: 0, reason: 'Empty email provided' };
  }

  const cleanEmail = targetEmail.toLowerCase();

  function escapeRegex(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  // Robust email boundary pattern allowing sentence periods, commas, colons, brackets, quotes, etc.
  const emailRegex = new RegExp(
    `(^|[^a-zA-Z0-9._%+-])${escapeRegex(cleanEmail)}($|[^a-zA-Z0-9_%+-]|\\.(?!\\w)|,(?!\\w))`,
    'i'
  );

  // Modern YouTube & Web Expander Handler
  try {
    const expandSelectors = [
      // Modern YouTube channel header description preview "...more"
      'yt-description-preview-view-model button',
      '#channel-tagline [role="button"]',
      '#channel-tagline button',
      'ytd-channel-tagline-renderer button',
      '#description-container button',
      // Video description expanders
      '#description-inline-expander tp-yt-paper-button',
      '#description-inline-expander #expand',
      'ytd-text-inline-expander #expand',
      'tp-yt-paper-button#expand',
      '#snippet #expand',
      '#expand-sizer #expand',
      'button#expand'
    ];
    for (const sel of expandSelectors) {
      const btns = document.querySelectorAll(sel);
      for (const btn of btns) {
        if (btn && btn.offsetParent !== null) {
          btn.click();
          break;
        }
      }
    }

    // Also look for elements with literal text "...more" or "more" in description containers
    const moreElements = document.querySelectorAll('yt-description-preview-view-model span, #description span');
    for (const span of moreElements) {
      const txt = (span.textContent || '').trim().toLowerCase();
      if (txt === '...more' || txt === 'more') {
        const clickable = span.closest('button, [role="button"]') || span;
        clickable.click();
        break;
      }
    }
  } catch (e) {}

  function isTagIgnored(el) {
    if (!el || el.nodeType !== Node.ELEMENT_NODE) return true;
    const tag = el.tagName.toLowerCase();
    return ['script', 'style', 'noscript', 'template', 'head', 'meta', 'link', 'svg'].includes(tag);
  }

  // Visibility checker
  function isVisible(el) {
    if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
    if (isTagIgnored(el)) return false;

    // Reject if any ancestor is a script, style, or template tag
    let p = el.parentElement;
    while (p) {
      if (isTagIgnored(p)) return false;
      p = p.parentElement;
    }

    if (el.hidden || el.getAttribute('aria-hidden') === 'true') {
      return false;
    }
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0 && !el.getClientRects().length) {
      return false;
    }
    return true;
  }

  function getDepth(el) {
    let d = 0;
    let curr = el;
    while (curr && curr.parentElement) {
      d++;
      curr = curr.parentElement;
    }
    return d;
  }

  const candidates = [];
  const visitedElements = new Set();

  // A. Check mailto links
  const links = document.querySelectorAll('a[href*="@"], a[href^="mailto:"]');
  for (const a of links) {
    if (!isVisible(a)) continue;
    const href = (a.getAttribute('href') || '').toLowerCase();
    if (href.startsWith('mailto:')) {
      const emailPart = href.replace(/^mailto:/, '').split('?')[0].trim();
      if (emailPart.toLowerCase() === cleanEmail || emailRegex.test(emailPart)) {
        candidates.push({ element: a, type: 'mailto', text: a.textContent || '', depth: getDepth(a) });
        visitedElements.add(a);
      }
    } else if (emailRegex.test(a.textContent || '')) {
      candidates.push({ element: a, type: 'link_text', text: a.textContent || '', depth: getDepth(a) });
      visitedElements.add(a);
    }
  }

  // B. Exact text node walker (ignoring scripts/styles)
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT, null);
  let node;
  while ((node = walker.nextNode())) {
    const parentEl = node.parentElement;
    if (!parentEl || isTagIgnored(parentEl)) continue;

    let ancestor = parentEl;
    let inForbiddenTag = false;
    while (ancestor) {
      if (isTagIgnored(ancestor)) {
        inForbiddenTag = true;
        break;
      }
      ancestor = ancestor.parentElement;
    }
    if (inForbiddenTag) continue;

    const text = node.textContent;
    if (!text || text.indexOf('@') === -1) continue;

    if (emailRegex.test(text)) {
      let target = parentEl;
      if (target && isVisible(target) && !visitedElements.has(target)) {
        candidates.push({
          element: target,
          type: 'text_node',
          text: text,
          depth: getDepth(target)
        });
        visitedElements.add(target);
      }
    }
  }

  // C. Split node & inline element search (Phase 6 requirement)
  // If email is split across adjacent inline elements (e.g. <span>contact@</span><span>example.com</span>)
  if (candidates.length === 0) {
    const allContainers = document.querySelectorAll('p, div, span, section, article, li, td, a, ytd-channel-tagline-renderer, yt-attributed-string');
    for (const container of allContainers) {
      if (visitedElements.has(container) || !isVisible(container)) continue;
      const cText = (container.textContent || '').replace(/\s+/g, ' ');
      if (cText.indexOf('@') !== -1 && emailRegex.test(cText)) {
        // Collect text nodes in this container
        const subWalker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT, null);
        const textNodes = [];
        let sn;
        while ((sn = subWalker.nextNode())) {
          if (!isTagIgnored(sn.parentElement)) textNodes.push(sn);
        }
        let fullConcat = '';
        const nodeOffsets = [];
        for (const tn of textNodes) {
          const s = fullConcat.length;
          fullConcat += tn.textContent;
          const e = fullConcat.length;
          nodeOffsets.push({ node: tn, start: s, end: e });
        }
        const mIdx = fullConcat.toLowerCase().indexOf(cleanEmail);
        if (mIdx !== -1) {
          const mEnd = mIdx + cleanEmail.length;
          const matchingNodes = nodeOffsets.filter(no => no.end > mIdx && no.start < mEnd);
          if (matchingNodes.length > 0) {
            const firstMatchedEl = matchingNodes[0].node.parentElement;
            const targetEl = isVisible(firstMatchedEl) ? firstMatchedEl : container;
            if (!visitedElements.has(targetEl)) {
              candidates.push({
                element: targetEl,
                relatedElements: matchingNodes.map(mn => mn.node.parentElement).filter(el => el && isVisible(el)),
                type: 'split_text_container',
                text: container.textContent || '',
                depth: getDepth(targetEl)
              });
              visitedElements.add(targetEl);
            }
          }
        }
      }
    }
  }

  if (candidates.length === 0) {
    return { success: false, found: false, count: 0 };
  }

  // Score candidate elements
  const contactKeywords = ['contact', 'business', 'inquiry', 'inquiries', 'email', 'about', 'reach', 'connect', 'author', 'creator', 'channel', 'bio', 'profile', 'press', 'booking', 'description'];
  const demeritKeywords = ['header', 'nav', 'navbar', 'menu', 'sidebar'];

  function scoreCandidate(c) {
    let score = 100;
    const el = c.element;
    const textLen = (c.text || el.textContent || '').trim().length;

    if (c.type === 'mailto') score += 40;
    score += Math.min(30, c.depth * 2);
    score += Math.max(0, 40 - Math.min(40, Math.floor(textLen / 8)));

    let curr = el;
    let inContact = false;
    let inDemerit = false;
    let inMain = false;

    while (curr && curr !== document.body) {
      const tag = curr.tagName.toLowerCase();
      const id = (curr.id || '').toLowerCase();
      const cls = (curr.className && typeof curr.className === 'string') ? curr.className.toLowerCase() : '';
      const combined = `${tag} ${id} ${cls}`;

      if (['main', 'article', 'section'].includes(tag) || id === 'content' || cls.includes('content') || id === 'description' || cls.includes('description') || tag.includes('about')) {
        inMain = true;
      }
      for (const kw of contactKeywords) {
        if (combined.includes(kw)) {
          inContact = true;
          break;
        }
      }
      for (const dk of demeritKeywords) {
        if (combined.includes(dk)) {
          inDemerit = true;
          break;
        }
      }
      curr = curr.parentElement;
    }

    if (inContact) score += 50;
    if (inMain) score += 30;
    if (inDemerit && !inContact) score -= 30;
    if (textLen > 1500) score -= 40;

    return score;
  }

  for (const c of candidates) {
    c.score = scoreCandidate(c);
  }
  candidates.sort((a, b) => b.score - a.score);

  const bestCandidate = candidates[0];
  const best = bestCandidate.element;

  // Scroll into view & center across window and scrollable parent containers
  try {
    best.scrollIntoView({ behavior: 'auto', block: 'center', inline: 'center' });
    const rect = best.getBoundingClientRect();
    const targetY = window.pageYOffset + rect.top - (window.innerHeight / 2) + (rect.height / 2);
    window.scrollTo(0, Math.max(0, targetY));
  } catch (e) {
    try {
      best.scrollIntoView();
    } catch (e2) {}
  }

  // Also ensure scrollable parent containers (such as modals/dialogs) are centered on the element
  try {
    let p = best.parentElement;
    while (p && p !== document.body) {
      const overflowY = window.getComputedStyle(p).overflowY;
      if (['auto', 'scroll'].includes(overflowY) && p.scrollHeight > p.clientHeight) {
        const pRect = p.getBoundingClientRect();
        const elRect = best.getBoundingClientRect();
        p.scrollTop += (elRect.top - pRect.top) - (p.clientHeight / 2) + (elRect.height / 2);
      }
      p = p.parentElement;
    }
  } catch (e) {}

  // Inject Stylesheet
  const styleId = 'tai-source-viewer-styles';
  if (!document.getElementById(styleId)) {
    const style = document.createElement('style');
    style.id = styleId;
    style.textContent = `
      @keyframes taiEmailPulse {
        0% {
          outline-color: #f59e0b;
          box-shadow: 0 0 0 4px rgba(245, 158, 11, 0.4), 0 0 15px rgba(245, 158, 11, 0.6);
        }
        50% {
          outline-color: #10b981;
          box-shadow: 0 0 0 6px rgba(16, 185, 129, 0.5), 0 0 20px rgba(16, 185, 129, 0.7);
        }
        100% {
          outline-color: #f59e0b;
          box-shadow: 0 0 0 4px rgba(245, 158, 11, 0.4), 0 0 15px rgba(245, 158, 11, 0.6);
        }
      }
      .tai-email-source-highlight {
        outline: 3px solid #f59e0b !important;
        outline-offset: 3px !important;
        background-color: #fef08a !important;
        color: #0f172a !important;
        border-radius: 4px !important;
        padding: 2px 4px !important;
        transition: all 0.25s ease-in-out !important;
        animation: taiEmailPulse 2s infinite ease-in-out !important;
        position: relative !important;
        z-index: 2147483640 !important;
      }
      .tai-source-badge {
        position: absolute;
        top: -32px;
        left: 0;
        background: #0f172a;
        color: #10b981;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, monospace;
        font-size: 11px;
        font-weight: 700;
        padding: 4px 8px;
        border-radius: 4px;
        border: 1px solid #10b981;
        z-index: 2147483647;
        white-space: nowrap;
        box-shadow: 0 4px 12px rgba(0,0,0,0.5);
        pointer-events: none;
        transition: opacity 0.5s ease-out;
      }
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  // Remove existing highlight on any other element
  document.querySelectorAll('.tai-email-source-highlight').forEach(el => el.classList.remove('tai-email-source-highlight'));
  document.querySelectorAll('.tai-source-badge').forEach(el => el.remove());

  // Apply Highlight
  best.classList.add('tai-email-source-highlight');
  if (bestCandidate.relatedElements && bestCandidate.relatedElements.length > 0) {
    bestCandidate.relatedElements.forEach(rel => {
      if (rel && rel.classList) rel.classList.add('tai-email-source-highlight');
    });
  }

  // Attach Badge
  const badge = document.createElement('div');
  badge.className = 'tai-source-badge';
  badge.textContent = `✓ Discovered Email: ${cleanEmail}`;
  try {
    best.appendChild(badge);
  } catch (e) {
    if (best.parentElement) best.parentElement.appendChild(badge);
  }

  // Remove Not-Found banner if it was present
  const notFoundCard = document.getElementById('tai-email-not-found-card');
  if (notFoundCard) notFoundCard.remove();

  // Auto-cleanup timer (15 seconds as per requirements)
  const durationMs = args.durationMs || 15000;
  setTimeout(() => {
    try {
      best.classList.remove('tai-email-source-highlight');
      if (bestCandidate.relatedElements) {
        bestCandidate.relatedElements.forEach(rel => {
          if (rel && rel.classList) rel.classList.remove('tai-email-source-highlight');
        });
      }
      if (badge && badge.parentElement) badge.remove();
      const styleTag = document.getElementById(styleId);
      if (styleTag && !document.querySelector('.tai-email-source-highlight')) {
        styleTag.remove();
      }
    } catch (e) {}
  }, durationMs);

  return {
    success: true,
    found: true,
    count: candidates.length,
    tag: best.tagName,
    score: bestCandidate.score,
    email: cleanEmail
  };
}
"""

INJECT_NOT_FOUND_BANNER_SCRIPT = r"""
(args) => {
  const email = (args.email || '').trim();
  const bannerId = 'tai-email-not-found-card';
  if (document.getElementById(bannerId)) return;

  function escapeHtml(s) {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  const card = document.createElement('div');
  card.id = bannerId;
  card.style.cssText = `
    position: fixed;
    top: 20px;
    right: 20px;
    max-width: 420px;
    z-index: 2147483647;
    background: #0f172a;
    border: 1px solid #eab308;
    border-radius: 8px;
    padding: 14px 18px;
    color: #f8fafc;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
    box-shadow: 0 10px 25px rgba(0,0,0,0.7);
    font-size: 12px;
    line-height: 1.45;
  `;

  card.innerHTML = `
    <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px;">
      <div style="display: flex; align-items: center; gap: 6px; font-weight: 700; color: #eab308; font-size: 13px;">
        <span>⚠️</span> <span>Email Not Found on Current Page</span>
      </div>
      <button id="tai-btn-close-banner" style="background: transparent; border: none; color: #94a3b8; font-size: 18px; cursor: pointer; padding: 0 4px; line-height: 1;">&times;</button>
    </div>
    <div style="color: #cbd5e1; margin-bottom: 6px;">
      Discovered email: <strong style="color: #38bdf8; font-family: monospace;">${escapeHtml(email)}</strong>
    </div>
    <div style="font-size: 11px; color: #94a3b8; margin-bottom: 12px;">
      The email address was discovered for this creator, but does not appear in the currently rendered DOM of this page. The page has been kept open for manual inspection.
    </div>
    <div style="display: flex; gap: 8px;">
      <button id="tai-btn-copy-email" style="background: #1e293b; border: 1px solid #475569; color: #f8fafc; padding: 5px 12px; border-radius: 4px; font-size: 11px; font-weight: 600; cursor: pointer;">📋 Copy Email</button>
      <button id="tai-btn-search-again" style="background: #2563eb; border: 1px solid #3b82f6; color: #ffffff; padding: 5px 12px; border-radius: 4px; font-size: 11px; font-weight: 600; cursor: pointer;">🔍 Search Again</button>
    </div>
  `;

  (document.body || document.documentElement).appendChild(card);

  const closeBtn = document.getElementById('tai-btn-close-banner');
  if (closeBtn) closeBtn.onclick = () => card.remove();

  const copyBtn = document.getElementById('tai-btn-copy-email');
  if (copyBtn) {
    copyBtn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(email);
        copyBtn.textContent = '✓ Copied!';
        setTimeout(() => { copyBtn.textContent = '📋 Copy Email'; }, 2000);
      } catch(e) {
        copyBtn.textContent = 'Copied!';
      }
    };
  }

  const retryBtn = document.getElementById('tai-btn-search-again');
  if (retryBtn) {
    retryBtn.onclick = () => {
      retryBtn.textContent = 'Searching...';
      if (typeof window.__tai_locate_email === 'function') {
        window.__tai_locate_email(email);
      }
      setTimeout(() => { retryBtn.textContent = '🔍 Search Again'; }, 1500);
    };
  }
}
"""


class EmailSourceViewerResult:
    """Encapsulates the outcome of viewing an email source webpage."""

    def __init__(
        self,
        success: bool,
        found_on_page: bool,
        url: str,
        email: Optional[str] = None,
        occurrences_count: int = 0,
        state: str = "EMAIL_FOUND",
        message: str = "",
        error: Optional[str] = None,
        timing_metrics: Optional[Dict[str, Any]] = None,
        video_id: Optional[str] = None,
    ) -> None:
        self.success = success
        self.found_on_page = found_on_page
        self.url = url
        self.email = email
        self.occurrences_count = occurrences_count
        self.state = state
        self.message = message
        self.error = error
        self.timing_metrics = timing_metrics or {}
        self.video_id = video_id

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "found_on_page": self.found_on_page,
            "url": self.url,
            "email": self.email,
            "occurrences_count": self.occurrences_count,
            "state": self.state,
            "message": self.message,
            "error": self.error,
            "timing_metrics": self.timing_metrics,
            "video_id": self.video_id,
        }

    def __repr__(self) -> str:
        return f"<EmailSourceViewerResult success={self.success} found_on_page={self.found_on_page} state={self.state} count={self.occurrences_count}>"


class EmailSourceViewer:
    """
    Playwright-powered intelligent source webpage navigation & email highlighter.
    Maintains a reusable managed persistent browser session for fast, safe inspection.
    """

    def __init__(
        self,
        profile_dir: Optional[Path] = None,
        headless: Optional[bool] = None,
    ) -> None:
        self.profile_dir = (profile_dir or EMAIL_SOURCE_VIEWER_PROFILE_DIR).resolve()
        self.headless = EMAIL_SOURCE_VIEWER_HEADLESS if headless is None else headless
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="email_source_viewer")
        self._playwright: Optional[Playwright] = None
        self._context: Optional[BrowserContext] = None
        self._page: Optional[Page] = None

    def _is_on_worker_thread(self) -> bool:
        return threading.current_thread().name.startswith("email_source_viewer")

    def is_browser_running(self) -> bool:
        """Checks if the managed browser context is active with at least one open page."""
        with self._lock:
            if not self._context:
                return False
            try:
                pages = self._context.pages
                return len(pages) > 0 and not all(p.is_closed() for p in pages)
            except Exception:
                return False

    def _ensure_browser_context(self) -> Tuple[BrowserContext, Page, bool]:
        """Ensures that a valid persistent browser context and active page exist. Returns (context, page, was_reused)."""
        with self._lock:
            # Check if active page is valid and responsive
            if self._context and self._page and not self._page.is_closed():
                try:
                    _ = self._page.url
                    return self._context, self._page, True
                except Exception:
                    logger.debug("[EMAIL_SOURCE_VIEWER] Active page probe failed, checking context...")

            # Check if context exists with another page
            if self._context:
                try:
                    open_pages = [p for p in self._context.pages if not p.is_closed()]
                    if open_pages:
                        self._page = open_pages[0]
                        return self._context, self._page, True
                    # If all pages were closed, create a new page in the same context
                    self._page = self._context.new_page()
                    return self._context, self._page, True
                except Exception:
                    logger.debug("[EMAIL_SOURCE_VIEWER] Existing context expired, re-launching...")
                    self.close()

            # Clean locks and crash bubbles before launching
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            sanitize_browser_profile_locks_and_crash_state(self.profile_dir)

            if not self._playwright:
                self._playwright = sync_playwright().start()

            launch_args = [
                "--disable-infobars",
                "--disable-dev-shm-usage",
                "--disable-session-crashed-bubble",
                "--hide-crash-restore-bubble",
                "--no-default-browser-check",
            ]
            ignore_flags = ["--enable-automation"]

            try:
                # Attempt persistent context with system Chrome
                self._context = self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir),
                    headless=self.headless,
                    channel="chrome",
                    args=launch_args,
                    ignore_default_args=ignore_flags,
                    viewport={"width": 1280, "height": 840},
                )
                logger.info(f"[EMAIL_SOURCE_VIEWER] Launched Chrome context (profile={self.profile_dir.name})")
            except Exception as exc:
                logger.warning(f"[EMAIL_SOURCE_VIEWER] System Chrome launch note ({exc}), using Chromium fallback...")
                self._context = self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir),
                    headless=self.headless,
                    args=launch_args,
                    ignore_default_args=ignore_flags,
                    viewport={"width": 1280, "height": 840},
                )

            if self._context.pages:
                self._page = self._context.pages[0]
            else:
                self._page = self._context.new_page()

            return self._context, self._page, False

    def view_source(
        self,
        url: str,
        email: Optional[str] = None,
        video_id: Optional[str] = None,
        timeout_seconds: float = 30.0,
    ) -> EmailSourceViewerResult:
        """
        Opens the exact source webpage, navigates, locates the discovered email,
        scrolls it into view, and applies a clear highlight.
        """
        clean_url = (url or "").strip()
        # Quick validation before dispatching to thread
        if not clean_url or not is_safe_http_url(clean_url):
            logger.warning(f"[EMAIL_SOURCE_VIEWER] Rejected invalid or unsafe source URL: {url}")
            return EmailSourceViewerResult(
                success=False,
                found_on_page=False,
                url=url or "",
                email=email,
                occurrences_count=0,
                state="NAVIGATION_FAILED",
                message=f"Source URL '{url}' is invalid or unsafe.",
                error="Invalid or unsafe source URL",
                video_id=video_id,
            )

        if self._is_on_worker_thread():
            return self._view_source_impl(clean_url, email, video_id, timeout_seconds)
        future = self._executor.submit(self._view_source_impl, clean_url, email, video_id, timeout_seconds)
        return future.result()

    def _view_source_impl(
        self,
        url: str,
        email: Optional[str] = None,
        video_id: Optional[str] = None,
        timeout_seconds: float = 30.0,
    ) -> EmailSourceViewerResult:
        t_start = time.time()
        with self._lock:
            # 1. Initialize or reuse managed browser session
            t_ctx_start = time.time()
            try:
                context, page, was_reused = self._ensure_browser_context()
                # If page is on an internal browser error page from a prior failed navigation, replace with fresh page
                if page.url.startswith("chrome-error://") or "chromewebdata" in page.url:
                    try:
                        page.close()
                    except Exception:
                        pass
                    page = context.new_page()
                    self._page = page
            except Exception as exc:
                logger.error(f"[EMAIL_SOURCE_VIEWER] Failed to initialize browser context: {exc}")
                return EmailSourceViewerResult(
                    success=False,
                    found_on_page=False,
                    url=url,
                    email=email,
                    occurrences_count=0,
                    state="NAVIGATION_FAILED",
                    message=f"Browser launch failed: {exc}",
                    error=str(exc),
                    video_id=video_id,
                    timing_metrics={
                        "total_elapsed_ms": round((time.time() - t_start) * 1000, 1),
                        "browser_reused": False,
                    },
                )
            t_ctx_ready = time.time()

            # Bring page and Chrome window to foreground
            try:
                page.bring_to_front()
            except Exception:
                pass

            if sys.platform == "win32" and not self.headless:
                try:
                    import ctypes
                    user32 = ctypes.windll.user32
                    def enum_wnd(hwnd, extra):
                        if user32.IsWindowVisible(hwnd):
                            length = user32.GetWindowTextLengthW(hwnd)
                            if length > 0:
                                buff = ctypes.create_unicode_buffer(length + 1)
                                user32.GetWindowTextW(hwnd, buff, length + 1)
                                title = buff.value
                                if "Chrome" in title or "Chromium" in title or "YouTube" in title:
                                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                                    user32.SetForegroundWindow(hwnd)
                        return True
                    cb = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(enum_wnd)
                    user32.EnumWindows(cb, 0)
                except Exception:
                    pass

            # 2. Navigate to source webpage
            t_nav_start = time.time()
            logger.info(f"[EMAIL_SOURCE_VIEWER] Navigating to source URL: {url} (reused={was_reused})")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=int(timeout_seconds * 1000))
            except Exception as exc:
                logger.error(f"[EMAIL_SOURCE_VIEWER] Error loading source URL {url}: {exc}")
                try:
                    page.close()
                    self._page = None
                except Exception:
                    pass
                return EmailSourceViewerResult(
                    success=False,
                    found_on_page=False,
                    url=url,
                    email=email,
                    occurrences_count=0,
                    state="NAVIGATION_FAILED",
                    message=f"Failed to load source webpage: {exc}",
                    error=str(exc),
                    video_id=video_id,
                    timing_metrics={
                        "browser_init_ms": round((t_ctx_ready - t_ctx_start) * 1000, 1),
                        "total_elapsed_ms": round((time.time() - t_start) * 1000, 1),
                        "browser_reused": was_reused,
                    },
                )
            t_dom_ready = time.time()

            # If no email was specified, leave the page open for manual inspection
            clean_email = (email or "").strip()
            if not clean_email or clean_email == "—":
                logger.info(f"[EMAIL_SOURCE_VIEWER] Opened source URL {url} without email target.")
                return EmailSourceViewerResult(
                    success=True,
                    found_on_page=False,
                    url=url,
                    email=None,
                    occurrences_count=0,
                    state="SOURCE_OPENED",
                    message="Source webpage opened for manual review.",
                    video_id=video_id,
                    timing_metrics={
                        "browser_init_ms": round((t_ctx_ready - t_ctx_start) * 1000, 1),
                        "nav_dom_ready_ms": round((t_dom_ready - t_nav_start) * 1000, 1),
                        "total_elapsed_ms": round((time.time() - t_start) * 1000, 1),
                        "browser_reused": was_reused,
                    },
                )

            # 3. Intelligent email locator & bounded dynamic polling
            t_search_start = time.time()
            max_poll_sec = 3.0
            poll_interval = 0.2
            found_data: Dict[str, Any] = {"found": False, "count": 0}

            while True:
                try:
                    res = page.evaluate(LOCATOR_AND_HIGHLIGHT_SCRIPT, {"email": clean_email, "durationMs": 15000})
                    if res and res.get("found"):
                        found_data = res
                        break
                except Exception as exc:
                    logger.debug(f"[EMAIL_SOURCE_VIEWER] Intermediate DOM inspection note: {exc}")

                if time.time() - t_search_start >= max_poll_sec:
                    break
                time.sleep(poll_interval)

            t_search_end = time.time()
            timing_metrics = {
                "browser_init_ms": round((t_ctx_ready - t_ctx_start) * 1000, 1),
                "nav_dom_ready_ms": round((t_dom_ready - t_nav_start) * 1000, 1),
                "search_ms": round((t_search_end - t_search_start) * 1000, 1),
                "total_elapsed_ms": round((time.time() - t_start) * 1000, 1),
                "browser_reused": was_reused,
            }

            # 4. Handle matching result
            if found_data.get("found"):
                count = found_data.get("count", 1)
                logger.info(
                    f"[EMAIL_SOURCE_VIEWER] Successfully located & highlighted '{clean_email}' "
                    f"({count} occurrence(s)) on {url} in {timing_metrics['total_elapsed_ms']}ms"
                )
                res_obj = EmailSourceViewerResult(
                    success=True,
                    found_on_page=True,
                    url=url,
                    email=clean_email,
                    occurrences_count=count,
                    state="EMAIL_HIGHLIGHTED",
                    message=f"Discovered email located and highlighted ({count} match{'es' if count != 1 else ''}).",
                    video_id=video_id,
                    timing_metrics=timing_metrics,
                )
            else:
                # 5. Email not found: Keep page open and inject fallback non-blocking banner
                logger.info(f"[EMAIL_SOURCE_VIEWER] Email '{clean_email}' not found in rendered DOM of {url}")
                try:
                    page.evaluate(INJECT_NOT_FOUND_BANNER_SCRIPT, {"email": clean_email})
                except Exception as exc:
                    logger.debug(f"[EMAIL_SOURCE_VIEWER] Note injecting not-found banner: {exc}")

                res_obj = EmailSourceViewerResult(
                    success=True,
                    found_on_page=False,
                    url=url,
                    email=clean_email,
                    occurrences_count=0,
                    state="EMAIL_NOT_FOUND",
                    message=f"Email '{clean_email}' was not located on this page. Page kept open for manual review.",
                    video_id=video_id,
                    timing_metrics=timing_metrics,
                )

            # Publish event if event manager available
            try:
                from modules.control_center.event_manager import get_event_manager, EventType
                em = get_event_manager()
                em.publish(
                    event_type=EventType.EMAIL_SOURCE_COMPLETED,
                    metadata=res_obj.to_dict(),
                )
            except Exception:
                pass

            return res_obj

    def execute_on_worker_thread(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Executes a function on the dedicated worker thread that owns the Playwright context."""
        if self._is_on_worker_thread():
            return fn(*args, **kwargs)
        future = self._executor.submit(fn, *args, **kwargs)
        return future.result()

    def evaluate_on_page(self, script: str, arg: Any = None) -> Any:
        """Evaluates JavaScript on the active page from any caller thread safely."""
        def _impl():
            if self._page and not self._page.is_closed():
                return self._page.evaluate(script, arg)
            return None
        return self.execute_on_worker_thread(_impl)

    def close(self) -> None:
        """Closes browser page, context, and Playwright session."""
        if self._is_on_worker_thread():
            self._close_impl()
            return
        try:
            future = self._executor.submit(self._close_impl)
            future.result(timeout=10.0)
        except Exception:
            pass

    def _close_impl(self) -> None:
        with self._lock:
            try:
                if self._page and not self._page.is_closed():
                    self._page.close()
            except Exception:
                pass
            self._page = None

            try:
                if self._context:
                    self._context.close()
            except Exception:
                pass
            self._context = None

            try:
                if self._playwright:
                    self._playwright.stop()
            except Exception:
                pass
            self._playwright = None


_GLOBAL_VIEWER_LOCK = threading.Lock()
_GLOBAL_SOURCE_VIEWER: Optional[EmailSourceViewer] = None


def get_email_source_viewer(headless: Optional[bool] = None) -> EmailSourceViewer:
    """Returns the shared singleton EmailSourceViewer instance."""
    global _GLOBAL_SOURCE_VIEWER
    with _GLOBAL_VIEWER_LOCK:
        if _GLOBAL_SOURCE_VIEWER is None:
            _GLOBAL_SOURCE_VIEWER = EmailSourceViewer(headless=headless)
        elif headless is not None and _GLOBAL_SOURCE_VIEWER.headless != headless:
            _GLOBAL_SOURCE_VIEWER.close()
            _GLOBAL_SOURCE_VIEWER = EmailSourceViewer(headless=headless)
        return _GLOBAL_SOURCE_VIEWER


def reset_email_source_viewer() -> None:
    """Closes and resets the singleton instance (used for clean test teardowns)."""
    global _GLOBAL_SOURCE_VIEWER
    with _GLOBAL_VIEWER_LOCK:
        if _GLOBAL_SOURCE_VIEWER is not None:
            try:
                _GLOBAL_SOURCE_VIEWER.close()
            except Exception:
                pass
            _GLOBAL_SOURCE_VIEWER = None
