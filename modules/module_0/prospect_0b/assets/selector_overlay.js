/**
 * selector_overlay.js
 * ===================
 * Injected JavaScript DOM observer & Selection UI engine for Module 0B Human YouTube Prospecting.
 *
 * Core Architecture & Guarantees:
 * 1. SINGLETON OVERLAY ROOT & SELECTED COUNTER CHIP:
 *    - Exactly ONE #tai-module0b-overlay-root attached to document.body.
 *    - Clean production #tai-selected-counter-chip injected into YouTube's top filter bar.
 *    - Zero blue debug bars or red injector banners on production UI.
 * 2. STABLE Map<video_id, OverlayRecord> RECONCILIATION:
 *    - Uses video_id as the ONLY stable identity.
 *    - Guarantees EXACTLY ONE button element per video_id in DOM (data-tai-video-id).
 *    - When DOM card elements are virtualized or replaced by YouTube, the existing record's
 *      card reference is updated while preserving the SAME button element.
 * 3. NO STRAY BUTTONS:
 *    - Strictly excludes topbar, masthead, guide, menus, headers, and comments.
 * 4. EVENT DEBOUNCING:
 *    - Scroll & resize events update button positions without creating buttons.
 *    - MutationObserver triggers debounced reconciliation.
 */

(function () {
  // Execute ONLY in top-level browser window context to prevent iframe pollution
  if (window.self !== window.top) {
    return;
  }

  // Execute ONLY on YouTube origins or mock test contexts (never on external non-YouTube sites)
  if (location.hostname && !location.hostname.includes("youtube.com") && !location.hostname.includes("localhost") && !location.hostname.includes("127.0.0.1")) {
    return;
  }

  console.log(`[MODULE0B][SELECTION_STATE] event=DOCUMENT_INIT url=${location.href} selected_count=${window.__taiCandidates ? window.__taiCandidates.length : 0}`);

  // Prevent multiple script initialization
  if (window.__taiOverlayScriptLoaded) {
    if (typeof window.__taiSyncStateFromPython === "function") {
      window.__taiSyncStateFromPython();
    }
    if (typeof window.__taiReconcileOverlays === "function") {
      window.__taiReconcileOverlays();
    }
    return;
  }
  window.__taiOverlayScriptLoaded = true;

  window.__taiSelectedVideoIds = window.__taiSelectedVideoIds || new Set();
  window.__taiCandidates = window.__taiCandidates || [];
  window.__taiOverlaysByVideoId = window.__taiOverlaysByVideoId || new Map(); // video_id -> { videoId, card, targetEl, button, meta }
  window.__taiSelectionVersion = window.__taiSelectionVersion || 0;
  window.__taiHydrated = false;

  function syncFromPayloads(payload, source) {
    if (!payload) return;
    let candidates = [];
    let incomingVersion = null;

    if (Array.isArray(payload)) {
      candidates = payload;
      incomingVersion = 0; // Legacy unversioned candidate array defaults to version 0
    } else if (typeof payload === "object") {
      candidates = Array.isArray(payload.selected_candidates) ? payload.selected_candidates : [];
      if (typeof payload.version === "number") {
        incomingVersion = payload.version;
      }
    }

    // STALE SYNC GUARD: Ignore incoming state if version is older than local optimistic version,
    // unless this is an authoritative rejection or direct RPC response
    if (source !== "RPC_SELECT_REJECTED" && incomingVersion !== null && incomingVersion < window.__taiSelectionVersion) {
      console.log(`[MODULE0B][SELECTION_STATE] event=STALE_SYNC_DISCARDED incoming_version=${incomingVersion} current_version=${window.__taiSelectionVersion} source=${source || "UNKNOWN"}`);
      return;
    }

    if (incomingVersion !== null) {
      window.__taiSelectionVersion = incomingVersion;
    }

    window.__taiSelectedVideoIds = window.__taiSelectedVideoIds || new Set();
    window.__taiCandidates = window.__taiCandidates || [];

    window.__taiSelectedVideoIds.clear();
    window.__taiCandidates = [];

    candidates.forEach(c => {
      const vId = c.video_id || (c.candidate && c.candidate.video_id);
      if (vId) {
        window.__taiSelectedVideoIds.add(vId);
        window.__taiCandidates.push(c);
      }
    });

    window.__taiHydrated = true;

    if (typeof window.__taiReconcileOverlays === "function") {
      window.__taiReconcileOverlays();
    }
    if (typeof window.__taiUpdateWidgetUI === "function") {
      window.__taiUpdateWidgetUI();
    }
  }
  window.__taiSyncFromPayloads = syncFromPayloads;

  let isHydrating = false;

  async function syncStateFromPython(retryCount = 0) {
    if (isHydrating && retryCount === 0 && window.__taiHydrated) return;
    isHydrating = true;

    const attemptNum = retryCount + 1;
    if (!window.__taiHydrated || retryCount % 5 === 0) {
      console.log(`[MODULE0B][SELECTION_STATE] event=HYDRATION_WAITING url=${location.href} attempt=${attemptNum}`);
    }

    let synced = false;
    try {
      if (typeof window.pyGetSelectedState === "function") {
        const state = await window.pyGetSelectedState();
        if (state) {
          syncFromPayloads(state, "PYTHON_GET_STATE");
          synced = true;
          const authCount = Array.isArray(state.selected_candidates) ? state.selected_candidates.length : (state.authoritative_selected_count || 0);
          console.log(`[MODULE0B][SELECTION_STATE] event=HYDRATION_RPC_READY url=${location.href} attempt=${attemptNum}`);
          console.log(`[MODULE0B][SELECTION_STATE] event=HYDRATION_COMPLETE url=${location.href} authoritative_selected_count=${authCount} version=${state.version || 0}`);
        }
      } else if (typeof window.pyGetSelectedCandidates === "function") {
        const pyCandidates = await window.pyGetSelectedCandidates();
        if (pyCandidates) {
          syncFromPayloads(pyCandidates, "PYTHON_GET_CANDIDATES");
          synced = true;
          const authCount = Array.isArray(pyCandidates) ? pyCandidates.length : (pyCandidates.authoritative_selected_count || 0);
          console.log(`[MODULE0B][SELECTION_STATE] event=HYDRATION_RPC_READY url=${location.href} attempt=${attemptNum}`);
          console.log(`[MODULE0B][SELECTION_STATE] event=HYDRATION_COMPLETE url=${location.href} authoritative_selected_count=${authCount} version=${pyCandidates.version || 0}`);
        }
      }
    } catch (err) {
      console.error(`[MODULE0B][SELECTION_STATE] event=HYDRATION_FAILED url=${location.href} reason=${err}`);
    } finally {
      isHydrating = false;
    }

    if (!synced) {
      if (retryCount < 50) {
        const delay = Math.min(100 + retryCount * 30, 400);
        setTimeout(() => {
          syncStateFromPython(retryCount + 1);
        }, delay);
      } else {
        console.log(`[MODULE0B][SELECTION_STATE] event=HYDRATION_FAILED url=${location.href} reason=MAX_RETRIES_EXCEEDED`);
      }
    }
  }
  window.__taiSyncStateFromPython = syncStateFromPython;

  // ---------------------------------------------------------------------------
  // 0. DOM HELPER UTILITIES (No innerHTML / TrustedTypes compliant)
  // ---------------------------------------------------------------------------
  function el(tag, props = {}, children = []) {
    const elem = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (k === "style" && typeof v === "string") {
        elem.style.cssText = v;
      } else if (k === "className") {
        elem.className = v;
      } else if (k === "id") {
        elem.id = v;
      } else if (k === "text" || k === "textContent") {
        elem.textContent = v;
      } else if (k.startsWith("on") && typeof v === "function") {
        elem.addEventListener(k.slice(2).toLowerCase(), v);
      } else {
        elem.setAttribute(k, v);
      }
    }
    for (const child of children) {
      if (typeof child === "string" || typeof child === "number") {
        elem.appendChild(document.createTextNode(String(child)));
      } else if (child instanceof Node) {
        elem.appendChild(child);
      }
    }
    return elem;
  }

  // ---------------------------------------------------------------------------
  // 1. SELF-CONTAINED CSS STYLES INJECTION
  // ---------------------------------------------------------------------------
  function ensureOverlayStyles() {
    if (document.getElementById("tai-overlay-styles")) return;
    const styleElem = document.createElement("style");
    styleElem.id = "tai-overlay-styles";
    styleElem.textContent = `
      #tai-module0b-overlay-root {
        position: fixed !important;
        top: 0px !important;
        left: 0px !important;
        width: 100vw !important;
        height: 100vh !important;
        pointer-events: none !important;
        z-index: 2147483647 !important;
        overflow: visible !important;
        display: block !important;
        visibility: visible !important;
        opacity: 1.0 !important;
      }
      .tai-select-btn {
        position: fixed !important;
        z-index: 2147483647 !important;
        background: #0284c7 !important;
        color: #ffffff !important;
        border: 2px solid #ffffff !important;
        border-radius: 6px !important;
        padding: 6px 12px !important;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif !important;
        font-size: 13px !important;
        font-weight: 800 !important;
        letter-spacing: 0.5px !important;
        cursor: pointer !important;
        box-shadow: 0 4px 14px rgba(0,0,0,0.6) !important;
        opacity: 1.0 !important;
        visibility: visible !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        user-select: none !important;
        pointer-events: auto !important;
        white-space: nowrap !important;
      }
      .tai-select-btn.tai-hidden {
        display: none !important;
        visibility: hidden !important;
        opacity: 0 !important;
        pointer-events: none !important;
      }
      .tai-select-btn:hover {
        transform: scale(1.08) !important;
        background: #2563eb !important;
        border-color: #ffffff !important;
      }
      .tai-select-btn.tai-selected {
        background: #16a34a !important;
        color: #ffffff !important;
        border-color: #ffffff !important;
        opacity: 1.0 !important;
        cursor: pointer !important;
      }
      .tai-select-btn.tai-selected:hover {
        background: #dc2626 !important;
      }
      #tai-selected-counter-chip,
      .tai-selected-counter-chip {
        display: inline-flex !important;
        align-items: center !important;
        justify-content: center !important;
        background: #0f172a !important;
        color: #38bdf8 !important;
        border: 1.5px solid #0284c7 !important;
        border-radius: 18px !important;
        padding: 6px 14px !important;
        margin: 0 8px 0 0 !important;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif !important;
        font-size: 13px !important;
        font-weight: 700 !important;
        letter-spacing: 0.2px !important;
        cursor: pointer !important;
        user-select: none !important;
        white-space: nowrap !important;
        vertical-align: middle !important;
        box-shadow: 0 2px 8px rgba(0, 0, 0, 0.4) !important;
        transition: all 0.2s ease !important;
        z-index: 2147483647 !important;
        pointer-events: auto !important;
        box-sizing: border-box !important;
      }
      #tai-selected-counter-chip.tai-has-selections,
      .tai-selected-counter-chip.tai-has-selections {
        background: #15803d !important;
        color: #ffffff !important;
        border-color: #22c55e !important;
        box-shadow: 0 2px 12px rgba(34, 197, 94, 0.4) !important;
      }
      #tai-selected-counter-chip:hover,
      .tai-selected-counter-chip:hover {
        transform: scale(1.04) !important;
      }
      #tai-module0b-overlay-root > #tai-selected-counter-chip {
        position: fixed !important;
        top: 68px !important;
        left: 24px !important;
      }
      #tai-widget-panel {
        display: none;
        position: fixed !important;
        top: 115px !important;
        left: 24px !important;
        width: 380px !important;
        max-height: 480px !important;
        background: #0f172a !important;
        border: 1.5px solid #334155 !important;
        border-radius: 12px !important;
        box-shadow: 0 12px 36px rgba(0,0,0,0.75) !important;
        flex-direction: column !important;
        overflow: hidden !important;
        z-index: 2147483647 !important;
        pointer-events: auto !important;
      }
      #tai-widget-panel.tai-open { display: flex !important; }
      .tai-panel-header {
        padding: 14px 16px !important;
        background: #1e293b !important;
        border-bottom: 1px solid #334155 !important;
        font-size: 15px !important;
        font-weight: 700 !important;
        color: #f8fafc !important;
        display: flex !important;
        justify-content: space-between !important;
        align-items: center !important;
      }
      .tai-panel-list { padding: 12px !important; overflow-y: auto !important; flex-grow: 1 !important; max-height: 320px !important; }
      .tai-panel-item {
        padding: 8px 10px !important;
        margin-bottom: 6px !important;
        background: #1e293b !important;
        border-radius: 6px !important;
        border-left: 3px solid #38bdf8 !important;
        font-size: 12px !important;
        color: #e2e8f0 !important;
      }
      .tai-panel-item-title { font-weight: 600 !important; white-space: nowrap !important; overflow: hidden !important; text-overflow: ellipsis !important; color: #ffffff !important; }
      .tai-panel-item-channel { font-size: 11px !important; color: #94a3b8 !important; }
      .tai-panel-footer { padding: 12px 16px !important; background: #1e293b !important; border-top: 1px solid #334155 !important; display: flex !important; gap: 10px !important; }
      .tai-btn-process { flex-grow: 1 !important; background: #16a34a !important; color: #ffffff !important; border: none !important; border-radius: 6px !important; padding: 10px !important; font-size: 13px !important; font-weight: 700 !important; cursor: pointer !important; }
      .tai-btn-clear { background: #475569 !important; color: #ffffff !important; border: none !important; border-radius: 6px !important; padding: 10px 14px !important; font-size: 13px !important; font-weight: 600 !important; cursor: pointer !important; }
    `;
    (document.head || document.documentElement).appendChild(styleElem);
  }

  // ---------------------------------------------------------------------------
  // 2. OVERLAY ROOT LAYER SINGLETON
  // ---------------------------------------------------------------------------
  function getOrCreateOverlayRoot() {
    let roots = document.querySelectorAll("#tai-module0b-overlay-root");
    if (roots.length > 1) {
      for (let i = 1; i < roots.length; i++) {
        if (roots[i].parentElement) roots[i].parentElement.removeChild(roots[i]);
      }
    }
    let root = roots[0];
    if (!root && document.body) {
      root = el("div", { id: "tai-module0b-overlay-root" });
      document.body.appendChild(root);
    }
    return root;
  }

  // ---------------------------------------------------------------------------
  // 3. PRODUCTION SELECTED COUNTER CHIP & CANDIDATE DRAWER SINGLETONS
  // ---------------------------------------------------------------------------
  function initCounterWidget() {
    const overlayRoot = getOrCreateOverlayRoot();
    if (!overlayRoot) return;

    // Ensure single Selected counter chip element
    let counterChip = document.getElementById("tai-selected-counter-chip");
    const countVal = window.__taiCandidates ? window.__taiCandidates.length : 0;

    if (!counterChip) {
      const countSpan = el("span", { id: "tai-widget-count", text: String(countVal) });
      counterChip = el("div", {
        id: "tai-selected-counter-chip",
        className: countVal > 0 ? "tai-selected-counter-chip tai-widget-badge tai-has-selections" : "tai-selected-counter-chip tai-widget-badge",
      }, ["✓ Selected: ", countSpan]);

      counterChip.addEventListener("click", (e) => {
        e.stopPropagation();
        const panel = document.getElementById("tai-widget-panel");
        if (panel) panel.classList.toggle("tai-open");
      });
    }

    // Try injecting counterChip into YouTube top filter chip bar at the far left
    const chipBar = document.querySelector("#chips, yt-chip-cloud-renderer #chips, ytd-feed-filter-chip-bar-renderer #chips, #chips-wrapper #chips");
    if (chipBar && chipBar.contains) {
      if (chipBar.firstChild !== counterChip) {
        chipBar.insertBefore(counterChip, chipBar.firstChild);
      }
    } else {
      if (!overlayRoot.contains(counterChip)) {
        overlayRoot.appendChild(counterChip);
      }
    }

    // Ensure single candidate drawer panel
    let panel = document.getElementById("tai-widget-panel");
    if (!panel) {
      const panelCountSpan = el("span", { id: "tai-panel-count", text: String(countVal) });
      const panelHeaderTitle = el("span", {}, ["Selected Candidates (", panelCountSpan, ")"]);
      const closeBtn = el("span", { id: "tai-panel-close", style: "cursor:pointer; padding: 2px 6px;", text: "✕" });
      const panelHeader = el("div", { className: "tai-panel-header" }, [panelHeaderTitle, closeBtn]);

      const emptyText = el("div", {
        style: "color: #94a3b8; font-size: 13px; text-align: center; padding: 20px 0;",
      }, ["No thumbnails selected yet.", el("br"), "Browse YouTube and click 🎯 SELECT on any video card!"]);

      const panelList = el("div", { id: "tai-panel-list", className: "tai-panel-list" }, [emptyText]);

      const processBtn = el("button", { id: "tai-btn-process", className: "tai-btn-process", text: "PROCESS SELECTED" });
      const clearBtn = el("button", { id: "tai-btn-clear", className: "tai-btn-clear", text: "CLEAR ALL" });
      const panelFooter = el("div", { className: "tai-panel-footer" }, [processBtn, clearBtn]);

      panel = el("div", { id: "tai-widget-panel" }, [panelHeader, panelList, panelFooter]);
      overlayRoot.appendChild(panel);

      closeBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        panel.classList.remove("tai-open");
      });

      clearBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        window.__taiSelectionVersion += 1;
        window.__taiSelectedVideoIds.clear();
        window.__taiCandidates = [];
        resetAllCardButtons();
        updateWidgetUI();
        console.log(`[MODULE0B][SELECTION_STATE] event=CLEAR authoritative_selected_count=0 version=${window.__taiSelectionVersion}`);
        if (typeof window.pyClearSelections === "function") {
          try {
            const res = await window.pyClearSelections();
            if (res) {
              syncFromPayloads(res, "RPC_CLEAR_RESPONSE");
            }
          } catch (err) { console.error("[TAI 0B] RPC clear error:", err); }
        }
      });

      processBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        if (window.__taiCandidates.length === 0) {
          alert("No candidates selected! Select at least one thumbnail first.");
          return;
        }

        const batchSnapshot = window.__taiCandidates.slice();
        console.log(`[TAI 0B] Submitting batch snapshot of ${batchSnapshot.length} candidates to Python...`);

        processBtn.disabled = true;
        processBtn.textContent = "PROCESSING...";

        try {
          if (typeof window.pyProcessBatch === "function") {
            const res = await window.pyProcessBatch(batchSnapshot);
            console.log("[TAI 0B] Process batch result:", res);
          }
          window.__taiSelectedVideoIds.clear();
          window.__taiCandidates = [];
          resetAllCardButtons();
          updateWidgetUI();
          panel.classList.remove("tai-open");
          alert("Selected candidates saved to creators.csv!");
        } catch (err) {
          console.error("[TAI 0B] Batch processing error:", err);
          alert("Error submitting batch: " + err);
        } finally {
          processBtn.disabled = false;
          processBtn.textContent = "PROCESS SELECTED";
        }
      });
    }

    // Clean up any stray debug elements from DOM if present
    const oldDebugPanel = document.getElementById("tai-module0b-debug-panel");
    if (oldDebugPanel && oldDebugPanel.parentElement) {
      oldDebugPanel.parentElement.removeChild(oldDebugPanel);
    }
    const oldDiagBox = document.getElementById("tai-diagnostic-box");
    if (oldDiagBox && oldDiagBox.parentElement) {
      oldDiagBox.parentElement.removeChild(oldDiagBox);
    }
  }

  function resetAllCardButtons() {
    for (const [vid, entry] of window.__taiOverlaysByVideoId.entries()) {
      if (entry.button) {
        entry.button.textContent = "🎯 SELECT";
        entry.button.classList.remove("tai-selected");
      }
    }
  }

  function updateWidgetUI() {
    const count = window.__taiCandidates ? window.__taiCandidates.length : 0;
    const counterChip = document.getElementById("tai-selected-counter-chip");
    const countElem = document.getElementById("tai-widget-count");
    const panelCountElem = document.getElementById("tai-panel-count");
    const listElem = document.getElementById("tai-panel-list");

    if (countElem) countElem.textContent = String(count);
    if (panelCountElem) panelCountElem.textContent = String(count);

    if (counterChip) {
      if (count > 0) {
        counterChip.classList.add("tai-has-selections");
      } else {
        counterChip.classList.remove("tai-has-selections");
      }
    }

    if (!listElem) return;

    while (listElem.firstChild) {
      listElem.removeChild(listElem.firstChild);
    }

    if (count === 0) {
      const emptyText = el("div", {
        style: "color: #94a3b8; font-size: 13px; text-align: center; padding: 20px 0;",
      }, ["No thumbnails selected yet.", el("br"), "Browse YouTube and click 🎯 SELECT on any video card!"]);
      listElem.appendChild(emptyText);
      return;
    }

    window.__taiCandidates.forEach((c, idx) => {
      const itemTitle = el("div", { className: "tai-panel-item-title", text: `${idx + 1}. ${c.title || "Untitled Video"}` });
      const itemChan = el("div", { className: "tai-panel-item-channel", text: `${c.channel_name || "Unknown Channel"} • ${c.video_id}` });
      const item = el("div", { className: "tai-panel-item" }, [itemTitle, itemChan]);
      listElem.appendChild(item);
    });

    if (window.__taiLastLoggedSelectedCount !== count) {
      window.__taiLastLoggedSelectedCount = count;
      console.log(`[MODULE0B][SELECTION_STATE] Authoritative Selected Count: ${count}`);
    }
  }

  // ---------------------------------------------------------------------------
  // 4. INVALID CONTAINER & METADATA EXTRACTION
  // ---------------------------------------------------------------------------
  function isInvalidCardContainer(cardElem) {
    if (!cardElem || !cardElem.ownerDocument || !cardElem.ownerDocument.body.contains(cardElem)) {
      return true;
    }
    if (window.getComputedStyle(cardElem).display === "none") {
      return true;
    }
    // Reject topbar, masthead, guide, popups, headers, comments
    const forbidden = cardElem.closest(
      "#masthead, ytd-masthead, #guide, ytd-guide-renderer, ytd-mini-guide-renderer, " +
      "#header, ytd-topbar-logo-renderer, ytd-popup-container, #comments, ytd-comments, " +
      "ytd-ad-slot-renderer, ytd-promoted-video-renderer, ytd-in-feed-ad-layout-renderer, ytd-display-ad-renderer"
    );
    if (forbidden) return true;

    return false;
  }

  function normalizeCreatorDisplayName(rawName) {
    if (!rawName) return "";
    let cleaned = String(rawName).replace(/\s+/g, " ").trim();
    // Strip YouTube collaboration attribution suffixes such as " and 2 more",
    // ", and 1 other", or " & 3 others" while preserving ordinary channel names
    // containing "and" (e.g. "Mark and Sarah").
    cleaned = cleaned
      .replace(/(?:\s*,)?\s+(?:and|&)\s+\d+\s+(?:more|others?)\b.*$/i, "")
      .replace(/\s+[•·|]\s*$/, "")
      .trim();
    return cleaned;
  }

  function channelPageIdentity(cardElem) {
    if (location.hostname !== "www.youtube.com" && location.hostname !== "youtube.com") return null;
    const match = location.pathname.match(/^\/(?:(@[^/]+)|(channel\/(UC[\w-]{22}))|((?:c|user)\/[^/]+))\/videos\/?$/);
    const browse = cardElem.closest("ytd-browse:not([hidden])");
    if (!match || !browse || !cardElem.closest("ytd-rich-grid-renderer, ytd-grid-renderer")) return null;

    const header = browse.querySelector("yt-page-header-view-model, ytd-page-header-renderer, ytd-c4-tabbed-header-renderer");
    const name = header?.querySelector("h1 yt-dynamic-text-view-model, #channel-name #text") ||
      header?.querySelector("h1, #channel-name");
    return {
      name: normalizeCreatorDisplayName(name?.textContent) || match[1] || "",
      url: `https://www.youtube.com/${match[1] || match[2] || match[4]}`,
      id: match[3] || "",
      handle: match[1] || "",
    };
  }

  function extractMetadata(cardElem) {
    if (isInvalidCardContainer(cardElem)) return null;

    const thumbAnchor = cardElem.querySelector("a#thumbnail[href*='/watch?v='], a[href*='/watch?v=']");
    if (!thumbAnchor) return null;

    const href = thumbAnchor.getAttribute("href") || "";
    const match = href.match(/[?&]v=([a-zA-Z0-9_-]{11})/);
    if (!match) return null;

    const videoId = match[1];
    const videoUrl = `https://www.youtube.com/watch?v=${videoId}`;

    // Title
    let title = "";
    const titleElem = cardElem.querySelector("#video-title, #video-title-link, .yt-lockup-metadata-view-model__title, h3, a.yt-core-attributed-string__link");
    if (titleElem) {
      title = (titleElem.textContent || titleElem.getAttribute("title") || "").trim();
    }
    if (!title && thumbAnchor.getAttribute("aria-label")) {
      title = thumbAnchor.getAttribute("aria-label").split(" by ")[0].trim();
    }
    if (!title) title = "YouTube Video " + videoId;

    // Channel name, handle & canonical ID
    let channelName = "";
    let channelUrl = "";
    let channelId = "";
    let channelHandle = "";

    const chanElem = cardElem.querySelector(
      "#channel-name a, ytd-channel-name a, #byline a, a[href*='/@'], a[href*='/channel/'], a[href*='/c/'], .ytd-channel-name a"
    );
    if (chanElem) {
      channelName = (chanElem.textContent || "").trim();
      const cHref = chanElem.getAttribute("href") || "";
      if (cHref) {
        channelUrl = cHref.startsWith("http") ? cHref : `https://www.youtube.com${cHref}`;
        if (cHref.includes("/@")) {
          const slug = cHref.split("/@")[1].split("/")[0].split("?")[0];
          if (slug) channelHandle = `@${slug}`;
        } else if (cHref.includes("/channel/")) {
          channelId = cHref.split("/channel/")[1].split("/")[0].split("?")[0];
        }
      }
    }

    if (!channelName) {
      const bylineElem = cardElem.querySelector("#text.ytd-channel-name, #byline, .ytd-channel-name, #channel-name");
      if (bylineElem) channelName = (bylineElem.textContent || "").trim();
    }

    channelName = normalizeCreatorDisplayName(channelName);
    const pageChannel = !channelUrl ? channelPageIdentity(cardElem) : null;
    if (pageChannel) {
      channelName = channelName || pageChannel.name;
      channelUrl = pageChannel.url;
      channelId = pageChannel.id;
      channelHandle = pageChannel.handle;
    }
    if (!channelName) channelName = "YouTube Creator";
    // Never substitute channel handle or display name into canonical channel_id.
    if (!channelId) channelId = "";

    // Thumbnail URL
    let thumbnailUrl = "";
    const imgElem = cardElem.querySelector("img#img, yt-img-shadow img, img");
    if (imgElem) {
      thumbnailUrl = imgElem.getAttribute("src") || imgElem.getAttribute("data-src") || "";
    }
    if (!thumbnailUrl || thumbnailUrl.startsWith("data:")) {
      thumbnailUrl = `https://img.youtube.com/vi/${videoId}/maxresdefault.jpg`;
    }

    return {
      video_id: videoId,
      video_url: videoUrl,
      title: title,
      channel_id: channelId,
      channel_handle: channelHandle || null,
      channel_name: channelName,
      channel_url: channelUrl,
      thumbnail_url: thumbnailUrl,
    };
  }

  // ---------------------------------------------------------------------------
  // 5. BUTTON CREATION & POSITIONING ENGINE
  // ---------------------------------------------------------------------------
  function createButtonElement(videoId) {
    const isSelected = window.__taiSelectedVideoIds.has(videoId);
    const btnText = isSelected ? "✓ SELECTED" : "🎯 SELECT";
    const btnClass = isSelected ? "tai-select-btn tai-selected" : "tai-select-btn";

    const btn = el("button", {
      className: btnClass,
      "data-tai-video-id": videoId,
      "data-video-id": videoId,
      type: "button",
      text: btnText
    });

    btn.addEventListener("click", async (e) => {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();

      const record = window.__taiOverlaysByVideoId.get(videoId);
      // A YouTube renderer can be recycled before the next reconciliation.
      const meta = record?.card?.isConnected && extractMetadata(record.card);
      if (!meta || meta.video_id !== videoId) {
        reconcileOverlays();
        return;
      }
      window.__taiSelectionVersion += 1;
      const isCurrentlySelected = window.__taiSelectedVideoIds.has(videoId);

      if (isCurrentlySelected) {
        window.__taiSelectedVideoIds.delete(videoId);
        window.__taiCandidates = window.__taiCandidates.filter(c => c.video_id !== videoId);

        btn.textContent = "🎯 SELECT";
        btn.classList.remove("tai-selected");

        updateWidgetUI();
        console.log(`[MODULE0B][SELECTION_STATE] event=DESELECT video_id=${videoId} visible_selected=${window.__taiCandidates.length} authoritative_selected_count=${window.__taiCandidates.length} version=${window.__taiSelectionVersion}`);

        if (typeof window.pyDeselectCandidate === "function") {
          try {
            const res = await window.pyDeselectCandidate(meta);
            if (res) {
              syncFromPayloads(res, "RPC_DESELECT_RESPONSE");
            }
          } catch (err) {
            console.error("[TAI 0B] RPC deselect error:", err);
          }
        }
      } else {
        window.__taiSelectedVideoIds.add(videoId);
        if (!window.__taiCandidates.some(c => c.video_id === videoId)) {
          window.__taiCandidates.push(meta);
        }

        btn.textContent = "✓ SELECTED";
        btn.classList.add("tai-selected");

        updateWidgetUI();
        console.log(`[MODULE0B][SELECTION_STATE] event=SELECT video_id=${videoId} visible_selected=${window.__taiCandidates.length} authoritative_selected_count=${window.__taiCandidates.length} version=${window.__taiSelectionVersion}`);

        if (typeof window.pySelectCandidate === "function") {
          try {
            const res = await window.pySelectCandidate(meta);
            if (res) {
              if (res.status === "duplicate" || res.status === "error") {
                console.warn(`[TAI 0B] Selection rejected by backend (${res.status}): ${res.message || "No reason provided"}`);
                window.__taiSelectedVideoIds.delete(videoId);
                window.__taiCandidates = window.__taiCandidates.filter(c => c.video_id !== videoId);
                btn.textContent = "🎯 SELECT";
                btn.classList.remove("tai-selected");
                updateWidgetUI();
                syncFromPayloads(res, "RPC_SELECT_REJECTED");
              } else {
                syncFromPayloads(res, "RPC_SELECT_RESPONSE");
              }
            }
          } catch (err) {
            console.error("[TAI 0B] RPC select error:", err);
            window.__taiSelectedVideoIds.delete(videoId);
            window.__taiCandidates = window.__taiCandidates.filter(c => c.video_id !== videoId);
            btn.textContent = "🎯 SELECT";
            btn.classList.remove("tai-selected");
            updateWidgetUI();
          }
        }
      }
    });

    return btn;
  }

  function hideButton(btn) {
    if (!btn) return;
    try {
      btn.classList.add("tai-hidden");
      btn.style.setProperty("display", "none", "important");
      btn.style.setProperty("visibility", "hidden", "important");
      btn.style.setProperty("opacity", "0", "important");
    } catch (e) {
      console.error("[TAI 0B] hideButton error:", e);
    }
  }

  function showButton(btn) {
    if (!btn) return;
    try {
      btn.classList.remove("tai-hidden");
      btn.style.setProperty("display", "flex", "important");
      btn.style.setProperty("visibility", "visible", "important");
      btn.style.setProperty("opacity", "1.0", "important");
    } catch (e) {
      console.error("[TAI 0B] showButton error:", e);
    }
  }

  function updateOverlayPositions() {
    const positions = new Set();
    const overlays = [...window.__taiOverlaysByVideoId.values()];
    const selected = window.__taiSelectedVideoIds;
    overlays.sort((a, b) => Number(selected.has(b.videoId)) - Number(selected.has(a.videoId)));
    for (const rec of overlays) {
      const btn = rec ? rec.button : null;
      const targetEl = rec ? rec.targetEl : null;
      const card = rec ? rec.card : null;

      if (!btn) continue;

      if (!targetEl || !document.body.contains(targetEl) || (card && !document.body.contains(card))) {
        hideButton(btn);
        continue;
      }

      const cardDisplay = card ? window.getComputedStyle(card).display : "none";
      if (cardDisplay === "none") {
        hideButton(btn);
        continue;
      }

      const rect = targetEl.getBoundingClientRect();
      const bTop = rect.top;
      const bBottom = rect.bottom !== undefined ? rect.bottom : (rect.top + rect.height);
      const bLeft = rect.left;
      const bRight = rect.right !== undefined ? rect.right : (rect.left + rect.width);
      const winH = window.innerHeight || document.documentElement.clientHeight;
      const winW = window.innerWidth || document.documentElement.clientWidth;

      const isVisible = rect.width > 0 && rect.height > 0 &&
                        bTop < winH && bBottom > 0 &&
                        bLeft < winW && bRight > 0;

      if (!isVisible) {
        hideButton(btn);
        continue;
      }

      const topPos = Math.round(bTop + 12);
      const leftPos = Math.round(bLeft + 12);
      const position = `${topPos}:${leftPos}`;
      if (positions.has(position)) {
        hideButton(btn);
        continue;
      }
      positions.add(position);
      showButton(btn);

      btn.style.setProperty("top", `${topPos}px`, "important");
      btn.style.setProperty("left", `${leftPos}px`, "important");
      btn.style.setProperty("position", "fixed", "important");
      btn.style.setProperty("transform", "none", "important");
    }
  }

  // ---------------------------------------------------------------------------
  // 6. STABLE RECONCILIATION ENGINE
  // ---------------------------------------------------------------------------
  let youtubeNavigationInProgress = false;

  function reconcileOverlays() {
    if (!document.body || youtubeNavigationInProgress) return { cardsFound: 0, controlsInjected: 0 };
    if (!window.__taiHydrated && typeof syncStateFromPython === "function") {
      syncStateFromPython();
    }

    ensureOverlayStyles();

    const overlayRoot = getOrCreateOverlayRoot();
    if (!overlayRoot) return { cardsFound: 0, controlsInjected: 0 };

    initCounterWidget();

    const cardSelectors = [
      "ytd-rich-item-renderer",
      "ytd-video-renderer",
      "ytd-grid-video-renderer",
      "ytd-compact-video-renderer",
      "ytd-playlist-video-renderer",
      "ytd-reel-item-renderer",
      "ytd-lockup-view-model",
      "yt-lockup-view-model",
    ];

    const allCards = Array.from(document.querySelectorAll(cardSelectors.join(", ")));
    const validCards = allCards.filter(c => !isInvalidCardContainer(c));

    // Extract unique video_ids from valid cards currently in DOM
    const scannedMap = new Map();
    validCards.forEach(card => {
      const meta = extractMetadata(card);
      if (!meta || !meta.video_id || !/^[A-Za-z0-9_-]{11}$/.test(meta.video_id)) return;

      if (!scannedMap.has(meta.video_id)) {
        const targetEl = card.querySelector("#thumbnail, ytd-thumbnail, .ytd-thumbnail, yt-image, #media") || card;
        // Nested renderers can describe the same thumbnail with different metadata.
        const anchor = targetEl.closest("a[href]") || targetEl.querySelector("a[href*='watch?v=']");
        const associatedVideo = anchor?.getAttribute("href")?.match(/[?&]v=([A-Za-z0-9_-]{11})/)?.[1];
        if (!associatedVideo || associatedVideo === meta.video_id) {
          scannedMap.set(meta.video_id, { card, targetEl, meta });
        }
      }
    });

    // YouTube can reuse a renderer for a different video without detaching it.
    for (const [videoId, rec] of window.__taiOverlaysByVideoId.entries()) {
      if (!scannedMap.has(videoId)) {
        rec?.button?.remove();
        window.__taiOverlaysByVideoId.delete(videoId);
      }
    }

    let selectedVisibleCount = 0;

    // Reconcile scanned cards against overlaysByVideoId map
    for (const [videoId, scanned] of scannedMap.entries()) {
      const isSelected = window.__taiSelectedVideoIds.has(videoId);
      if (isSelected) selectedVisibleCount++;

      if (window.__taiOverlaysByVideoId.has(videoId)) {
        // Update existing record's card & targetEl reference
        const rec = window.__taiOverlaysByVideoId.get(videoId);
        rec.card = scanned.card;
        rec.targetEl = scanned.targetEl;
        rec.meta = scanned.meta;

        // Ensure button element exists inside overlay root
        if (!rec.button || !document.body.contains(rec.button)) {
          rec.button = createButtonElement(videoId);
          overlayRoot.appendChild(rec.button);
        } else {
          rec.button.textContent = isSelected ? "✓ SELECTED" : "🎯 SELECT";
          if (isSelected) {
            rec.button.classList.add("tai-selected");
          } else {
            rec.button.classList.remove("tai-selected");
          }
        }
      } else {
        // Create exactly ONE button element
        let btn = overlayRoot.querySelector(`.tai-select-btn[data-tai-video-id="${CSS.escape(videoId)}"]`);
        if (!btn) {
          btn = createButtonElement(videoId);
          overlayRoot.appendChild(btn);
        } else {
          btn.textContent = isSelected ? "✓ SELECTED" : "🎯 SELECT";
          if (isSelected) {
            btn.classList.add("tai-selected");
          } else {
            btn.classList.remove("tai-selected");
          }
        }
        window.__taiOverlaysByVideoId.set(videoId, {
          videoId: videoId,
          card: scanned.card,
          targetEl: scanned.targetEl,
          button: btn,
          meta: scanned.meta,
        });
      }
    }

    // DOM Clean Up Pass: remove any duplicate buttons for the same video_id in DOM
    const domBtns = Array.from(overlayRoot.querySelectorAll(".tai-select-btn"));
    const seenVidsInDom = new Set();
    domBtns.forEach(btn => {
      const vid = btn.getAttribute("data-tai-video-id");
      if (!vid || seenVidsInDom.has(vid)) {
        if (btn.parentElement) btn.parentElement.removeChild(btn);
      } else {
        seenVidsInDom.add(vid);
      }
    });

    updateOverlayPositions();
    updateWidgetUI();

    const authCount = window.__taiCandidates ? window.__taiCandidates.length : 0;
    const currentRehydrateKey = `${validCards.length}_${selectedVisibleCount}_${authCount}`;
    if (window.__taiLastRehydrateKey !== currentRehydrateKey) {
      window.__taiLastRehydrateKey = currentRehydrateKey;
      console.log(`[MODULE0B][SELECTION_STATE] event=OVERLAY_REHYDRATE visible_cards=${validCards.length} visible_selected=${selectedVisibleCount} authoritative_selected_count=${authCount}`);
    }

    return { cardsFound: validCards.length, controlsInjected: window.__taiOverlaysByVideoId.size };
  }

  window.__taiReconcileOverlays = reconcileOverlays;
  window.__taiScanCards = reconcileOverlays;
  window.__taiHideButton = hideButton;
  window.__taiShowButton = showButton;
  window.__taiUpdateWidgetUI = updateWidgetUI;

  // ---------------------------------------------------------------------------
  // 7. EVENT OBSERVER & SCROLL DISPATCH
  // ---------------------------------------------------------------------------
  let debounceTimer = null;
  function scheduleReconciliation() {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      reconcileOverlays();
    }, 150);
  }

  const observer = new MutationObserver(() => {
    scheduleReconciliation();
  });

  function startObservation() {
    if (!document.body) return;
    ensureOverlayStyles();
    initCounterWidget();
    reconcileOverlays();

    if (!window.__taiListenersAttached) {
      window.__taiListenersAttached = true;

      observer.observe(document.body, {
        childList: true,
        subtree: true,
      });

      async function triggerNavigationSync() {
        console.log(`[MODULE0B][SELECTION_STATE] event=NAVIGATION url=${location.href} selected_count=${window.__taiCandidates ? window.__taiCandidates.length : 0}`);
        await syncStateFromPython();
        console.log(`[MODULE0B][SELECTION_STATE] event=URL_PASTE_NAVIGATION url=${location.href} selected_count=${window.__taiCandidates ? window.__taiCandidates.length : 0}`);
        setTimeout(reconcileOverlays, 300);
      }

      window.addEventListener("yt-navigate-start", () => {
        youtubeNavigationInProgress = true;
        for (const { button } of window.__taiOverlaysByVideoId.values()) button?.remove();
        window.__taiOverlaysByVideoId.clear();
      });
      window.addEventListener("yt-navigate-finish", () => {
        youtubeNavigationInProgress = false;
        triggerNavigationSync();
        scheduleReconciliation();
      });
      window.addEventListener("yt-page-data-updated", triggerNavigationSync);
      window.addEventListener("popstate", triggerNavigationSync);

      const origPushState = history.pushState;
      if (typeof origPushState === "function" && !history.__taiPatched) {
        history.pushState = function (...args) {
          const ret = origPushState.apply(this, args);
          triggerNavigationSync();
          return ret;
        };
        history.__taiPatched = true;
      }

      const origReplaceState = history.replaceState;
      if (typeof origReplaceState === "function" && !history.__taiReplacePatched) {
        history.replaceState = function (...args) {
          const ret = origReplaceState.apply(this, args);
          triggerNavigationSync();
          return ret;
        };
        history.__taiReplacePatched = true;
      }

      // SCROLLING ONLY UPDATES POSITIONS (NO BUTTON CREATION)
      window.addEventListener("scroll", () => {
        updateOverlayPositions();
      }, { passive: true });

      // RESIZE ONLY UPDATES POSITIONS
      window.addEventListener("resize", () => {
        updateOverlayPositions();
      }, { passive: true });

      setInterval(updateOverlayPositions, 200);
    }

    syncStateFromPython();
  }

  if (document.readyState === "complete" || document.readyState === "interactive") {
    startObservation();
  } else {
    document.addEventListener("DOMContentLoaded", startObservation);
  }
})();
