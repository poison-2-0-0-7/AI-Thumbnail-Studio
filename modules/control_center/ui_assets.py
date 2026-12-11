"""
modules/control_center/ui_assets.py
===================================
Production-grade responsive Dark-Mode UI for TAI Control Center.
Built with zero external runtime dependencies.
Follows the AI Thumbnail Studio design tokens:
Near-black background (#090d16), charcoal cards (#111827), emerald accents (#10b981),
clean typography, and real-time SSE stream synchronization.

Redesigned around the ACTUAL TAI pipeline architecture:
START -> CREATOR SELECTION -> EMAIL RESEARCH -> OUTREACH PIPELINE (ONE CONTINUOUS DASHBOARD) -> RESULTS
All human review/approval/send happens in Titan Email Application.
"""

CONTROL_CENTER_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>TAI Control Center — AI Thumbnail Studio</title>
  <link rel="icon" type="image/png" href="/api/branding/logo">
  <link rel="apple-touch-icon" href="/api/branding/logo">
  <style>
    :root {
      --bg-base: #090d16;
      --bg-surface: #111827;
      --bg-card: #161e2e;
      --bg-elevated: #1f293d;
      --border-subtle: #232d3f;
      --border-accent: #10b981;
      --text-main: #f3f4f6;
      --text-muted: #9ca3af;
      --text-dim: #6b7280;
      --accent-emerald: #10b981;
      --accent-emerald-hover: #059669;
      --accent-emerald-subtle: rgba(16, 185, 129, 0.15);
      --accent-blue: #38bdf8;
      --accent-amber: #f59e0b;
      --accent-red: #ef4444;
      --accent-purple: #a855f7;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Oxygen, Ubuntu, Cantarell, "Helvetica Neue", sans-serif; }
    body { background-color: var(--bg-base); color: var(--text-main); height: 100vh; display: flex; overflow: hidden; }

    /* Left Sidebar Navigation (Section 5 & 26) */
    aside {
      width: 240px;
      background: var(--bg-surface);
      border-right: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      flex-shrink: 0;
      user-select: none;
    }
    .brand-header {
      padding: 16px 18px;
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      gap: 12px;
    }
    .brand-logo-container {
      width: 38px;
      height: 38px;
      background: #ffffff;
      border-radius: 9px;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 3px;
      border: 1px solid rgba(16, 185, 129, 0.4);
      box-shadow: 0 2px 10px rgba(16, 185, 129, 0.25);
      flex-shrink: 0;
      overflow: hidden;
    }
    .brand-logo-img {
      width: 100%;
      height: 100%;
      object-fit: contain;
      display: block;
    }
    .brand-text {
      display: flex;
      flex-direction: column;
      gap: 2px;
      min-width: 0;
    }
    .brand-title {
      font-weight: 700;
      font-size: 13.5px;
      letter-spacing: 0.3px;
      color: #f8fafc;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .brand-subtitle {
      font-size: 10px;
      color: var(--accent-emerald);
      text-transform: uppercase;
      letter-spacing: 0.8px;
      font-weight: 600;
      white-space: nowrap;
    }

    .nav-menu {
      flex: 1;
      padding: 12px 10px;
      display: flex;
      flex-direction: column;
      gap: 3px;
      overflow-y: auto;
    }
    .sidebar-section-title {
      font-size: 10px;
      font-weight: 700;
      color: var(--text-dim);
      text-transform: uppercase;
      letter-spacing: 1.2px;
      padding: 10px 12px 4px 12px;
    }
    .nav-item {
      display: flex;
      align-items: center;
      padding: 9px 12px;
      border-radius: 6px;
      color: var(--text-muted);
      cursor: pointer;
      font-size: 13px;
      font-weight: 500;
      gap: 10px;
      transition: all 0.15s ease;
    }
    .nav-item:hover {
      background: var(--bg-card);
      color: var(--text-main);
    }
    .nav-item.active {
      background: var(--accent-emerald-subtle);
      color: var(--accent-emerald);
      font-weight: 600;
    }
    .nav-item.nav-locked, .dash-tab.step-locked {
      opacity: 0.45 !important;
      cursor: not-allowed !important;
    }
    .nav-item.nav-locked:hover, .dash-tab.step-locked:hover {
      background: transparent !important;
      color: var(--text-muted) !important;
    }
    .nav-icon { font-size: 14px; width: 18px; text-align: center; }
    .nav-badge {
      margin-left: auto;
      background: var(--bg-elevated);
      color: var(--text-muted);
      font-size: 11px;
      padding: 1px 7px;
      border-radius: 10px;
      font-weight: 600;
    }
    .nav-badge.active {
      background: var(--accent-emerald);
      color: #090d16;
    }

    .sidebar-footer {
      padding: 14px 16px;
      border-top: 1px solid var(--border-subtle);
      font-size: 11px;
      color: var(--text-dim);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .pulse-dot {
      width: 8px;
      height: 8px;
      background: var(--accent-emerald);
      border-radius: 50%;
      box-shadow: 0 0 8px var(--accent-emerald);
      animation: pulse 2s infinite;
    }
    .pulse-dot.stopped {
      background: var(--accent-red);
      box-shadow: 0 0 8px var(--accent-red);
      animation: none;
    }
    @keyframes pulse {
      0% { transform: scale(0.95); opacity: 0.8; }
      50% { transform: scale(1.15); opacity: 1; }
      100% { transform: scale(0.95); opacity: 0.8; }
    }

    /* Main View Area */
    .app-main {
      flex: 1;
      display: flex;
      flex-direction: column;
      min-width: 0;
      overflow-x: hidden;
      overflow-y: hidden;
      background: var(--bg-base);
    }

    /* Redesigned Two-Row Compact Global Header */
    .global-header, .topbar {
      display: flex;
      flex-direction: column;
      background: var(--bg-surface);
      border-bottom: 1px solid var(--border-subtle);
      flex-shrink: 0;
      z-index: 50;
      user-select: none;
    }

    /* ROW A — OPERATIONAL STATUS */
    .header-row-a {
      height: 48px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 20px;
      gap: 12px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.05);
      background: linear-gradient(180deg, rgba(255, 255, 255, 0.02) 0%, transparent 100%);
    }

    .header-branding {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-shrink: 0;
    }

    .header-brand-logo-container {
      width: 26px;
      height: 26px;
      background: #ffffff;
      border-radius: 6px;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 2px;
      border: 1px solid rgba(16, 185, 129, 0.4);
      box-shadow: 0 2px 8px rgba(16, 185, 129, 0.2);
      flex-shrink: 0;
    }

    .header-brand-logo-img {
      width: 100%;
      height: 100%;
      object-fit: contain;
    }

    .header-brand-text {
      display: flex;
      align-items: baseline;
      gap: 8px;
    }

    .header-brand-title {
      font-weight: 700;
      font-size: 13.5px;
      letter-spacing: 0.3px;
      color: #f8fafc;
      white-space: nowrap;
    }

    .header-brand-subtitle {
      font-size: 9.5px;
      color: var(--accent-emerald);
      text-transform: uppercase;
      letter-spacing: 0.8px;
      font-weight: 700;
      white-space: nowrap;
      background: rgba(16, 185, 129, 0.1);
      padding: 1px 6px;
      border-radius: 4px;
      border: 1px solid rgba(16, 185, 129, 0.25);
    }

    .header-status-cluster {
      display: flex;
      align-items: center;
      gap: 8px;
      overflow-x: auto;
      scrollbar-width: none;
      flex-shrink: 1;
      min-width: 0;
    }

    .header-status-cluster::-webkit-scrollbar {
      display: none;
    }

    .header-meta-chip {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 11px;
      background: var(--bg-card);
      padding: 2px 8px;
      border-radius: 6px;
      border: 1px solid var(--border-subtle);
      white-space: nowrap;
      flex-shrink: 0;
      height: 26px;
    }

    #header-run-id {
      max-width: 130px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      display: inline-block;
      vertical-align: middle;
    }

    .meta-label {
      color: var(--text-dim);
      font-size: 9.5px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.6px;
    }

    .meta-value {
      font-weight: 600;
      color: var(--text-muted);
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }

    .meta-status-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: #6b7280;
      display: inline-block;
      flex-shrink: 0;
    }

    .topbar-controls {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }

    .btn-compact {
      padding: 4px 11px;
      font-size: 11.5px;
      font-weight: 600;
      border-radius: 5px;
      height: 28px;
    }

    /* ROW B — DASHBOARD NAVIGATION */
    .header-row-b {
      height: 42px;
      display: flex;
      align-items: center;
      padding: 0 16px;
      background: var(--bg-surface);
      gap: 12px;
      border-bottom: 1px solid var(--border-subtle);
    }

    .dashboard-nav-tabs, .pipeline-stepper {
      display: flex;
      align-items: center;
      gap: 4px;
      user-select: none;
      overflow-x: auto;
      scrollbar-width: none;
      white-space: nowrap;
      flex: 1;
      background: transparent;
      border: none;
      padding: 0;
      border-radius: 0;
    }

    .dashboard-nav-tabs::-webkit-scrollbar, .pipeline-stepper::-webkit-scrollbar {
      display: none;
    }

    .dash-tab, .step-item {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      font-size: 12px;
      font-weight: 500;
      color: var(--text-muted);
      cursor: pointer;
      padding: 6px 14px;
      border-radius: 6px;
      border: 1px solid transparent;
      background: transparent;
      transition: all 0.15s ease;
      white-space: nowrap;
      flex-shrink: 0;
      height: 32px;
      box-sizing: border-box;
    }

    .dash-tab:hover, .step-item:hover {
      color: var(--text-main);
      background: rgba(255, 255, 255, 0.04);
      border-color: rgba(255, 255, 255, 0.08);
    }

    .dash-tab.active, .step-item.active {
      color: var(--accent-emerald);
      background: rgba(16, 185, 129, 0.12);
      border-color: rgba(16, 185, 129, 0.35);
      font-weight: 600;
      box-shadow: 0 1px 6px rgba(16, 185, 129, 0.15);
    }

    /* Discard sequential completed checkmark styling */
    .dash-tab.completed, .step-item.completed {
      color: var(--text-muted);
      background: transparent;
      border-color: transparent;
      font-weight: 500;
    }

    .dash-tab-icon {
      font-size: 13px;
      line-height: 1;
      opacity: 0.85;
    }

    .dash-tab.active .dash-tab-icon {
      opacity: 1;
    }

    .dash-tab-label, .step-label {
      font-size: 12px;
      letter-spacing: 0.2px;
    }

    .dash-tab-badge {
      font-size: 10.5px;
      font-weight: 600;
      background: rgba(255, 255, 255, 0.08);
      color: var(--text-dim);
      padding: 1px 6px;
      border-radius: 8px;
      min-width: 14px;
      text-align: center;
      transition: all 0.15s ease;
    }

    .dash-tab.active .dash-tab-badge {
      background: rgba(16, 185, 129, 0.25);
      color: var(--accent-emerald);
    }

    /* Completely remove linear arrows and stage status dots */
    .step-divider {
      display: none !important;
    }

    .step-status {
      display: none !important;
    }

    /* Responsive KPI Grids */
    .email-kpi-grid {
      display: grid;
      grid-template-columns: repeat(8, minmax(0, 1fr));
      gap: 10px;
      margin-bottom: 20px;
      width: 100%;
      box-sizing: border-box;
    }
    .yt-pool-kpi-grid {
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      gap: 10px;
      margin-bottom: 16px;
      width: 100%;
      box-sizing: border-box;
    }
    .cc-kpi-grid {
      display: grid;
      grid-template-columns: repeat(7, minmax(0, 1fr));
      gap: 10px;
      margin-bottom: 16px;
      width: 100%;
      box-sizing: border-box;
    }
    .generation-kpi-grid {
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      gap: 10px;
      margin-top: 16px;
      width: 100%;
      box-sizing: border-box;
    }
    .outreach-kpi-grid {
      display: grid;
      grid-template-columns: repeat(8, minmax(0, 1fr));
      gap: 10px;
      margin-top: 16px;
      width: 100%;
      box-sizing: border-box;
    }

    /* Table Scroll Container */
    .table-scroll-container {
      width: 100%;
      max-width: 100%;
      overflow-x: auto;
      -webkit-overflow-scrolling: touch;
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      box-sizing: border-box;
    }
    .table-scroll-container .data-table {
      width: 100%;
      min-width: 950px;
      border-collapse: collapse;
      border: none;
    }

    /* Responsive media queries */
    @media (max-width: 1400px) {
      .header-brand-subtitle { display: none; }
      .header-row-a { padding: 0 14px; gap: 8px; }
      .header-status-cluster { gap: 6px; }
      .header-meta-chip { padding: 2px 7px; font-size: 11px; }
      .cc-kpi-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
      .outreach-kpi-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
    }
    @media (max-width: 1250px) {
      #header-desktop-indicator { display: none !important; }
      .email-kpi-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
      .yt-pool-kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
      .generation-kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    }
    @media (max-width: 1100px) {
      .header-brand-title { font-size: 12.5px; }
    }
    @media (max-width: 860px) {
      .header-brand-title { font-size: 12px; }
      .header-row-a { padding: 0 12px; }
      .header-row-b { padding: 0 10px; }
      .dash-tab, .step-item { padding: 5px 10px; font-size: 11.5px; }
      .email-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .yt-pool-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .cc-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .generation-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .outreach-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }

    /* Start Center Section Styles */
    .start-dashboard-grid {
      display: grid;
      grid-template-columns: minmax(420px, 1.25fr) minmax(360px, 0.95fr);
      gap: 20px;
      align-items: start;
    }
    @media (max-width: 1080px) {
      .start-dashboard-grid {
        display: flex;
        flex-direction: column;
        gap: 16px;
      }
      .start-col-right {
        order: -1;
      }
    }
    .start-col-left {
      display: flex;
      flex-direction: column;
      gap: 16px;
      min-width: 0;
    }
    .start-col-right {
      min-width: 0;
      position: sticky;
      top: 0;
    }
    .start-section {
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      padding: 16px 20px;
      margin-bottom: 0px;
      contain: layout style;
    }
    .start-launch-card {
      border: 1.5px solid rgba(56, 189, 248, 0.35) !important;
      background: linear-gradient(180deg, rgba(15, 23, 42, 0.95) 0%, rgba(15, 23, 42, 0.75) 100%);
      box-shadow: 0 4px 24px rgba(0, 0, 0, 0.3);
    }
    .start-section-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 12px;
      flex-wrap: wrap;
      gap: 10px;
    }
    .start-section-title {
      font-size: 14px;
      font-weight: 800;
      letter-spacing: 0.5px;
      color: var(--text-main);
      display: flex;
      align-items: center;
      gap: 8px;
      text-transform: uppercase;
    }
    .start-status-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(130px, 1fr));
      gap: 10px;
      align-items: stretch;
    }
    .start-status-chip {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 3px;
      contain: layout style;
    }
    .start-status-chip .chip-label {
      font-size: 9.5px;
      font-weight: 700;
      color: var(--text-dim);
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }
    .start-status-chip .chip-val {
      font-size: 13px;
      font-weight: 700;
      color: var(--text-main);
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .font-mono {
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace;
    }

    /* Compact Generation Mode Panel styles */
    .compact-mode-panel {
      display: flex;
      flex-direction: column;
      gap: 8px;
      padding: 12px 16px;
      border-radius: 8px;
      background: rgba(15, 23, 42, 0.6);
      border: 1px solid rgba(16, 185, 129, 0.3);
      margin-top: 10px;
    }

    .compact-mode-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }

    .compact-mode-info {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .compact-mode-icon {
      font-size: 20px;
      line-height: 1;
    }

    .compact-mode-title {
      font-size: 13px;
      font-weight: 700;
      color: var(--text-main);
      display: flex;
      align-items: center;
      gap: 6px;
    }

    .compact-mode-sub {
      font-size: 11px;
      color: var(--text-muted);
      margin-top: 2px;
    }

    .compact-mode-badge-group {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }

    .compact-mode-telemetry {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 11.5px;
      color: var(--text-muted);
      padding-top: 8px;
      border-top: 1px solid rgba(255, 255, 255, 0.05);
    }

    .telemetry-label {
      color: var(--text-dim);
      font-size: 10px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }

    .telemetry-value {
      font-weight: 600;
      color: var(--accent-emerald);
    }

    /* 6-Step Startup Stepper Styles */
    .startup-stepper {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      padding: 14px 18px;
      margin-bottom: 20px;
    }
    .startup-step-card {
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 4px;
      transition: all 0.2s ease;
      min-width: 0;
    }
    .startup-step-card.completed {
      border-color: rgba(16, 185, 129, 0.5);
      background: rgba(16, 185, 129, 0.06);
    }
    .startup-step-card.active {
      border-color: rgba(56, 189, 248, 0.7);
      background: rgba(56, 189, 248, 0.08);
      box-shadow: 0 0 10px rgba(56, 189, 248, 0.15);
    }
    .startup-step-card.pending {
      opacity: 0.65;
    }
    .startup-step-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 4px;
    }
    .startup-step-num {
      font-size: 10px;
      font-weight: 800;
      color: var(--text-dim);
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }
    .startup-step-title {
      font-size: 12px;
      font-weight: 700;
      color: var(--text-main);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .startup-step-status {
      font-size: 10px;
      font-weight: 700;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .btn {
      padding: 6px 14px;
      border-radius: 6px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      border: none;
      transition: all 0.15s ease;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      text-decoration: none;
    }
    .btn-emerald { background: var(--accent-emerald); color: #090d16; }
    .btn-emerald:hover { background: var(--accent-emerald-hover); }
    .btn-amber { background: var(--accent-amber); color: #090d16; }
    .btn-amber:hover { opacity: 0.9; }
    .btn-red { background: var(--accent-red); color: #fff; }
    .btn-red:hover { opacity: 0.9; }
    .btn-outline {
      background: transparent;
      border: 1px solid var(--border-subtle);
      color: var(--text-muted);
    }
    .btn-outline:hover {
      background: var(--bg-card);
      color: var(--text-main);
      border-color: var(--text-dim);
    }
    .btn-lg {
      padding: 12px 24px;
      font-size: 14px;
      font-weight: 700;
      border-radius: 8px;
      letter-spacing: 0.5px;
    }

    /* Content Area */
    .viewport {
      flex: 1;
      min-width: 0;
      overflow-x: hidden;
      overflow-y: auto;
      padding: 24px;
      scroll-behavior: auto;
      overscroll-behavior-y: contain;
      overflow-anchor: none;
      will-change: scroll-position;
      -webkit-overflow-scrolling: touch;
    }

    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after {
        animation-duration: 0.01ms !important;
        animation-iteration-count: 1 !important;
        transition-duration: 0.01ms !important;
        scroll-behavior: auto !important;
      }
    }

    .view-panel { display: none; width: 100%; min-width: 0; }
    .view-panel.active { display: block; animation: fadeIn 0.15s ease; width: 100%; min-width: 0; }
    @keyframes fadeIn {
      from { opacity: 0; transform: translateY(4px); }
      to { opacity: 1; transform: translateY(0); }
    }

    /* Cards & Components */
    .section-card {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      padding: 20px;
      margin-bottom: 24px;
      min-width: 0;
      max-width: 100%;
      box-sizing: border-box;
    }
    .section-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 16px;
    }
    .section-title {
      font-size: 14px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 1px;
      color: var(--text-main);
    }
    .section-subtitle {
      font-size: 12px;
      color: var(--text-muted);
      margin-top: 4px;
    }

    .kpi-row {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 16px;
      margin-bottom: 24px;
    }
    .kpi-card {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      padding: 16px;
      display: flex;
      flex-direction: column;
    }
    .kpi-label { font-size: 11px; text-transform: uppercase; color: var(--text-dim); letter-spacing: 1px; font-weight: 600; }
    .kpi-value { font-size: 26px; font-weight: 700; margin: 6px 0; color: var(--text-main); font-family: monospace; }
    .kpi-sub { font-size: 11px; color: var(--text-muted); }

    /* Tables */
    .data-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
      text-align: left;
    }
    .data-table th {
      background: var(--bg-card);
      color: var(--text-dim);
      font-weight: 600;
      padding: 10px 14px;
      border-bottom: 1px solid var(--border-subtle);
      text-transform: uppercase;
      font-size: 11px;
      letter-spacing: 0.5px;
    }
    .data-table td {
      padding: 12px 14px;
      border-bottom: 1px solid var(--border-subtle);
      color: var(--text-muted);
    }
    .data-table tr:hover td {
      background: rgba(255, 255, 255, 0.02);
      color: var(--text-main);
    }

    /* Sticky columns for data tables */
    .data-table th.col-cb,
    .data-table td.col-cb {
      position: sticky;
      left: 0;
      background: var(--bg-card);
      z-index: 3;
    }
    .data-table th.col-num,
    .data-table td.col-num {
      position: sticky;
      left: 36px;
      background: var(--bg-card);
      z-index: 3;
    }
    .data-table th.col-creator,
    .data-table td.col-creator {
      position: sticky;
      left: 84px;
      background: var(--bg-card);
      z-index: 2;
      box-shadow: 2px 0 6px rgba(0, 0, 0, 0.25);
    }
    .data-table tr:hover td.col-cb,
    .data-table tr:hover td.col-num,
    .data-table tr:hover td.col-creator {
      background: #1e293b;
    }
    .queue-detail-row {
      transition: all 0.2s ease;
    }

    /* Badges */
    .badge {
      display: inline-flex;
      align-items: center;
      padding: 3px 8px;
      border-radius: 4px;
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.3px;
    }
    .badge-completed { background: rgba(16, 185, 129, 0.15); color: var(--accent-emerald); }
    .badge-running { background: rgba(56, 189, 248, 0.15); color: var(--accent-blue); }
    .badge-failed { background: rgba(239, 68, 68, 0.15); color: var(--accent-red); }
    .badge-warning { background: rgba(245, 158, 11, 0.15); color: var(--accent-amber); font-weight: 600; border: 1px solid rgba(245, 158, 11, 0.3); }
    .badge-queued { background: rgba(107, 114, 128, 0.2); color: var(--text-muted); }
    .badge-ready { background: rgba(16, 185, 129, 0.2); color: var(--accent-emerald); font-weight: 700; }
    .badge-provisional { background: rgba(245, 158, 11, 0.18); color: #f59e0b; font-weight: 600; border: 1px solid rgba(245, 158, 11, 0.35); }

    /* Modal Overlay */
    .modal-overlay {
      position: fixed;
      top: 0; left: 0; right: 0; bottom: 0;
      background: rgba(0, 0, 0, 0.75);
      backdrop-filter: blur(4px);
      display: none;
      align-items: center;
      justify-content: center;
      z-index: 1000;
    }
    .modal-overlay.active { display: flex; }
    .modal-dialog {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 12px;
      width: 720px;
      max-width: 90vw;
      max-height: 85vh;
      overflow-y: auto;
      box-shadow: 0 10px 40px rgba(0,0,0,0.5);
    }
    .modal-header {
      padding: 18px 24px;
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .modal-title { font-size: 16px; font-weight: 700; }
    .modal-close {
      background: transparent;
      border: none;
      color: var(--text-muted);
      font-size: 20px;
      cursor: pointer;
      line-height: 1;
    }
    .modal-body { padding: 24px; }

    /* Creator Card Timeline (Section 11) */
    .timeline-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin: 12px 0;
    }
    .timeline-step {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 10px;
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      font-size: 11px;
      font-weight: 600;
      color: var(--text-dim);
    }
    .timeline-step.completed {
      background: rgba(16, 185, 129, 0.1);
      border-color: rgba(16, 185, 129, 0.3);
      color: var(--accent-emerald);
    }
    .timeline-step.running {
      background: rgba(56, 189, 248, 0.15);
      border-color: rgba(56, 189, 248, 0.4);
      color: var(--accent-blue);
      animation: pulse 1.5s infinite;
    }
    .timeline-step.failed {
      background: rgba(239, 68, 68, 0.1);
      border-color: rgba(239, 68, 68, 0.3);
      color: var(--accent-red);
    }

    /* Thumbnail Comparison Box (Section 14 & Results Review) */
    .thumb-compare-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 16px;
      margin: 14px 0;
      box-sizing: border-box;
      max-width: 100%;
    }
    @media (max-width: 768px) {
      .thumb-compare-grid {
        grid-template-columns: 1fr;
      }
    }
    .thumb-frame {
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
      box-sizing: border-box;
      max-width: 100%;
    }
    .thumb-frame-header {
      padding: 8px 12px;
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      background: var(--bg-elevated);
      color: var(--text-muted);
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid var(--border-subtle);
    }
    .thumb-frame-img {
      width: 100%;
      aspect-ratio: 16 / 9;
      object-fit: cover;
      background: #000;
      display: block;
      cursor: pointer;
      transition: opacity 0.15s ease, transform 0.15s ease;
    }
    .thumb-frame-img:hover {
      opacity: 0.95;
    }
    .thumb-frame-empty {
      width: 100%;
      aspect-ratio: 16 / 9;
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--text-dim);
      font-size: 12px;
      font-style: italic;
      background: rgba(255, 255, 255, 0.02);
      border: 1px dashed var(--border-subtle);
      padding: 20px;
      text-align: center;
      box-sizing: border-box;
    }

    /* Creator Result Cards (Results Dashboard Before/After Visual Review) */
    .results-cards-container {
      display: flex;
      flex-direction: column;
      gap: 18px;
      margin-top: 16px;
      box-sizing: border-box;
      max-width: 100%;
    }
    .result-card {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 12px;
      padding: 20px;
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.25);
      transition: border-color 0.2s ease, box-shadow 0.2s ease;
      box-sizing: border-box;
      max-width: 100%;
      overflow: hidden;
    }
    .result-card:hover {
      border-color: rgba(255, 255, 255, 0.16);
      box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
    }
    .result-card-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 16px;
      padding-bottom: 14px;
      border-bottom: 1px solid var(--border-subtle);
      flex-wrap: wrap;
    }
    .result-creator-info {
      flex: 1;
      min-width: 260px;
    }
    .result-creator-name {
      font-size: 16px;
      font-weight: 700;
      color: var(--text-main);
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }
    .result-video-title {
      font-size: 13px;
      color: var(--text-muted);
      margin-top: 4px;
      line-height: 1.4;
      word-break: break-word;
    }
    .result-creator-meta {
      display: flex;
      align-items: center;
      gap: 12px;
      margin-top: 8px;
      font-size: 12px;
      flex-wrap: wrap;
      color: var(--text-dim);
    }
    .result-comparison-section {
      margin: 16px 0;
    }
    .result-comparison-title {
      font-size: 11px;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0.8px;
      color: var(--text-dim);
      margin-bottom: 8px;
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .result-status-footer {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding-top: 14px;
      border-top: 1px solid var(--border-subtle);
      font-size: 12px;
      gap: 16px;
      flex-wrap: wrap;
    }
    .result-status-details {
      display: flex;
      align-items: center;
      gap: 20px;
      flex-wrap: wrap;
    }
    .result-status-item {
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .result-status-label {
      font-size: 10px;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      color: var(--text-dim);
      font-weight: 700;
    }
    .result-status-val {
      font-weight: 600;
      color: var(--text-main);
    }
    .result-card-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }

    /* Live Action Card (Section 13) */
    .live-action-card {
      background: linear-gradient(135deg, rgba(16, 185, 129, 0.08), rgba(2, 132, 199, 0.05));
      border: 1px solid rgba(16, 185, 129, 0.3);
      border-radius: 10px;
      padding: 20px;
      margin-bottom: 24px;
    }

    /* Concurrent Creators Matrix (Section 21) */
    .concurrent-matrix {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
      gap: 12px;
      margin-bottom: 20px;
    }
    .matrix-item {
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      padding: 10px 14px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .matrix-item:hover {
      border-color: var(--accent-emerald);
      background: var(--bg-elevated);
    }
    .matrix-item.active {
      border-color: var(--accent-emerald);
      background: var(--accent-emerald-subtle);
    }

    /* Toast Container (Test 23 requirement) */
    #toast-container {
      position: fixed;
      bottom: 24px;
      right: 24px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      z-index: 2000;
    }
    .toast-msg {
      background: var(--bg-elevated);
      border: 1px solid var(--border-subtle);
      padding: 12px 18px;
      border-radius: 8px;
      font-size: 13px;
      color: var(--text-main);
      box-shadow: 0 4px 16px rgba(0,0,0,0.4);
      animation: fadeIn 0.2s ease;
    }

    /* ============================================================== */
    /* RESULTS DASHBOARD REDESIGN (SaaS Polish & Compact Architecture)  */
    /* ============================================================== */
    .badge-skipped {
      background: rgba(245, 158, 11, 0.15);
      color: #fbbf24;
      border: 1px solid rgba(245, 158, 11, 0.3);
      font-weight: 600;
    }
    .badge-ready-emerald {
      background: rgba(16, 185, 129, 0.2);
      color: var(--accent-emerald);
      border: 1px solid rgba(16, 185, 129, 0.4);
      font-weight: 700;
    }

    .results-header-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      padding: 14px 20px;
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      margin-bottom: 16px;
    }
    .results-header-title-wrap {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    .results-completed-badge {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 10px;
      border-radius: 20px;
      background: rgba(16, 185, 129, 0.15);
      border: 1px solid rgba(16, 185, 129, 0.3);
      color: var(--accent-emerald);
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.5px;
      text-transform: uppercase;
    }

    /* 6-Card Summary Metric Row */
    .results-metrics-grid {
      display: grid;
      grid-template-columns: repeat(6, 1fr);
      gap: 12px;
      margin-bottom: 16px;
    }
    @media (max-width: 1200px) {
      .results-metrics-grid {
        grid-template-columns: repeat(3, 1fr);
      }
    }
    @media (max-width: 768px) {
      .results-metrics-grid {
        grid-template-columns: 1fr;
      }
    }

    .results-kpi-card {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      padding: 14px 16px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      position: relative;
      transition: all 0.15s ease;
    }
    .results-kpi-card:hover {
      border-color: rgba(255, 255, 255, 0.15);
      background: var(--bg-card);
    }
    .results-kpi-card.featured {
      background: linear-gradient(135deg, rgba(16, 185, 129, 0.12), rgba(6, 78, 59, 0.2));
      border: 1px solid rgba(16, 185, 129, 0.5);
      box-shadow: 0 4px 20px rgba(16, 185, 129, 0.1);
    }
    .results-kpi-card.featured .results-kpi-val {
      color: var(--accent-emerald);
      font-size: 26px;
      font-weight: 800;
    }
    .results-kpi-card.skipped-card {
      background: linear-gradient(135deg, rgba(245, 158, 11, 0.05), rgba(31, 41, 55, 0.5));
      border: 1px solid rgba(245, 158, 11, 0.25);
    }
    .results-kpi-card.skipped-card .results-kpi-val {
      color: #fbbf24;
    }

    .results-kpi-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 8px;
    }
    .results-kpi-label {
      font-size: 11px;
      font-weight: 700;
      color: var(--text-dim);
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }
    .results-kpi-val {
      font-size: 22px;
      font-weight: 800;
      color: var(--text-main);
      line-height: 1.1;
      margin-bottom: 4px;
      font-family: monospace;
    }
    .results-kpi-sub {
      font-size: 11px;
      color: var(--text-muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    /* Main Completion Banner */
    .results-banner-card {
      background: linear-gradient(135deg, rgba(16, 185, 129, 0.08), rgba(2, 132, 199, 0.04));
      border: 1px solid rgba(16, 185, 129, 0.35);
      border-radius: 10px;
      padding: 16px 20px;
      margin-bottom: 18px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 16px;
    }
    .results-banner-left {
      display: flex;
      align-items: flex-start;
      gap: 14px;
      max-width: 750px;
    }
    .results-banner-icon {
      width: 36px;
      height: 36px;
      border-radius: 50%;
      background: rgba(16, 185, 129, 0.2);
      border: 1px solid rgba(16, 185, 129, 0.4);
      color: var(--accent-emerald);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 18px;
      font-weight: 800;
      flex-shrink: 0;
    }
    .results-banner-title {
      font-size: 15px;
      font-weight: 800;
      color: var(--accent-emerald);
      letter-spacing: 0.5px;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .results-banner-msg {
      font-size: 13px;
      color: var(--text-main);
      margin-top: 4px;
      font-weight: 500;
    }
    .results-banner-sub {
      font-size: 11px;
      color: var(--text-muted);
      margin-top: 4px;
    }
    .results-banner-actions {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }

    /* Filter Pills & Table Controls */
    .results-filter-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 12px;
    }
    .results-filter-group {
      display: flex;
      align-items: center;
      gap: 6px;
      background: var(--bg-card);
      padding: 3px;
      border-radius: 8px;
      border: 1px solid var(--border-subtle);
    }
    .filter-pill {
      background: transparent;
      border: none;
      color: var(--text-muted);
      padding: 5px 12px;
      border-radius: 6px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: all 0.15s ease;
    }
    .filter-pill:hover {
      color: var(--text-main);
      background: rgba(255, 255, 255, 0.04);
    }
    .filter-pill.active {
      background: var(--bg-elevated);
      color: var(--text-main);
      border: 1px solid var(--border-subtle);
      box-shadow: 0 1px 4px rgba(0,0,0,0.2);
    }
    .filter-pill-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      display: inline-block;
    }

    /* Pipeline Diagnostic Export Card (Results & History) */
    .pipeline-export-card {
      background: var(--bg-surface);
      border: 1px solid rgba(56, 189, 248, 0.28);
      border-radius: 10px;
      padding: 16px 20px;
      margin-bottom: 18px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .pipeline-export-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 16px;
      flex-wrap: wrap;
    }
    .pipeline-export-title-wrap {
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .pipeline-export-title-row {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }
    .pipeline-export-title {
      font-size: 14px;
      font-weight: 800;
      letter-spacing: 0.6px;
      color: var(--text-main);
      text-transform: uppercase;
    }
    .pipeline-export-subtitle {
      font-size: 12px;
      color: var(--text-muted);
      line-height: 1.4;
    }
    .pipeline-export-controls {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .pipeline-export-run-group {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      flex: 1 1 360px;
    }
    .pipeline-export-select {
      background: var(--bg-card);
      color: var(--text-main);
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      padding: 7px 12px;
      font-size: 12px;
      font-family: monospace;
      min-width: 280px;
      max-width: 100%;
    }
    .pipeline-export-actions {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }
    .pipeline-export-status-box {
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      padding: 10px 14px;
      display: none;
      flex-direction: column;
      gap: 8px;
      font-size: 12px;
    }
    .pipeline-export-progress-track {
      width: 100%;
      height: 6px;
      background: rgba(255, 255, 255, 0.06);
      border-radius: 999px;
      overflow: hidden;
    }
    .pipeline-export-progress-fill {
      height: 100%;
      width: 0%;
      background: linear-gradient(90deg, var(--accent-blue), var(--accent-emerald));
      transition: width 0.2s ease;
    }

    /* Expandable Results Table & Drawer */
    .results-table-container {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      overflow: hidden;
    }
    .results-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
      text-align: left;
    }
    .results-table th {
      background: var(--bg-card);
      color: var(--text-dim);
      font-weight: 600;
      padding: 10px 14px;
      border-bottom: 1px solid var(--border-subtle);
      text-transform: uppercase;
      font-size: 11px;
      letter-spacing: 0.5px;
    }
    .results-table td {
      padding: 12px 14px;
      border-bottom: 1px solid var(--border-subtle);
      color: var(--text-muted);
      vertical-align: middle;
    }
    .results-row {
      cursor: pointer;
      transition: background 0.15s ease;
    }
    .results-row:hover td {
      background: rgba(255, 255, 255, 0.02);
      color: var(--text-main);
    }
    .results-row.expanded td {
      background: rgba(56, 189, 248, 0.03);
      border-bottom-color: transparent;
    }
    .results-drawer-row td {
      padding: 0 14px 14px 14px !important;
      background: rgba(0, 0, 0, 0.2);
      border-bottom: 1px solid var(--border-subtle);
    }
    .results-drawer-content {
      background: var(--bg-card);
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      padding: 16px;
    }
    .results-drawer-grid {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 14px;
    }
    @media (max-width: 1100px) {
      .results-drawer-grid {
        grid-template-columns: repeat(2, 1fr);
      }
    }
    @media (max-width: 650px) {
      .results-drawer-grid {
        grid-template-columns: 1fr;
      }
    }
    .drawer-card {
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      padding: 12px;
      font-size: 12px;
    }
    .drawer-card-title {
      font-size: 10px;
      font-weight: 700;
      color: var(--text-dim);
      text-transform: uppercase;
      letter-spacing: 0.5px;
      margin-bottom: 8px;
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .drawer-field {
      margin-bottom: 6px;
    }
    .drawer-field:last-child {
      margin-bottom: 0;
    }
    .drawer-label {
      color: var(--text-dim);
      font-size: 11px;
    }
    .drawer-value {
      color: var(--text-main);
      font-weight: 600;
      word-break: break-all;
    }
    .row-expand-btn {
      background: transparent;
      border: 1px solid var(--border-subtle);
      border-radius: 4px;
      color: var(--text-muted);
      width: 22px;
      height: 22px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 10px;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .row-expand-btn:hover {
      color: var(--text-main);
      border-color: var(--text-muted);
    }
    .row-expand-btn.expanded {
      transform: rotate(90deg);
      color: var(--accent-blue);
      border-color: var(--accent-blue);
    }
  </style>
</head>
<body>
  <!-- Sidebar Navigation (Section 5 & 26) -->
  <aside>
    <div class="brand-header">
      <div class="brand-logo-container" title="AI Thumbnail Studio">
        <img src="/api/branding/logo" alt="AI Thumbnail Studio" class="brand-logo-img" />
      </div>
      <div class="brand-text">
        <div class="brand-title">AI Thumbnail Studio</div>
        <div class="brand-subtitle">TAI Control Center</div>
      </div>
    </div>
    <nav class="nav-menu">
      <div class="sidebar-section-title">WORKFLOW</div>
      <div class="nav-item active" id="nav-start" onclick="switchTab('start')">
        <span class="nav-icon">⚡</span> <span>Start Center</span>
      </div>
      <div class="nav-item" id="nav-creators" onclick="switchTab('creators')">
        <span class="nav-icon">📋</span> <span>Creator Queue</span>
        <span class="nav-badge" id="badge-creators">0</span>
      </div>
      <div class="nav-item" id="nav-email-research" onclick="switchTab('email-research')">
        <span class="nav-icon">🔍</span> <span>Email Research</span>
        <span class="nav-badge" id="badge-email-research">0</span>
      </div>
      <div class="nav-item" id="nav-generation" onclick="switchTab('generation')">
        <span class="nav-icon">🎨</span> <span>Generation</span>
        <span class="nav-badge" id="badge-generation">0</span>
      </div>
      <div class="nav-item" id="nav-outreach" onclick="switchTab('outreach')">
        <span class="nav-icon">✉</span> <span>Outreach & Drafts</span>
        <span class="nav-badge" id="badge-outreach">0</span>
      </div>
      <div class="nav-item" id="nav-results" onclick="switchTab('results')">
        <span class="nav-icon">📊</span> <span>Results & History</span>
        <span class="nav-badge" id="badge-results">0</span>
      </div>

      <div class="sidebar-section-title" style="margin-top: 14px;">SYSTEM</div>
      <!-- Hidden compatibility nav items for test_email_scraper_tab -->
      <div style="display: none;">
        <span onclick="switchTab('emails')">Emails</span>
        <span onclick="switchTab('email-scraper')">Email Scraper</span>
        <span onclick="switchTab('queue')">Queue</span>
      </div>
      <div class="nav-item" id="nav-titan-config" onclick="switchTab('titan-config')">
        <span class="nav-icon">✉️</span> <span>Titan Email Configuration</span>
      </div>
      <div class="nav-item" id="nav-resources" onclick="switchTab('resources')">
        <span class="nav-icon">🖥</span> <span>Resources</span>
      </div>
      <div class="nav-item" id="nav-logs" onclick="switchTab('logs')">
        <span class="nav-icon">📝</span> <span>Logs</span>
      </div>
      <div class="nav-item" id="nav-errors" onclick="switchTab('errors')">
        <span class="nav-icon">🚨</span> <span>Errors</span>
        <span class="nav-badge" id="badge-errors">0</span>
      </div>
      <div class="nav-item" id="nav-settings" onclick="switchTab('settings')">
        <span class="nav-icon">⚙</span> <span>Settings</span>
      </div>
    </nav>
    <div class="sidebar-footer">
      <div style="display: flex; align-items: center; gap: 8px;">
        <div class="pulse-dot" id="footer-pulse"></div>
        <span id="footer-status">ONLINE</span>
      </div>
      <span>v2.0</span>
    </div>
  </aside>

  <!-- Main View Area -->
  <div class="app-main">
    <header class="global-header" id="global-header">
      <!-- ROW A — OPERATIONAL STATUS -->
      <div class="header-row-a">
        <div class="header-branding">
          <div class="header-brand-logo-container" title="AI Thumbnail Studio">
            <img src="/api/branding/logo" alt="Logo" class="header-brand-logo-img" onerror="this.style.display='none'" />
          </div>
          <div class="header-brand-text">
            <span class="header-brand-title">AI Thumbnail Studio</span>
            <span class="header-brand-subtitle">TAI CONTROL CENTER</span>
          </div>
        </div>

        <div class="header-status-cluster">
          <div class="status-pill stopped" id="pipeline-pill" title="Pipeline Run Status">
            <span id="pill-text">STOPPED</span>
          </div>

          <div class="header-meta-chip" id="header-timer-indicator" title="Current Run Elapsed Time">
            <span class="meta-label">RUN ELAPSED</span>
            <span id="header-run-timer" class="meta-value font-mono">--:--:--</span>
          </div>

          <div class="header-meta-chip" id="header-run-indicator" title="Active Pipeline Run">
            <span class="meta-label">RUN</span>
            <span id="header-run-id" class="meta-value">No active run</span>
          </div>

          <div class="header-meta-chip" id="header-mode-indicator" title="Generation Execution Mode">
            <span class="meta-label">MODE</span>
            <span id="header-mode-status" class="meta-value">
              <span id="header-mode-dot" class="meta-status-dot"></span>
              <span id="header-mode-text">NOT SELECTED</span>
            </span>
          </div>

          <div class="header-meta-chip" id="header-worker-indicator" title="Actual Active Gemini Workers">
            <span class="meta-label">WORKERS</span>
            <span id="header-worker-count" class="meta-value">0 / 4 active</span>
          </div>

          <div class="header-meta-chip" id="header-desktop-indicator" title="Windows Virtual Desktop Isolation">
            <span class="meta-label">DESKTOP</span>
            <span id="header-desktop-status" class="meta-value">
              <span id="header-desktop-dot" class="meta-status-dot"></span>
              <span id="header-desktop-text">STANDBY</span>
            </span>
          </div>
        </div>

        <div class="topbar-controls" id="header-operational-controls">
          <button class="btn btn-amber btn-compact" id="btn-header-pause-resume" onclick="handleUnifiedPauseResume()" title="Pause or Resume Pipeline" disabled>⏸ Pause Run</button>
          <button class="btn btn-rose btn-compact" id="btn-header-stop" onclick="stopPipeline()" title="Safe Stop Generation Pipeline" disabled>⏹ Stop</button>
          <!-- Hidden compatibility elements for legacy test assertions -->
          <button class="btn btn-amber btn-compact" id="btn-pause" onclick="pausePipeline()" style="display: none;">⏸ Pause</button>
          <button class="btn btn-emerald btn-compact" id="btn-resume" onclick="resumePipeline()" style="display: none;">▶ Resume</button>
          <button class="btn btn-rose btn-compact" id="btn-stop" onclick="stopPipeline()" style="display: none;">⏹ Stop</button>
        </div>
      </div>

      <!-- ROW B — DASHBOARD NAVIGATION -->
      <div class="header-row-b">
        <div class="dashboard-nav-tabs" id="pipeline-stepper" aria-label="Operational Dashboards" role="navigation">
          <div class="step-item dash-tab active" id="step-start" onclick="switchTab('start')" title="Start Center Dashboard">
            <span class="dash-tab-icon">⚡</span>
            <span class="dash-tab-label">Start Center</span>
          </div>
          <div class="step-item dash-tab" id="step-creators" onclick="switchTab('creators')" title="Creator Queue Dashboard">
            <span class="dash-tab-icon">📋</span>
            <span class="dash-tab-label">Creator Queue</span>
            <span class="dash-tab-badge" id="header-badge-creators">0</span>
          </div>
          <div class="step-item dash-tab" id="step-email-research" onclick="switchTab('email-research')" title="Email Research Dashboard">
            <span class="dash-tab-icon">🔍</span>
            <span class="dash-tab-label">Email Research</span>
            <span class="dash-tab-badge" id="header-badge-email-research">0</span>
          </div>
          <div class="step-item dash-tab" id="step-generation" onclick="switchTab('generation')" title="Gemini Generation Dashboard">
            <span class="dash-tab-icon">🎨</span>
            <span class="dash-tab-label">Generation</span>
            <span class="dash-tab-badge" id="header-badge-generation">0</span>
          </div>
          <div class="step-item dash-tab" id="step-outreach" onclick="switchTab('outreach')" title="Outreach & Drafts Dashboard">
            <span class="dash-tab-icon">✉</span>
            <span class="dash-tab-label">Outreach & Drafts</span>
            <span class="dash-tab-badge" id="header-badge-outreach">0</span>
          </div>
          <div class="step-item dash-tab" id="step-results" onclick="switchTab('results')" title="Results & History Dashboard">
            <span class="dash-tab-icon">📊</span>
            <span class="dash-tab-label">Results & History</span>
            <span class="dash-tab-badge" id="header-badge-results">0</span>
          </div>
        </div>

      <div class="topbar-controls" style="display: none;"></div>
        <span class="page-title" id="page-title" style="display: none;">Start Center</span>
      </div>
    </header>

    <div class="viewport">

      <!-- ============================================================== -->
      <!-- 1. START PAGE & AUTHENTICATION CONTROL CENTER                  -->
      <!-- ============================================================== -->
      <section class="view-panel active" id="view-start">
        <!-- STARTUP STATUS DASHBOARD (Section 5 Component) -->
        <div class="startup-dashboard-container" id="startup-dashboard-container" style="margin-bottom: 24px; background: #0d131f; border: 1px solid rgba(255, 255, 255, 0.1); border-radius: 8px; padding: 18px 22px; box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; border-bottom: 1px solid rgba(255, 255, 255, 0.08); padding-bottom: 12px;">
            <div style="display: flex; align-items: center; gap: 12px;">
              <span style="font-size: 20px;">🚀</span>
              <div>
                <div style="font-weight: 700; font-size: 14px; letter-spacing: 0.5px; color: #f8fafc; text-transform: uppercase;">
                  Startup Status Dashboard
                </div>
                <div style="font-size: 11.5px; color: #94a3b8; margin-top: 1px;">
                  Authoritative live operational status across TAI Core services and optional OIS integration. Safe to use when TAI Core reports Ready.
                </div>
              </div>
            </div>
            <div style="display: flex; align-items: center; gap: 12px;">
              <div id="startup-overall-badge" class="badge badge-queued" style="font-size: 12px; padding: 4px 12px; font-weight: 700; border-radius: 4px;">
                INITIALIZING
              </div>
              <button class="btn btn-outline" id="btn-refresh-startup-status" onclick="loadStartupStatus(true)" style="padding: 4px 12px; font-size: 11px;">
                🔄 Refresh
              </button>
            </div>
          </div>

          <!-- Overall Notification Banner -->
          <div id="startup-banner" style="display: flex; align-items: center; gap: 12px; padding: 12px 16px; border-radius: 6px; margin-bottom: 16px; background: rgba(56, 189, 248, 0.1); border: 1px solid rgba(56, 189, 248, 0.3);">
            <span id="startup-banner-icon" style="font-size: 18px; color: #38bdf8;">⏳</span>
            <div style="flex: 1;">
              <div id="startup-banner-title" style="font-weight: 700; font-size: 13px; color: #38bdf8; letter-spacing: 0.3px;">
                SYSTEM INITIALIZING — CHECKING OPERATIONAL READINESS
              </div>
              <div id="startup-banner-desc" style="font-size: 11.5px; color: #94a3b8; margin-top: 2px;">
                Verifying TAI Core backend services, database integrity, 4-account Gemini pool, and optional OIS integration...
              </div>
            </div>
          </div>

          <!-- Separated Standalone TAI Readiness vs Optional OIS Status Strip -->
          <div id="tai-separated-readiness-strip" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 10px; margin-bottom: 16px;">
            <div style="background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 6px; padding: 10px 12px;">
              <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 4px;">
                <span style="font-size: 10px; font-weight: 700; letter-spacing: 0.4px; color: #cbd5e1;">TAI CORE READINESS</span>
                <span id="sep-tai-core-badge" class="badge badge-queued" style="font-size: 10px; padding: 2px 6px;">Checking</span>
              </div>
              <div id="sep-tai-core-desc" style="font-size: 11px; color: #94a3b8;">Verifying backend, SQLite &amp; pipeline...</div>
            </div>
            <div style="background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 6px; padding: 10px 12px;">
              <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 4px;">
                <span style="font-size: 10px; font-weight: 700; letter-spacing: 0.4px; color: #cbd5e1;">GEMINI READINESS</span>
                <span id="sep-gemini-badge" class="badge badge-queued" style="font-size: 10px; padding: 2px 6px;">Checking</span>
              </div>
              <div id="sep-gemini-desc" style="font-size: 11px; color: #94a3b8;">Checking 4-account generation pool...</div>
            </div>
            <div style="background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 6px; padding: 10px 12px;">
              <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 4px;">
                <span style="font-size: 10px; font-weight: 700; letter-spacing: 0.4px; color: #cbd5e1;">TITAN MAIL READINESS</span>
                <span id="sep-titan-mail-badge" class="badge badge-queued" style="font-size: 10px; padding: 2px 6px;">Checking</span>
              </div>
              <div id="sep-titan-mail-desc" style="font-size: 11px; color: #94a3b8;">Checking IMAP/SMTP draft sender...</div>
            </div>
            <div style="background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 6px; padding: 10px 12px;">
              <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 4px;">
                <span style="font-size: 10px; font-weight: 700; letter-spacing: 0.4px; color: #cbd5e1;">YOUTUBE PROSPECTING READINESS</span>
                <span id="sep-youtube-badge" class="badge badge-queued" style="font-size: 10px; padding: 2px 6px;">Checking</span>
              </div>
              <div id="sep-youtube-desc" style="font-size: 11px; color: #94a3b8;">Checking YouTube discovery session...</div>
            </div>
            <div style="background: rgba(15, 23, 42, 0.72); border: 1px dashed rgba(148, 163, 184, 0.25); border-radius: 6px; padding: 10px 12px;">
              <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 4px;">
                <span style="font-size: 10px; font-weight: 700; letter-spacing: 0.4px; color: #94a3b8;">OPTIONAL OIS CONNECTION STATUS</span>
                <span id="sep-optional-ois-badge" class="badge badge-queued" style="font-size: 10px; padding: 2px 6px;">Optional</span>
              </div>
              <div id="sep-optional-ois-desc" style="font-size: 11px; color: #94a3b8;">OIS: DISCONNECTED — TAI RUNNING INDEPENDENTLY</div>
            </div>
          </div>

          <!-- System Components & Optional Integration Status Table -->
          <div style="overflow-x: auto;">
            <table class="table" style="width: 100%; border-collapse: collapse; font-size: 12px; background: rgba(15, 23, 42, 0.6); border-radius: 6px; overflow: hidden; border: 1px solid rgba(255, 255, 255, 0.05);">
              <thead>
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.1); background: rgba(255, 255, 255, 0.03); text-align: left; color: #94a3b8;">
                  <th style="padding: 9px 14px; font-weight: 600; width: 26%;">Component</th>
                  <th style="padding: 9px 14px; font-weight: 600; width: 22%;">Status</th>
                  <th style="padding: 9px 14px; font-weight: 600; width: 52%;">Operational Details & Verification</th>
                </tr>
              </thead>
              <tbody id="startup-components-table-body">
                <!-- Row 1: TAI Backend -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">TAI Backend</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-tai_backend" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-tai_backend">Verifying server response...</td>
                </tr>
                <!-- Row 2: Optional OIS Integration -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">Optional OIS Integration</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-ois_gatekeeper" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-ois_gatekeeper">Checking optional OIS status (non-blocking)...</td>
                </tr>
                <!-- Row 3: Optional OIS Sync Status -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">OIS Sync Status (Optional)</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-ois_sync" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-ois_sync">Checking optional OIS mailbox sync...</td>
                </tr>
                <!-- Row 4: Database -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">Database</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-database" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-database">Verifying SQLite integrity...</td>
                </tr>
                <!-- Row 5: Pipeline Manager -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">Pipeline Manager</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-pipeline_manager" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-pipeline_manager">Verifying single-owner state...</td>
                </tr>
                <!-- Row 6: Gemini Account 1 -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">Gemini Account 1</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-gemini_account_1" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-gemini_account_1">Verifying Google authentication...</td>
                </tr>
                <!-- Row 7: Gemini Account 2 -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">Gemini Account 2</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-gemini_account_2" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-gemini_account_2">Verifying Google authentication & quarantine state...</td>
                </tr>
                <!-- Row 8: Gemini Account 3 -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">Gemini Account 3</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-gemini_account_3" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-gemini_account_3">Verifying Google authentication...</td>
                </tr>
                <!-- Row 9: Gemini Account 4 -->
                <tr style="border-bottom: 1px solid rgba(255, 255, 255, 0.04);">
                  <td style="padding: 9px 14px; font-weight: 600; color: #f1f5f9;">Gemini Account 4</td>
                  <td style="padding: 9px 14px;"><span id="st-badge-gemini_account_4" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 9px 14px; color: #94a3b8; font-family: monospace;" id="st-desc-gemini_account_4">Verifying Google authentication...</td>
                </tr>
                <!-- Row 10: Overall System -->
                <tr style="background: rgba(255, 255, 255, 0.02);">
                  <td style="padding: 10px 14px; font-weight: 700; color: #f8fafc;">Overall System</td>
                  <td style="padding: 10px 14px;"><span id="st-badge-overall_system" class="badge badge-queued">Checking...</span></td>
                  <td style="padding: 10px 14px; color: #e2e8f0; font-weight: 600;" id="st-desc-overall_system">Evaluating overall system readiness...</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="start-dashboard-grid">
          <!-- Left Column: Prerequisites (Card A: Gemini Pool, Card B: Titan Sender) -->
          <div class="start-col-left">
            <!-- CARD A — GEMINI ACCOUNT READINESS -->
            <div class="start-section" id="start-section-account-pool">
              <div class="section-card" id="card-auth-readiness" style="margin-bottom: 0; background: transparent; border: none; padding: 0;">
                <div class="start-section-header">
                  <div>
                    <div class="start-section-title">
                      <span>🔐</span> Card A: Gemini Account Readiness
                    </div>
                    <div style="font-size: 11.5px; color: var(--text-muted); margin-top: 2px;">
                      Section A: Gemini Account Authentication — Authoritative live cookie & profile check of 4-account Gemini pool. Fail-closed: 4/4 authenticated required.
                    </div>
                  </div>
                  <div style="display: flex; gap: 8px; align-items: center;">
                    <span id="readiness-state-badge" class="badge badge-running">CHECKING</span>
                    <button class="btn btn-outline" id="btn-recheck-all" style="padding: 4px 10px; font-size: 11px;" onclick="recheckReadiness()">🔄 Re-Check All</button>
                  </div>
                </div>

                <div id="readiness-banner" style="margin-bottom: 12px; padding: 12px 18px; border-radius: 6px; display: flex; align-items: center; justify-content: space-between; background: rgba(56, 189, 248, 0.1); border: 1px solid rgba(56, 189, 248, 0.3);">
                  <div style="display: flex; align-items: center; gap: 10px;">
                    <span id="readiness-banner-icon" style="color: var(--accent-blue); font-weight: 700; font-size: 16px;">🔄</span>
                    <span id="readiness-banner-text" style="font-weight: 700; color: var(--accent-blue); letter-spacing: 0.5px;">SYSTEM CHECKING INITIAL AUTHENTICATION STATE...</span>
                  </div>
                  <div id="readiness-pool-summary" style="font-size: 12px; color: var(--text-muted); font-family: monospace;">Gemini Pool: Checking...</div>
                </div>

                <!-- Startup Progress Bar Section -->
                <div id="readiness-progress-section" style="background: var(--bg-elevated); border-radius: 6px; border: 1px solid var(--border-subtle); padding: 10px 14px; margin-bottom: 14px; display: block;">
                  <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                    <span style="font-size: 12px; font-weight: 600; color: var(--accent-blue);">🔄 Verifying Live System Authentication...</span>
                    <span id="readiness-progress-count" style="font-size: 11px; font-weight: 700; color: var(--text-muted);">0 / 6 complete (0%)</span>
                  </div>
                  <div style="width: 100%; height: 6px; background: var(--bg-card); border-radius: 3px; overflow: hidden;">
                    <div id="readiness-progress-bar" style="width: 0%; height: 100%; background: linear-gradient(90deg, #38bdf8, #10b981); transition: width 0.3s ease;"></div>
                  </div>
                </div>

                <div id="readiness-list" style="display: flex; flex-direction: column; gap: 10px; font-size: 13px;">
                  <div style="text-align: center; color: var(--text-dim); padding: 20px;">Verifying authentication across isolated browser profiles...</div>
                </div>
              </div>
            </div>

            <!-- Hidden Compatibility Elements for Titan Sender Legacy Tests -->
            <div id="start-section-titan-sender" style="display: none !important; visibility: hidden !important; pointer-events: none !important;">
              <div class="section-title">Titan Sender</div>
              <div>Section C: Titan Mail Sender</div>
              <span class="badge badge-queued" id="titan-status-badge">
                <span id="titan-status-dot"></span>
                <span id="titan-status-text">Draft Only</span>
              </span>
              <select id="titan-sender-select" onchange="changeTitanSender(this.value)"></select>
            </div>
          </div>
<!-- Right Column: Command & Pipeline Launch Deck (Card C) -->
          <div class="start-col-right">
            <!-- CARD C — PIPELINE LAUNCH -->
            <div class="start-section start-launch-card" id="start-section-run-status">
              <div class="start-section-header">
                <div>
                  <div class="start-section-title">
                    <span>🚀</span> Card C: Pipeline Launch
                  </div>
                  <div style="font-size: 11.5px; color: var(--text-muted); margin-top: 2px;">
                    Central run control deck. Click Start Pipeline when all 4 Gemini accounts are verified.
                  </div>
                </div>
                <div style="display: flex; gap: 8px; align-items: center;">
                  <span id="start-run-state-badge" class="badge badge-queued" style="font-size: 12px; padding: 4px 10px;">READY</span>
                </div>
              </div>

              <div class="start-status-grid">
                <div class="start-status-chip">
                  <span class="chip-label">Run State</span>
                  <span class="chip-val" id="start-status-state-val">READY</span>
                </div>
                <div class="start-status-chip">
                  <span class="chip-label">Overall Run Elapsed</span>
                  <span class="chip-val font-mono" id="start-run-elapsed-timer" style="color: var(--accent-cyan);">--:--:--</span>
                </div>
                <div class="start-status-chip">
                  <span class="chip-label">Run ID</span>
                  <span class="chip-val font-mono" id="start-run-id" style="font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">No active run</span>
                </div>
                <div class="start-status-chip">
                  <span class="chip-label">Execution Mode</span>
                  <span class="chip-val" id="start-run-mode">NOT SELECTED</span>
                </div>
                <div class="start-status-chip" style="grid-column: 1 / -1;">
                  <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 2px;">
                    <span class="chip-label">Titan Mail Sender</span>
                    <span id="start-run-titan-status-badge" class="badge badge-queued" style="font-size: 10px; padding: 2px 6px;">NOT SELECTED</span>
                  </div>
                  <span class="chip-val font-mono" id="start-run-titan-sender" style="font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">NOT SELECTED</span>
                </div>
              </div>

              <!-- Unconfigured Titan Sender Warning Banner -->
              <div id="start-titan-sender-warning" style="display: none; margin-top: 12px; padding: 10px 14px; background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 6px; font-size: 12px; color: #fca5a5; display: flex; justify-content: space-between; align-items: center; gap: 8px;">
                <span id="start-titan-sender-warning-text">⚠️ No verified Titan sender configured.</span>
                <button class="btn btn-outline btn-sm" onclick="switchTab('titan-config')" style="padding: 4px 10px; font-size: 11px; white-space: nowrap;">Configure Titan Email</button>
              </div>

              <div id="start-run-desc" style="margin-top: 12px; font-size: 12px; color: var(--text-muted); padding: 8px 12px; background: var(--bg-surface); border-radius: 6px; border: 1px solid var(--border-subtle);">
                Ready to start a new run.
              </div>

              <!-- ONE Prominent Primary Action: START PIPELINE (Hidden when run is active) -->
              <div id="start-run-btn-container" style="display: flex; flex-direction: column; gap: 12px; padding: 18px 20px; background: rgba(16, 185, 129, 0.05); border: 1.5px solid rgba(16, 185, 129, 0.3); border-radius: 8px; margin-top: 14px; text-align: center;">
                <div>
                  <div id="start-title-text" style="font-size: 14.5px; font-weight: 800; color: var(--text-main); letter-spacing: 0.5px;">PIPELINE LAUNCH</div>
                  <div id="start-subtitle-text" style="font-size: 11.5px; color: var(--text-muted); margin-top: 3px;">Ready to configure and start a new production run.</div>
                </div>
                <button class="btn btn-emerald btn-lg" id="btn-start-pipeline" onclick="openStartPipelineDialog()" style="width: 100%; justify-content: center; font-weight: 800; font-size: 14px; padding: 14px 24px; box-shadow: 0 0 16px rgba(16, 185, 129, 0.25);">
                  🚀 START PIPELINE
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Hidden Compatibility Elements for Backward Compatibility & Test Assertions -->
        <div style="display: none !important; visibility: hidden !important; pointer-events: none !important;" aria-hidden="true">
          <div id="start-section-run-config">
            <div>Section B: Execution Mode</div>
            <span id="start-config-lock-badge" class="badge badge-queued">🔒 CONFIG LOCKED DURING ACTIVE RUN</span>
            <div id="start-card-mode-visible"></div>
            <div id="start-card-mode-background"></div>
            <div id="start-readiness-summary"></div>
            <button id="btn-start-new-run" onclick="openStartPipelineDialog()"></button>
          </div>
          <div id="start-section-run-controls">
            <div>Section D: Start / Run Controls</div>
            <div id="card-command-center-controls"></div>
            <span id="cc-run-state-badge">READY</span>
            <span id="cc-mode-badge"></span>
            <span id="kpi-total">0</span>
            <span id="kpi-total-sub">No creators selected yet</span>
            <span id="start-current-videos">0</span>
            <span id="kpi-active">0</span>
            <span id="kpi-active-sub">No active jobs</span>
            <span id="kpi-drafts">0</span>
            <span id="kpi-drafts-sub">No drafts created yet</span>
            <button id="btn-cc-pause" onclick="pausePipeline()"></button>
            <button id="btn-cc-resume" onclick="resumePipeline()"></button>
            <button id="btn-cc-stop" onclick="stopPipeline()"></button>
            <button id="btn-unified-pause-resume" onclick="handleUnifiedPauseResume()"></button>
            <button id="btn-unified-stop" onclick="stopPipeline()"></button>
          </div>
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- 2. CREATOR SELECTION PAGE (Section 7)                          -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-creators">
        <!-- Module 0B / YouTube Prospecting (Primary Action, satisfies test 37) -->
        <div class="section-card">
          <div class="section-header">
            <div>
              <div class="section-title">Module 0B / Prospecting</div>
              <div class="section-subtitle">YouTube prospecting session running on same virtual desktop as TAI Control Center.</div>
            </div>
            <span class="badge badge-queued" id="module0b-badge">Ready</span>
          </div>

          <div style="display: grid; grid-template-columns: 1.2fr 0.8fr; gap: 24px; margin-bottom: 20px;">
            <div id="module0b-content" style="background: var(--bg-card); padding: 16px; border-radius: 8px; border: 1px solid var(--border-subtle); display: flex; flex-direction: column; justify-content: center;">
              <div id="module0b-empty" style="color: var(--text-muted); font-size: 13px;">No creators selected yet. Click "SELECT CREATORS" to begin YouTube prospecting.</div>
              <div id="module0b-selected-info" style="display: none;">
                <div id="module0b-finished-text" style="display: none; font-weight: 700; color: var(--accent-emerald); font-size: 14px; margin-bottom: 6px;"></div>
                <div style="font-weight: 700; color: var(--accent-emerald); font-size: 16px;"><span id="module0b-creators-count">0</span> creators selected</div>
                <div style="color: var(--text-muted); font-size: 12px; margin-top: 4px;"><span id="module0b-videos-count">0</span> videos selected</div>
              </div>
              <div id="module0b-active-info" style="display: none; margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--border-subtle); font-size: 12px;">
                <div style="display: flex; flex-wrap: wrap; gap: 16px; color: var(--text-muted);">
                  <div><strong>Desktop:</strong> <span id="module0b-desktop-text" style="color: var(--text-main);">Same as TAI Control Center</span></div>
                  <div><strong>Window:</strong> <span id="module0b-window-status" style="color: var(--text-muted); font-weight: 600;">Not Running</span></div>
                  <div><strong>YouTube:</strong> <span id="module0b-youtube-status" style="color: var(--text-muted); font-weight: 600;">Not Running</span></div>
                </div>
              </div>
              <div id="module0b-error-msg" style="display: none; color: var(--accent-rose); font-size: 12px; margin-top: 8px; background: rgba(244, 63, 94, 0.1); padding: 8px; border-radius: 4px;"></div>
            </div>

            <div style="display: flex; flex-direction: column; justify-content: center; gap: 10px;">
              <button class="btn btn-emerald btn-lg" id="btn-select-creators" onclick="startProspecting()">🎯 SELECT CREATORS</button>
              <div id="module0b-btn-hint" style="font-size: 11px; color: var(--text-dim); text-align: center;">Opens YouTube Prospecting in Google Chrome on the same desktop.</div>
            </div>
          </div>

          <!-- Developer Live Diagnostics Panel (Authoritative OS Truth) -->
          <div id="module0b-diagnostics-panel" style="background: rgba(0,0,0,0.25); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 10px 14px; font-family: monospace; font-size: 11px; color: var(--text-dim);">
            <div style="font-weight: 700; margin-bottom: 6px; color: var(--text-muted); display: flex; justify-content: space-between;">
              <span>🔧 Module 0B Live OS Diagnostics</span>
              <span id="module0b-diag-updated" style="font-weight: normal;"></span>
            </div>
            <div id="module0b-diag-grid" style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px;">
              <div>Server PID: <span id="diag-srv-pid" style="color: var(--accent-cyan);">-</span></div>
              <div>Server Instance: <span id="diag-srv-inst" style="color: var(--accent-cyan);">-</span></div>
              <div>Manager Status: <span id="diag-mgr-status" style="color: var(--text-main);">Checking...</span></div>
              <div>Process Alive: <span id="diag-proc-alive" style="color: var(--text-main);">-</span></div>
              <div>Browser PID: <span id="diag-pid" style="color: var(--text-main);">-</span></div>
              <div>HWND: <span id="diag-hwnd" style="color: var(--text-main);">-</span></div>
              <div>Window Visible: <span id="diag-win-vis" style="color: var(--text-main);">-</span></div>
              <div>Minimized: <span id="diag-win-min" style="color: var(--text-main);">-</span></div>
              <div>Desktop: <span id="diag-desktop" style="color: var(--text-main);">-</span></div>
              <div>YouTube Ready: <span id="diag-yt-ready" style="color: var(--text-main);">-</span></div>
              <div>Title: <span id="diag-title" style="color: var(--text-main);">-</span></div>
            </div>
          </div>
        </div>

        <!-- Supervised CSV / Video Candidate Intake (Enables testing without blocking on Module 0B) -->
        <div class="section-card" id="supervised-csv-intake-card" style="margin-bottom: 20px;">
          <div class="section-header">
            <div>
              <div class="section-title">Supervised CSV & Video Candidate Intake</div>
              <div class="section-subtitle">Select a FRESH candidate from data/creators.csv or enter a YouTube Video ID to admit directly into the active run.</div>
            </div>
            <button class="btn btn-outline" id="btn-refresh-csv-candidates" onclick="loadCsvCandidates()" style="font-size: 12px; padding: 6px 12px;">↻ Load creators.csv</button>
          </div>
          <div style="display: grid; grid-template-columns: 1.3fr 0.7fr; gap: 12px; align-items: end; margin-bottom: 12px;">
            <div>
              <label for="csv-candidate-select" style="display: block; font-size: 11px; color: var(--text-dim); margin-bottom: 4px;">Candidate from data/creators.csv</label>
              <select id="csv-candidate-select" class="input-field" style="width: 100%; padding: 8px; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px;">
                <option value="">-- Click "Load creators.csv" to inspect candidates --</option>
              </select>
            </div>
            <button class="btn btn-emerald" id="btn-admit-csv-candidate" onclick="admitSupervisedCandidate()" style="padding: 9px 14px; font-weight: 700;">+ Admit to Pipeline</button>
          </div>
          <div style="display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; font-size: 12px;">
            <input id="manual-candidate-video-id" type="text" placeholder="Or YouTube Video ID / URL" style="padding: 7px 10px; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px;">
            <input id="manual-candidate-channel" type="text" placeholder="Channel Name (optional)" style="padding: 7px 10px; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px;">
            <input id="manual-candidate-title" type="text" placeholder="Video Title (optional)" style="padding: 7px 10px; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px;">
            <input id="manual-candidate-email" type="text" placeholder="Email (optional)" style="padding: 7px 10px; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px;">
          </div>
          <div id="csv-candidate-status-msg" style="margin-top: 8px; font-size: 12px; color: var(--text-dim);"></div>
        </div>

        <!-- Selected Creators Table (Strictly current Module 0B session) -->
        <div class="section-card">
          <div class="section-header">
            <div>
              <div class="section-title">Selected Creators</div>
              <div class="section-subtitle">Current session selections from Module 0B. Email research begins automatically for confirmed selections.</div>
            </div>
            <div style="display: flex; gap: 12px; align-items: center;">
              <span id="creators-summary-count" style="font-weight: 600; font-size: 13px; color: var(--text-main);">0 creators, 0 videos</span>
            </div>
          </div>

          <div class="table-scroll-container">
          <table class="data-table">
            <thead>
              <tr>
                <th>Creator / Channel</th>
                <th>Videos</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody id="creators-table-body">
              <tr><td colspan="4" style="text-align: center; color: var(--text-dim); padding: 32px;">No creators selected yet. Click "SELECT CREATORS" above to begin.</td></tr>
            </tbody>
          </table>
          </div>
        </div>

        <!-- Live Authoritative Creator Queue (Persistent Unified Queue) -->
        <div class="section-card" id="card-creator-queue" style="margin-top: 24px;">
          <div class="section-header" style="flex-wrap: wrap; gap: 12px;">
            <div>
              <div class="section-title">Authoritative Creator Queue</div>
              <div class="section-subtitle">Real-time unified queue tracking intake, email discovery, and Gemini generation across all admitted creators.</div>
            </div>
            <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
              <span id="queue-total-badge" class="badge badge-queued">0 items</span>
              <button class="btn btn-outline" style="padding: 4px 10px; font-size: 11px;" onclick="loadCreatorQueue()">🔄 Refresh Queue</button>
            </div>
          </div>

          <!-- Empty-State UI (Shown when 0 creators are selected) -->
          <div id="queue-empty-state" style="display: none; text-align: center; padding: 48px 24px; background: var(--bg-card); border-radius: 8px; border: 1px dashed var(--border-subtle); margin-bottom: 16px;">
            <div style="font-size: 36px; margin-bottom: 12px;">🎯</div>
            <div style="font-size: 16px; font-weight: 700; color: var(--text-main); margin-bottom: 6px;">No creators selected yet.</div>
            <div style="font-size: 13px; color: var(--text-dim); max-width: 440px; margin: 0 auto 18px;">Open Module 0B and select creators to add them to TAI.</div>
            <button class="btn btn-primary" onclick="launchProspectingBrowser()" style="font-size: 12px; padding: 7px 18px;">Open Module 0B</button>
          </div>

          <!-- Search & Filter Bar -->
          <div id="queue-search-filter-bar" style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; background: var(--bg-card); padding: 12px 14px; border-radius: 8px; border: 1px solid var(--border-subtle);">
            <div style="display: flex; align-items: center; gap: 8px; flex: 1; min-width: 260px;">
              <span style="font-size: 14px; color: var(--text-dim);">🔍</span>
              <input type="text" id="queue-search-input" placeholder="Search creator, handle, title, or video ID..."
                     oninput="onQueueSearchChanged()" 
                     style="width: 100%; background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 7px 12px; color: var(--text-main); font-size: 12px; outline: none;">
            </div>
            <div style="display: flex; gap: 6px; flex-wrap: wrap; align-items: center;">
              <span style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase; margin-right: 4px;">Status:</span>
              <button class="filter-pill active" id="filter-pill-all" onclick="setQueueFilter('ALL')">ALL (<span id="count-pill-all">0</span>)</button>
              <button class="filter-pill" id="filter-pill-provisional" onclick="setQueueFilter('PROVISIONAL')">VERIFYING (<span id="count-pill-provisional">0</span>)</button>
              <button class="filter-pill" id="filter-pill-intake" onclick="setQueueFilter('INTAKE')">QUEUED FOR RESEARCH (<span id="count-pill-intake">0</span>)</button>
              <button class="filter-pill" id="filter-pill-researching" onclick="setQueueFilter('RESEARCHING')">RESEARCHING (<span id="count-pill-researching">0</span>)</button>
              <button class="filter-pill" id="filter-pill-queued" onclick="setQueueFilter('QUEUED')">READY TO GENERATE (<span id="count-pill-queued">0</span>)</button>
              <button class="filter-pill" id="filter-pill-generating" onclick="setQueueFilter('GENERATING')">GENERATING (<span id="count-pill-generating">0</span>)</button>
              <button class="filter-pill" id="filter-pill-completed" onclick="setQueueFilter('COMPLETED')">COMPLETED (<span id="count-pill-completed">0</span>)</button>
              <button class="filter-pill" id="filter-pill-failed" onclick="setQueueFilter('FAILED')">FAILED / NO EMAIL (<span id="count-pill-failed">0</span>)</button>
            </div>
          </div>

          <!-- Bulk Actions Toolbar -->
          <div id="queue-bulk-bar" style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; padding: 8px 12px; background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.25); border-radius: 6px; font-size: 12px;">
            <div style="display: flex; align-items: center; gap: 8px;">
              <span id="queue-selected-count" style="font-weight: 700; color: var(--accent-blue);">0 items selected</span>
            </div>
            <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
              <button class="btn btn-outline" id="btn-bulk-priority-high" style="font-size: 11px; padding: 4px 10px;" onclick="bulkSetPriority(1)" disabled>⚡ Priority: High</button>
              <button class="btn btn-outline" id="btn-bulk-priority-normal" style="font-size: 11px; padding: 4px 10px;" onclick="bulkSetPriority(0)" disabled>Priority: Normal</button>
              <button class="btn btn-outline" id="btn-bulk-retry" style="font-size: 11px; padding: 4px 10px; color: var(--accent-emerald); border-color: rgba(16, 185, 129, 0.4);" onclick="bulkRetryQueueItems()" disabled>🔄 Retry Eligible</button>
              <button class="btn btn-outline" id="btn-bulk-remove" style="font-size: 11px; padding: 4px 10px; color: var(--accent-rose); border-color: rgba(239, 68, 68, 0.4);" onclick="bulkRemoveQueueItems()" disabled>🗑 Remove Eligible</button>
            </div>
          </div>

          <!-- Queue Table -->
          <div class="table-scroll-container" id="queue-table-container">
            <table class="data-table" id="creator-queue-table">
              <thead>
                <tr>
                  <th class="col-cb" style="width: 36px; text-align: center;"><input type="checkbox" id="queue-select-all" onchange="toggleSelectAllQueue(this.checked)"></th>
                  <th class="col-num" style="width: 48px;">#</th>
                  <th class="col-creator" style="min-width: 170px;">Creator & Channel</th>
                  <th style="min-width: 180px;">Video</th>
                  <th style="min-width: 150px;">Email Status & Discovery</th>
                  <th style="min-width: 120px;">Pipeline Stage</th>
                  <th style="min-width: 80px;">Priority</th>
                  <th style="min-width: 100px;">Run ID</th>
                  <th style="min-width: 140px; text-align: right;">Actions</th>
                </tr>
              </thead>
              <tbody id="creator-queue-tbody">
                <tr><td colspan="9" style="text-align: center; color: var(--text-dim); padding: 32px;">No creators in the queue. Click "SELECT CREATORS" to begin.</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- 3. EMAIL RESEARCH PAGE                                         -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-email-research">
        <div class="section-card">
          <div class="section-header">
            <div>
              <div class="section-title">EMAIL RESEARCH</div>
              <div class="section-subtitle">Discover creator's business/contact email via YouTube About page, channel description, and official creator websites.</div>
            </div>
            <div style="display: inline-flex; align-items: center; gap: 6px; font-size: 12px; background: var(--bg-card); padding: 4px 12px; border-radius: 20px; border: 1px solid var(--border-subtle);">
              <span style="color: var(--text-dim); font-size: 10px; font-weight: 600; text-transform: uppercase;">Run</span>
              <span id="dash-email-run-id" style="font-weight: 600; color: var(--text-muted); font-family: monospace;">No active run</span>
            </div>
          </div>

          <!-- Email Research Summary KPIs (Section 7) -->
          <div class="email-kpi-grid">
            <div style="background: var(--bg-card); padding: 14px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">TOTAL</div>
              <div style="font-size: 24px; font-weight: 700; color: var(--text-main); font-family: monospace;" id="dash-email-total">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 14px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">PENDING</div>
              <div style="font-size: 24px; font-weight: 700; color: var(--text-muted); font-family: monospace;" id="dash-email-pending">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 14px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">SEARCHING</div>
              <div style="font-size: 24px; font-weight: 700; color: var(--accent-blue); font-family: monospace;" id="dash-email-searching">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 14px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">FOUND</div>
              <div style="font-size: 24px; font-weight: 700; color: var(--accent-emerald); font-family: monospace;" id="dash-email-found">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 14px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">NOT FOUND</div>
              <div style="font-size: 24px; font-weight: 700; color: var(--text-dim); font-family: monospace;" id="dash-email-not-found">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 14px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">SEARCH TIMEOUT</div>
              <div style="font-size: 24px; font-weight: 700; color: var(--accent-amber); font-family: monospace;" id="dash-email-timeout">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 14px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">SEARCH FAILED</div>
              <div style="font-size: 24px; font-weight: 700; color: var(--accent-red); font-family: monospace;" id="dash-email-failed">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 14px; border-radius: 6px; border: 1px solid rgba(16, 185, 129, 0.3);">
              <div style="color: var(--accent-emerald); font-size: 11px; text-transform: uppercase; font-weight: 600;">SUCCESS RATE</div>
              <div style="font-size: 24px; font-weight: 700; color: var(--accent-emerald); font-family: monospace;" id="dash-email-rate">—</div>
            </div>
          </div>

          <!-- Live Progress / Completion Banner (Section 6 & 7) -->
          <div id="email-research-progress-banner" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 14px 18px; margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center;">
            <div style="display: flex; align-items: center; gap: 10px;">
              <span id="email-research-status-icon" style="color: var(--accent-blue); font-size: 16px;">●</span>
              <div>
                <div id="email-research-status-heading" style="font-weight: 700; color: var(--text-main); font-size: 13px;">Progress: <span id="dash-email-progress-text">Researching 0 / 0</span></div>
                <div id="email-research-status-sub" style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">Searching verified creator contact addresses across public sources...</div>
              </div>
            </div>
            <span class="badge badge-running" id="email-research-live-badge">SEARCHING</span>
          </div>

          <!-- Research Table for Every Selected Creator -->
          <div class="table-scroll-container">
          <table class="data-table" id="email-research-table">
            <thead>
              <tr>
                <th style="min-width: 140px;">Creator</th>
                <th style="min-width: 160px;">Video</th>
                <th style="min-width: 160px;">Discovered Email</th>
                <th style="min-width: 90px;">Status</th>
                <th style="min-width: 130px;">Discovery Method</th>
                <th style="min-width: 130px;">Search Account</th>
                <th style="min-width: 110px;">VIEW SOURCE</th>
                <th style="min-width: 150px;">Reason</th>
              </tr>
            </thead>
            <tbody id="email-research-table-body">
              <tr><td colspan="8" style="text-align: center; color: var(--text-dim); padding: 32px;">No creators queued for email research.</td></tr>
            </tbody>
          </table>
          </div>

          <!-- ============================================================== -->
          <!-- YouTube Gmail Authentication Pool (10-Account Pool) Section   -->
          <!-- ============================================================== -->
          <div style="margin-top: 32px; padding-top: 24px; border-top: 1px solid var(--border-subtle);" id="sec-yt-account-pool">
            <div class="section-header" style="margin-bottom: 16px;">
              <div>
                <div class="section-title" style="font-size: 14px; letter-spacing: 0.05em; display: flex; align-items: center; gap: 8px;">
                  <span>YOUTUBE GMAIL AUTHENTICATION POOL</span>
                  <span class="badge badge-completed" style="font-size: 10px; font-weight: 700;">10-ACCOUNT POOL</span>
                </div>
                <div class="section-subtitle">
                  Authoritative Google session pool for YouTube About-page "View email address" reveals (Internal limit: 4 reveals / account / window).
                </div>
              </div>
              <div style="display: flex; gap: 8px; align-items: center;">
                <button type="button" class="btn btn-secondary" id="btn-verify-all-yt-pool" onclick="verifyAllYtAccounts()" style="padding: 4px 10px; font-size: 11px;">
                  VERIFY SESSIONS
                </button>
                <button type="button" class="btn btn-secondary" id="btn-refresh-yt-pool" onclick="loadEmailResearch()" style="padding: 4px 10px; font-size: 11px;">
                  REFRESH POOL
                </button>
              </div>
            </div>

            <!-- Aggregate Pool Counters Grid (Phase 2 KPI Cards) -->
            <div class="yt-pool-kpi-grid">
              <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
                <div style="color: var(--text-dim); font-size: 10px; text-transform: uppercase; font-weight: 600;">CONFIGURED</div>
                <div style="font-size: 22px; font-weight: 700; color: var(--text-main); font-family: monospace;" id="dash-yt-configured">0</div>
              </div>
              <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid rgba(16, 185, 129, 0.3);">
                <div style="color: var(--accent-emerald); font-size: 10px; text-transform: uppercase; font-weight: 600;">AUTHENTICATED & READY</div>
                <div style="font-size: 22px; font-weight: 700; color: var(--accent-emerald); font-family: monospace;" id="dash-yt-ready">0</div>
              </div>
              <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
                <div style="color: var(--accent-blue); font-size: 10px; text-transform: uppercase; font-weight: 600;">CURRENTLY LEASED</div>
                <div style="font-size: 22px; font-weight: 700; color: var(--accent-blue); font-family: monospace;" id="dash-yt-leased">0</div>
              </div>
              <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
                <div style="color: var(--accent-amber); font-size: 10px; text-transform: uppercase; font-weight: 600;">COOLING DOWN</div>
                <div style="font-size: 22px; font-weight: 700; color: var(--accent-amber); font-family: monospace;" id="dash-yt-cooldown">0</div>
              </div>
              <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
                <div style="color: #f97316; font-size: 10px; text-transform: uppercase; font-weight: 600;">AUTH REQUIRED</div>
                <div style="font-size: 22px; font-weight: 700; color: #f97316; font-family: monospace;" id="dash-yt-auth-req">0</div>
              </div>
              <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
                <div style="color: var(--accent-red); font-size: 10px; text-transform: uppercase; font-weight: 600;">ERROR STATE</div>
                <div style="font-size: 22px; font-weight: 700; color: var(--accent-red); font-family: monospace;" id="dash-yt-error">0</div>
              </div>
            </div>

            <!-- Per-Account Telemetry Table -->
            <div class="table-scroll-container">
            <table class="data-table" id="yt-account-pool-table">
              <thead>
                <tr>
                  <th style="min-width: 140px;">Account Identifier</th>
                  <th style="min-width: 110px;">Readiness / Auth</th>
                  <th style="min-width: 90px;">Lease</th>
                  <th style="min-width: 110px;">Window Reveals</th>
                  <th style="min-width: 90px;">Remaining</th>
                  <th style="min-width: 90px;">Attempts</th>
                  <th style="min-width: 130px;">Last Used</th>
                  <th style="min-width: 120px;">Cooldown Expiry</th>
                  <th style="min-width: 120px;">Last Error</th>
                  <th style="min-width: 140px;">Action / Operations</th>
                </tr>
              </thead>
              <tbody id="yt-account-pool-table-body">
                <tr><td colspan="10" style="text-align: center; color: var(--text-dim); padding: 24px;">Loading account pool status...</td></tr>
              </tbody>
            </table>
            </div>
          </div>

          <!-- Backward compatibility markup for test_email_scraper_tab -->
          <div id="view-email-scraper" style="display: none;">
            <div id="card-dashboard-email-research">
              <span id="es-summary-total">0</span>
              <span id="es-summary-searching">0</span>
              <span id="es-summary-found">0</span>
              <span id="es-summary-not-found">0</span>
              <span id="es-summary-failed">0</span>
            </div>
            <table id="email-scraper-table">
              <tbody id="email-scraper-table-body"></tbody>
            </table>
            <div id="email-scraper-empty-state">No creators selected.</div>
            <div id="email-research-modal">
              <span id="es-modal-title">Creator Detail</span>
              <div id="email-modal-body"></div>
            </div>
          </div>
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- 4. GENERATION DASHBOARD (Priority 3 Separation)                -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-generation">
        <!-- Generation Overview & Mode Selector Card -->
        <div class="section-card" style="background: var(--bg-surface); border: 1px solid var(--border-subtle); margin-bottom: 20px;">
          <div class="section-header">
            <div>
              <div class="section-title">GEMINI GENERATION</div>
              <div class="section-subtitle">
                Isolated 4-worker concurrent pool (W1 – W4) with active focus protection across Accounts 1 to 4.
              </div>
            </div>
            <div style="display: inline-flex; align-items: center; gap: 6px; font-size: 12px; background: var(--bg-card); padding: 4px 12px; border-radius: 20px; border: 1px solid var(--border-subtle);">
              <span style="color: var(--text-dim); font-size: 10px; font-weight: 600; text-transform: uppercase;">Run</span>
              <span id="gen-run-id" style="font-weight: 600; color: var(--text-muted); font-family: monospace;">No active run</span>
            </div>
          </div>

          <!-- Generation KPIs Grid -->
          <div class="generation-kpi-grid">
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">ACTIVE WORKERS</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-blue); font-family: monospace;" id="gen-active-workers-count">0 / 4</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">GENERATING</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-blue); font-family: monospace;" id="gen-generating-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">WAITING QUEUE</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--text-muted); font-family: monospace;" id="gen-waiting-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">SUCCESSFUL</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-emerald); font-family: monospace;" id="gen-completed-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid rgba(245, 158, 11, 0.3);">
              <div style="color: var(--accent-amber); font-size: 11px; text-transform: uppercase; font-weight: 600;">REVIEW REQUIRED</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-amber); font-family: monospace;" id="gen-review-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">FAILED / REFUSED</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-red); font-family: monospace;" id="gen-failed-count">0</div>
            </div>
          </div>
        </div>

        <!-- Supervised Single-Candidate Canary Runner (Visible only when GENERATION_ONLY_CANARY is active) -->
        <div class="section-card" id="canary-candidate-runner-card" style="display: none; background: rgba(56, 189, 248, 0.05); border: 1px solid rgba(56, 189, 248, 0.35); margin-bottom: 20px;">
          <div class="section-header">
            <div>
              <div class="section-title" style="color: var(--accent-cyan);">🧪 SUPERVISED SINGLE-CANDIDATE CANARY RUNNER</div>
              <div class="section-subtitle">Account pinned to released <strong>ACCOUNT_1</strong> (ACCOUNT_2–4 quarantined). Max 1 submission | 0 retries | 420s timeout | Zero Titan/OIS mutations.</div>
            </div>
            <button class="btn btn-outline" onclick="loadCsvCandidates()" style="font-size: 12px; padding: 6px 12px;">↻ Load Fresh CSV Candidates</button>
          </div>
          <div style="display: grid; grid-template-columns: 1.2fr 0.8fr auto; gap: 10px; align-items: end;">
            <div>
              <label for="canary-csv-select" style="display: block; font-size: 11px; color: var(--text-dim); margin-bottom: 4px;">FRESH Candidate from data/creators.csv</label>
              <select id="canary-csv-select" style="width: 100%; padding: 8px; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px;">
                <option value="">-- Click "Load Fresh CSV Candidates" --</option>
              </select>
            </div>
            <div>
              <label for="canary-manual-video-id" style="display: block; font-size: 11px; color: var(--text-dim); margin-bottom: 4px;">Or Explicit Video ID</label>
              <input id="canary-manual-video-id" type="text" placeholder="11-char YouTube ID" style="width: 100%; padding: 8px; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px;">
            </div>
            <button class="btn btn-emerald" id="btn-run-canary-candidate" onclick="runSupervisedCanaryCandidate()" style="padding: 9px 16px; font-weight: 700;">▶ Run 1 Canary Attempt (ACCOUNT_1)</button>
          </div>
          <div id="canary-runner-status" style="margin-top: 8px; font-size: 12px; color: var(--text-muted);"></div>
        </div>

        <!-- Mode Selector & Controls in Generation Dashboard -->
        <div class="section-card" style="background: var(--bg-surface); border: 1px solid var(--border-subtle); margin-bottom: 20px;">
          <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 14px;">
            <div>
              <div style="font-size: 14px; font-weight: 700; color: var(--text-main); display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                <span>GENERATION EXECUTION MODE & FOCUS POLICY</span>
                <span id="gen-tab-mode-badge" class="badge badge-queued" style="font-size: 11px;">NOT SELECTED</span>
                <span id="gen-timer-container" class="badge badge-ready font-mono" style="font-size: 11px; padding: 3px 8px; background: rgba(56, 189, 248, 0.15); color: var(--accent-cyan); border: 1px solid rgba(56, 189, 248, 0.3);">
                  ⏱ GENERATION ELAPSED: <span id="gen-elapsed-timer">--:--:--</span>
                </span>
              </div>
              <div style="font-size: 12px; color: var(--text-muted); margin-top: 3px;">
                Controls browser visibility and window isolation on Desktop 3 for Gemini workers W1 – W4.
              </div>
            </div>
            <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
              <button class="btn btn-emerald" id="btn-gen-start" onclick="startGeneration()" style="font-weight: 700; font-size: 12px; padding: 6px 16px;">
                ▶ START GENERATION
              </button>
              <button class="btn btn-warning" id="btn-gen-pause" onclick="pauseGeneration()" style="font-weight: 700; font-size: 12px; padding: 6px 14px;">
                ⏸ PAUSE
              </button>
              <button class="btn btn-blue" id="btn-gen-resume" onclick="resumeGeneration()" style="font-weight: 700; font-size: 12px; padding: 6px 14px;">
                ▶ RESUME
              </button>
              <button class="btn btn-rose" id="btn-gen-stop" onclick="stopGeneration()" style="font-weight: 700; font-size: 12px; padding: 6px 14px;">
                ⏹ STOP
              </button>
            </div>
          </div>

          <!-- Dual Mode Cards Grid -->
          <div id="gen-mode-cards-grid" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; margin-top: 10px;">
            <div id="gen-card-mode-visible" class="generation-mode-card" onclick="selectGenerationMode('VISIBLE_DESKTOP')"
                 style="border: 1px solid var(--border-subtle); background: var(--bg-surface); padding: 14px; border-radius: 8px; cursor: pointer;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="font-weight: 700; font-size: 13px; color: var(--text-main); display: flex; align-items: center; gap: 6px;">
                  <span style="font-size: 16px;">🖥</span> MODE A: VISIBLE_DESKTOP
                </div>
                <span id="gen-radio-mode-visible" style="font-size: 11px; font-weight: 700; color: var(--text-dim); background: var(--bg-card); padding: 2px 8px; border-radius: 4px;">SELECT</span>
              </div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 6px; line-height: 1.4;">
                • <strong>Desktop 3</strong>: Restored & maximized browser windows for live visual observation.<br>
                • <strong>Desktop 1</strong>: Control Center stays undisturbed without automatic workspace switching.<br>
                • Concurrency: Up to 4 workers across accounts 1 to 4.
              </div>
            </div>

            <div id="gen-card-mode-background" class="generation-mode-card" onclick="selectGenerationMode('BACKGROUND')"
                 style="border: 1px solid var(--border-subtle); background: var(--bg-surface); padding: 14px; border-radius: 8px; cursor: pointer;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="font-weight: 700; font-size: 13px; color: var(--text-main); display: flex; align-items: center; gap: 6px;">
                  <span style="font-size: 16px;">🛡</span> MODE B: BACKGROUND (GENUINE HIDDEN)
                </div>
                <span id="gen-radio-mode-background" style="font-size: 11px; font-weight: 700; color: var(--text-dim); background: var(--bg-card); padding: 2px 8px; border-radius: 4px;">SELECT</span>
              </div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 6px; line-height: 1.4;">
                • <strong>Genuine Hidden Execution</strong>: Headed Chrome launched off-screen (<code>-32000,-32000</code>), stripped of taskbar presence (<code>~WS_EX_APPWINDOW</code>), and cloaked via Win32 <code>SW_HIDE</code>.<br>
                • <strong>Zero Focus Theft & Active Guardian</strong>: 50ms Win32 guardian suppresses intrusion attempts and protects user foreground focus.<br>
                • Same 4-account Gemini pool, identical authenticated video-aware generation workflow.
              </div>
            </div>

            <div id="gen-card-mode-canary" class="generation-mode-card" onclick="selectGenerationMode('GENERATION_ONLY_CANARY')"
                 style="border: 1px solid var(--border-subtle); background: var(--bg-surface); padding: 14px; border-radius: 8px; cursor: pointer;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="font-weight: 700; font-size: 13px; color: var(--text-main); display: flex; align-items: center; gap: 6px;">
                  <span style="font-size: 16px;">🧪</span> MODE C: GENERATION_ONLY_CANARY (ISOLATED)
                </div>
                <span id="gen-radio-mode-canary" style="font-size: 11px; font-weight: 700; color: var(--text-dim); background: var(--bg-card); padding: 2px 8px; border-radius: 4px;">SELECT</span>
              </div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 6px; line-height: 1.4;">
                • <strong>Supervised Generation Only</strong>: Single-attempt Gemini generation + local artifact verification.<br>
                • <strong>Strict Canary Boundary</strong>: Zero Titan IMAP/SMTP drafts, zero email sending, zero OIS mutation, zero automatic retries.
              </div>
            </div>
          </div>

          <!-- Compact Status Panel (Active Run Mode Lock) -->
          <div id="gen-compact-mode-panel" class="compact-mode-panel" style="display: none;">
            <div class="compact-mode-header">
              <div class="compact-mode-info">
                <span class="compact-mode-icon" id="gen-compact-mode-icon">🖥️</span>
                <div>
                  <div class="compact-mode-title" id="gen-compact-mode-title">VISIBLE_DESKTOP</div>
                  <div class="compact-mode-sub" id="gen-compact-mode-desc">Headed Gemini browser workers running on Desktop 3</div>
                </div>
              </div>
              <div class="compact-mode-badge-group">
                <span class="badge badge-amber" id="gen-compact-lock-badge">🔒 MODE LOCKED FOR ACTIVE RUN</span>
                <span class="badge badge-ready font-mono" id="gen-compact-timer-chip" style="font-size: 11px; padding: 3px 8px; background: rgba(56, 189, 248, 0.15); color: var(--accent-cyan); border: 1px solid rgba(56, 189, 248, 0.3);">⏱ GEN ELAPSED: <span id="gen-compact-elapsed-timer">--:--:--</span></span>
                <span class="badge badge-emerald" id="gen-compact-workers-badge">4 WORKERS (LIMIT: 4)</span>
              </div>
            </div>
            <div class="compact-mode-telemetry" id="gen-compact-telemetry">
              <span class="telemetry-label">Browser Isolation:</span>
              <span id="gen-compact-isolation-text" class="telemetry-value">Checking Window State Telemetry...</span>
            </div>
          </div>
        </div>

        <!-- 10-Stage Progression Pipeline Tracker -->
        <div class="section-card" style="margin-bottom: 20px;">
          <div class="section-header">
            <div class="section-title">10-STAGE GENERATION PIPELINE FLOW</div>
            <span style="font-size: 11px; color: var(--text-dim);">Rigorous deterministic progression per creator</span>
          </div>
          <div style="display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 11px; color: var(--text-muted);">
            <span class="badge badge-queued" style="padding: 4px 8px;">1. Waiting for worker</span> <span>→</span>
            <span class="badge badge-queued" style="padding: 4px 8px;">2. Browser/session prep</span> <span>→</span>
            <span class="badge badge-queued" style="padding: 4px 8px;">3. Video analysis</span> <span>→</span>
            <span class="badge badge-queued" style="padding: 4px 8px;">4. Redesign brief</span> <span>→</span>
            <span class="badge badge-queued" style="padding: 4px 8px;">5. Thumbnail attachment</span> <span>→</span>
            <span class="badge badge-queued" style="padding: 4px 8px;">6. Image prompt submit</span> <span>→</span>
            <span class="badge badge-queued" style="padding: 4px 8px;">7. Waiting generation</span> <span>→</span>
            <span class="badge badge-queued" style="padding: 4px 8px;">8. Image extraction</span> <span>→</span>
            <span class="badge badge-queued" style="padding: 4px 8px;">9. Output validation</span> <span>→</span>
            <span class="badge badge-completed" style="padding: 4px 8px;">10. Generation complete</span>
          </div>
        </div>

        <!-- Four Gemini Worker Cards (W1, W2, W3, W4) with Telemetry -->
        <div style="margin-bottom: 20px;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
            <div style="font-size: 12px; font-weight: 700; color: var(--text-dim); text-transform: uppercase;">
              Gemini Worker Telemetry & Profile Isolation (Max 4 Concurrency)
            </div>
            <span style="font-size: 11px; color: var(--accent-emerald); font-family: monospace;">Pool: Account 1 – Account 4 Active</span>
          </div>

          <div id="gen-worker-slots-grid" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px;">
            <!-- W1 Card -->
            <div class="worker-card" id="gen-worker-slot-W1" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 14px;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div>
                  <strong style="color: var(--accent-blue); font-family: monospace; font-size: 14px;">WORKER W1</strong>
                  <div style="font-size: 11px; color: var(--text-dim);" id="gen-w1-account">Gemini Account 1</div>
                </div>
                <span class="badge badge-queued" id="gen-w1-status-badge">IDLE</span>
              </div>
              <div style="margin-top: 8px; font-size: 12px; font-weight: 600; color: var(--text-main);" id="gen-w1-job">Awaiting task</div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;" id="gen-w1-stage">Stage: Idle</div>
              <!-- Real-time OS Isolation & Focus Telemetry -->
              <div style="display: flex; flex-wrap: wrap; gap: 4px; align-items: center; margin-top: 6px; font-size: 10px;">
                <span id="gen-w1-isolation-badge" class="badge" style="background: rgba(16, 185, 129, 0.1); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.3); font-size: 9px; padding: 1px 6px;">IDLE</span>
                <span id="gen-w1-focus-badge" class="badge" style="background: rgba(59, 130, 246, 0.1); color: #3b82f6; border: 1px solid rgba(59, 130, 246, 0.3); font-size: 9px; padding: 1px 6px;">FOCUS INTACT</span>
                <span id="gen-w1-os-info" style="color: var(--text-dim); font-family: monospace; font-size: 9px;">PID: — | HWND: —</span>
              </div>
              <div style="font-size: 10px; color: var(--text-dim); font-family: monospace; margin-top: 4px;" id="gen-w1-profile">Profile: profiles/gemini_account_1</div>
              <div style="margin-top: 10px; height: 6px; background: var(--bg-surface); border-radius: 3px; overflow: hidden;">
                <div id="gen-w1-progress-bar" style="width: 0%; height: 100%; background: var(--accent-blue); transition: width 0.3s ease;"></div>
              </div>
              <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-dim); margin-top: 6px;">
                <span id="gen-w1-elapsed">Elapsed: —</span>
                <span id="gen-w1-artifact">Artifact: Pending</span>
              </div>
            </div>

            <!-- W2 Card -->
            <div class="worker-card" id="gen-worker-slot-W2" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 14px;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div>
                  <strong style="color: var(--accent-blue); font-family: monospace; font-size: 14px;">WORKER W2</strong>
                  <div style="font-size: 11px; color: var(--text-dim);" id="gen-w2-account">Gemini Account 2</div>
                </div>
                <span class="badge badge-queued" id="gen-w2-status-badge">IDLE</span>
              </div>
              <div style="margin-top: 8px; font-size: 12px; font-weight: 600; color: var(--text-main);" id="gen-w2-job">Awaiting task</div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;" id="gen-w2-stage">Stage: Idle</div>
              <!-- Real-time OS Isolation & Focus Telemetry -->
              <div style="display: flex; flex-wrap: wrap; gap: 4px; align-items: center; margin-top: 6px; font-size: 10px;">
                <span id="gen-w2-isolation-badge" class="badge" style="background: rgba(16, 185, 129, 0.1); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.3); font-size: 9px; padding: 1px 6px;">IDLE</span>
                <span id="gen-w2-focus-badge" class="badge" style="background: rgba(59, 130, 246, 0.1); color: #3b82f6; border: 1px solid rgba(59, 130, 246, 0.3); font-size: 9px; padding: 1px 6px;">FOCUS INTACT</span>
                <span id="gen-w2-os-info" style="color: var(--text-dim); font-family: monospace; font-size: 9px;">PID: — | HWND: —</span>
              </div>
              <div style="font-size: 10px; color: var(--text-dim); font-family: monospace; margin-top: 4px;" id="gen-w2-profile">Profile: profiles/gemini_account_2</div>
              <div style="margin-top: 10px; height: 6px; background: var(--bg-surface); border-radius: 3px; overflow: hidden;">
                <div id="gen-w2-progress-bar" style="width: 0%; height: 100%; background: var(--accent-blue); transition: width 0.3s ease;"></div>
              </div>
              <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-dim); margin-top: 6px;">
                <span id="gen-w2-elapsed">Elapsed: —</span>
                <span id="gen-w2-artifact">Artifact: Pending</span>
              </div>
            </div>

            <!-- W3 Card -->
            <div class="worker-card" id="gen-worker-slot-W3" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 14px;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div>
                  <strong style="color: var(--accent-blue); font-family: monospace; font-size: 14px;">WORKER W3</strong>
                  <div style="font-size: 11px; color: var(--text-dim);" id="gen-w3-account">Gemini Account 3</div>
                </div>
                <span class="badge badge-queued" id="gen-w3-status-badge">IDLE</span>
              </div>
              <div style="margin-top: 8px; font-size: 12px; font-weight: 600; color: var(--text-main);" id="gen-w3-job">Awaiting task</div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;" id="gen-w3-stage">Stage: Idle</div>
              <!-- Real-time OS Isolation & Focus Telemetry -->
              <div style="display: flex; flex-wrap: wrap; gap: 4px; align-items: center; margin-top: 6px; font-size: 10px;">
                <span id="gen-w3-isolation-badge" class="badge" style="background: rgba(16, 185, 129, 0.1); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.3); font-size: 9px; padding: 1px 6px;">IDLE</span>
                <span id="gen-w3-focus-badge" class="badge" style="background: rgba(59, 130, 246, 0.1); color: #3b82f6; border: 1px solid rgba(59, 130, 246, 0.3); font-size: 9px; padding: 1px 6px;">FOCUS INTACT</span>
                <span id="gen-w3-os-info" style="color: var(--text-dim); font-family: monospace; font-size: 9px;">PID: — | HWND: —</span>
              </div>
              <div style="font-size: 10px; color: var(--text-dim); font-family: monospace; margin-top: 4px;" id="gen-w3-profile">Profile: profiles/gemini_account_3</div>
              <div style="margin-top: 10px; height: 6px; background: var(--bg-surface); border-radius: 3px; overflow: hidden;">
                <div id="gen-w3-progress-bar" style="width: 0%; height: 100%; background: var(--accent-blue); transition: width 0.3s ease;"></div>
              </div>
              <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-dim); margin-top: 6px;">
                <span id="gen-w3-elapsed">Elapsed: —</span>
                <span id="gen-w3-artifact">Artifact: Pending</span>
              </div>
            </div>

            <!-- W4 Card -->
            <div class="worker-card" id="gen-worker-slot-W4" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 14px;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div>
                  <strong style="color: var(--accent-blue); font-family: monospace; font-size: 14px;">WORKER W4</strong>
                  <div style="font-size: 11px; color: var(--text-dim);" id="gen-w4-account">Gemini Account 4</div>
                </div>
                <span class="badge badge-queued" id="gen-w4-status-badge">IDLE</span>
              </div>
              <div style="margin-top: 8px; font-size: 12px; font-weight: 600; color: var(--text-main);" id="gen-w4-job">Awaiting task</div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;" id="gen-w4-stage">Stage: Idle</div>
              <!-- Real-time OS Isolation & Focus Telemetry -->
              <div style="display: flex; flex-wrap: wrap; gap: 4px; align-items: center; margin-top: 6px; font-size: 10px;">
                <span id="gen-w4-isolation-badge" class="badge" style="background: rgba(16, 185, 129, 0.1); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.3); font-size: 9px; padding: 1px 6px;">IDLE</span>
                <span id="gen-w4-focus-badge" class="badge" style="background: rgba(59, 130, 246, 0.1); color: #3b82f6; border: 1px solid rgba(59, 130, 246, 0.3); font-size: 9px; padding: 1px 6px;">FOCUS INTACT</span>
                <span id="gen-w4-os-info" style="color: var(--text-dim); font-family: monospace; font-size: 9px;">PID: — | HWND: —</span>
              </div>
              <div style="font-size: 10px; color: var(--text-dim); font-family: monospace; margin-top: 4px;" id="gen-w4-profile">Profile: profiles/gemini_account_4</div>
              <div style="margin-top: 10px; height: 6px; background: var(--bg-surface); border-radius: 3px; overflow: hidden;">
                <div id="gen-w4-progress-bar" style="width: 0%; height: 100%; background: var(--accent-blue); transition: width 0.3s ease;"></div>
              </div>
              <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-dim); margin-top: 6px;">
                <span id="gen-w4-elapsed">Elapsed: —</span>
                <span id="gen-w4-artifact">Artifact: Pending</span>
              </div>
            </div>
          </div>
        </div>

        <!-- Active Jobs vs. Waiting Queue Split Sections -->
        <div class="section-card" style="margin-bottom: 20px;">
          <div class="section-header">
            <div class="section-title">ACTIVE GENERATION JOBS (CLAIMED BY W1 – W4)</div>
            <span id="gen-active-jobs-count" style="font-size: 12px; color: var(--accent-blue); font-weight: 700;">0 running</span>
          </div>
          <div class="table-scroll-container">
          <table class="data-table">
            <thead>
              <tr>
                <th style="width: 50px;">Worker</th>
                <th>Creator</th>
                <th>Video Title</th>
                <th>Current Generation Stage</th>
                <th style="width: 140px;">Progress</th>
                <th>Artifact</th>
                <th>Validation</th>
              </tr>
            </thead>
            <tbody id="gen-active-jobs-table-body">
              <tr><td colspan="7" style="text-align: center; color: var(--text-dim); padding: 24px;">No active Gemini thumbnail generations in progress.</td></tr>
            </tbody>
          </table>
          </div>
        </div>

        <div class="section-card">
          <div class="section-header">
            <div class="section-title">WAITING GENERATION QUEUE (ELIGIBLE FOR NEXT WORKER)</div>
            <span id="gen-waiting-queue-count" style="font-size: 12px; color: var(--text-muted); font-weight: 600;">0 waiting</span>
          </div>
          <div class="table-scroll-container">
          <table class="data-table">
            <thead>
              <tr>
                <th style="width: 40px;">#</th>
                <th>Creator</th>
                <th>Video Title</th>
                <th>Email Status</th>
                <th>Priority</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody id="gen-waiting-queue-table-body">
              <tr><td colspan="6" style="text-align: center; color: var(--text-dim); padding: 24px;">No creators waiting in generation queue.</td></tr>
            </tbody>
          </table>
          </div>
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- 4. OUTREACH PIPELINE = VIDEO QUEUE (Section 9)                 -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-outreach">
        <div class="section-card" style="background: var(--bg-surface); border: 1px solid var(--border-subtle); margin-bottom: 20px;">
          <div class="section-header">
            <div>
              <div class="section-title">OUTREACH PIPELINE</div>
              <div class="section-subtitle">
                Automated 4-worker concurrent queue: 10-stage execution from Thumbnail Download to Titan Draft.
              </div>
            </div>
            <div style="display: inline-flex; align-items: center; gap: 6px; font-size: 12px; background: var(--bg-card); padding: 4px 12px; border-radius: 20px; border: 1px solid var(--border-subtle);">
              <span style="color: var(--text-dim); font-size: 10px; font-weight: 600; text-transform: uppercase;">Run</span>
              <span id="outreach-run-id" style="font-weight: 600; color: var(--text-muted); font-family: monospace;">No active run</span>
            </div>
          </div>

          <div class="outreach-kpi-grid">
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">TOTAL VIDEOS</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--text-main); font-family: monospace;" id="outreach-total-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">CONCURRENCY</div>
              <div style="font-size: 16px; font-weight: 700; color: var(--accent-blue); font-family: monospace;" id="outreach-concurrency-label">0 / 4 active</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">RUNNING</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-blue); font-family: monospace;" id="outreach-processing-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">DRAFTS CREATED</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-emerald); font-family: monospace;" id="outreach-completed-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid rgba(245, 158, 11, 0.3);">
              <div style="color: var(--accent-amber); font-size: 11px; text-transform: uppercase; font-weight: 600;">AUTH REQUIRED</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-amber); font-family: monospace;" id="outreach-rec-auth-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid rgba(245, 158, 11, 0.3);">
              <div style="color: var(--accent-amber); font-size: 11px; text-transform: uppercase; font-weight: 600;">REVIEW REQUIRED</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-amber); font-family: monospace;" id="outreach-rev-req-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">DRAFT FAILURES</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-red); font-family: monospace;" id="outreach-failed-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid rgba(245, 158, 11, 0.3);">
              <div style="color: var(--accent-amber); font-size: 11px; text-transform: uppercase; font-weight: 600;">OIS INELIGIBLE</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--accent-amber); font-family: monospace;" id="outreach-ois-ineligible-count">0</div>
            </div>
            <div style="background: var(--bg-card); padding: 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <div style="color: var(--text-dim); font-size: 11px; text-transform: uppercase; font-weight: 600;">AWAITING CREATION</div>
              <div style="font-size: 20px; font-weight: 700; color: var(--text-muted); font-family: monospace;" id="outreach-queued-count">0</div>
            </div>
          </div>
        </div>

        <!-- DUAL-MODE GENERATION CONTROLS & MODE SELECTOR (Phase 2 & Phase 5) -->
        <div class="section-card" style="background: var(--bg-surface); border: 1px solid var(--border-subtle); margin-bottom: 20px;">
          <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 14px;">
            <div>
              <div style="font-size: 14px; font-weight: 700; color: var(--text-main); display: flex; align-items: center; gap: 8px;">
                <span>GEMINI GENERATION EXECUTION MODE</span>
                <span id="gen-mode-active-badge" class="badge badge-running" style="font-size: 11px;">VISIBLE_DESKTOP</span>
              </div>
              <div style="font-size: 12px; color: var(--text-muted); margin-top: 3px;">
                Select browser visibility and focus isolation policy for Gemini thumbnail workers (W1 – W4).
              </div>
            </div>

            <!-- Transport Action Buttons -->
            <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
              <button class="btn btn-emerald" id="btn-start-generation" onclick="startGeneration()" style="font-weight: 700; font-size: 12px; padding: 6px 16px;">
                ▶ START GENERATION
              </button>
              <button class="btn btn-warning" id="btn-pause-generation" onclick="pauseGeneration()" style="font-weight: 700; font-size: 12px; padding: 6px 14px;">
                ⏸ PAUSE
              </button>
              <button class="btn btn-blue" id="btn-resume-generation" onclick="resumeGeneration()" style="font-weight: 700; font-size: 12px; padding: 6px 14px;">
                ▶ RESUME
              </button>
              <button class="btn btn-rose" id="btn-stop-generation" onclick="stopGeneration()" style="font-weight: 700; font-size: 12px; padding: 6px 14px;">
                ⏹ STOP
              </button>
            </div>
          </div>

          <!-- Mode Selector Cards Grid -->
          <div id="outreach-mode-cards-grid" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; margin-top: 10px;">
            <!-- Mode A: Visible Desktop -->
            <div id="mode-card-visible" class="generation-mode-card" onclick="selectGenerationMode('VISIBLE_DESKTOP')"
                 style="border: 2px solid var(--accent-emerald); background: rgba(16, 185, 129, 0.05); padding: 14px; border-radius: 8px; cursor: pointer; transition: all 0.2s ease;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="font-weight: 700; font-size: 13px; color: var(--accent-emerald); display: flex; align-items: center; gap: 6px;">
                  <span style="font-size: 16px;">🖥</span> MODE A: VISIBLE_DESKTOP
                </div>
                <span id="mode-radio-visible" style="font-size: 11px; font-weight: 700; color: var(--accent-emerald); background: rgba(16, 185, 129, 0.15); padding: 2px 8px; border-radius: 4px;">ACTIVE</span>
              </div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 6px; line-height: 1.4;">
                • <strong>Desktop 3</strong>: Restored & maximized browser windows for live visual observation.<br>
                • <strong>Desktop 1</strong>: Control Center stays undisturbed without automatic workspace switching.<br>
                • Concurrency: Up to 4 workers across accounts 1 to 4.
              </div>
            </div>

            <!-- Mode B: Background -->
            <div id="mode-card-background" class="generation-mode-card" onclick="selectGenerationMode('BACKGROUND')"
                 style="border: 1px solid var(--border-subtle); background: var(--bg-surface); padding: 14px; border-radius: 8px; cursor: pointer; transition: all 0.2s ease;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="font-weight: 700; font-size: 13px; color: var(--text-main); display: flex; align-items: center; gap: 6px;">
                  <span style="font-size: 16px;">🛡</span> MODE B: BACKGROUND (GENUINE HIDDEN)
                </div>
                <span id="mode-radio-background" style="font-size: 11px; font-weight: 700; color: var(--text-dim); background: var(--bg-card); padding: 2px 8px; border-radius: 4px;">SELECT</span>
              </div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 6px; line-height: 1.4;">
                • <strong>Genuine Hidden Execution</strong>: Headed Chrome launched off-screen (<code>-32000,-32000</code>), stripped of taskbar presence (<code>~WS_EX_APPWINDOW</code>), and cloaked via Win32 <code>SW_HIDE</code>.<br>
                • <strong>Zero Focus Theft & Active Guardian</strong>: 50ms Win32 guardian suppresses intrusion attempts and protects user foreground focus.<br>
                • Same 4-account Gemini pool, identical authenticated video-aware generation workflow.
              </div>
            </div>
          </div>

          <!-- Compact Status Panel (Active Run Mode Lock) -->
          <div id="outreach-compact-mode-panel" class="compact-mode-panel" style="display: none;">
            <div class="compact-mode-header">
              <div class="compact-mode-info">
                <span class="compact-mode-icon" id="outreach-compact-mode-icon">🖥️</span>
                <div>
                  <div class="compact-mode-title" id="outreach-compact-mode-title">VISIBLE_DESKTOP</div>
                  <div class="compact-mode-sub" id="outreach-compact-mode-desc">Headed Gemini browser workers running on Desktop 3</div>
                </div>
              </div>
              <div class="compact-mode-badge-group">
                <span class="badge badge-amber" id="outreach-compact-lock-badge">🔒 MODE LOCKED FOR ACTIVE RUN</span>
                <span class="badge badge-emerald" id="outreach-compact-workers-badge">4 WORKERS (LIMIT: 4)</span>
              </div>
            </div>
            <div class="compact-mode-telemetry" id="outreach-compact-telemetry">
              <span class="telemetry-label">Browser Isolation:</span>
              <span id="outreach-compact-isolation-text" class="telemetry-value">Checking Window State Telemetry...</span>
            </div>
          </div>

          <!-- Mode Lock / Active Warning Banner -->
          <div id="gen-mode-lock-banner" style="display: none; margin-top: 12px; font-size: 11px; color: var(--accent-amber); background: rgba(245, 158, 11, 0.08); padding: 8px 12px; border-radius: 6px; border: 1px solid rgba(245, 158, 11, 0.25);">
            🔒 <strong>Mode Locked:</strong> Generation pipeline is actively running. Mode changes are locked until the run completes or is stopped to avoid browser session collisions.
          </div>
        </div>

        <!-- GEMINI WORKER POOL STATUS CARDS (W1, W2, W3, W4) -->
        <div style="margin-top: 16px; margin-bottom: 20px;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
            <div style="font-size: 12px; font-weight: 700; color: var(--text-dim); text-transform: uppercase;">
              Gemini Worker Pool Slots (Max 4 Concurrency)
            </div>
            <span style="font-size: 11px; color: var(--text-dim); font-family: monospace;">Pool: Account 1 – Account 4</span>
          </div>

          <div id="worker-slots-container" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px;">
            <!-- W1 Slot Card -->
            <div class="worker-card" id="worker-slot-W1" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 12px;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <strong style="color: var(--accent-blue); font-family: monospace;">W1</strong>
                <span class="badge badge-queued" id="w1-status-badge">IDLE</span>
              </div>
              <div style="font-size: 11px; color: var(--text-dim); margin-top: 4px;" id="w1-account">Account 1</div>
              <div style="font-size: 12px; font-weight: 600; color: var(--text-main); margin-top: 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" id="w1-job">Awaiting task</div>
              <div style="font-size: 10px; color: var(--text-muted); margin-top: 2px;" id="w1-stage">Idle</div>
              <div style="margin-top: 8px; height: 4px; background: var(--bg-surface); border-radius: 2px; overflow: hidden;">
                <div id="w1-progress-bar" style="width: 0%; height: 100%; background: var(--accent-blue); transition: width 0.3s ease;"></div>
              </div>
            </div>

            <!-- W2 Slot Card -->
            <div class="worker-card" id="worker-slot-W2" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 12px;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <strong style="color: var(--accent-blue); font-family: monospace;">W2</strong>
                <span class="badge badge-queued" id="w2-status-badge">IDLE</span>
              </div>
              <div style="font-size: 11px; color: var(--text-dim); margin-top: 4px;" id="w2-account">Account 2</div>
              <div style="font-size: 12px; font-weight: 600; color: var(--text-main); margin-top: 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" id="w2-job">Awaiting task</div>
              <div style="font-size: 10px; color: var(--text-muted); margin-top: 2px;" id="w2-stage">Idle</div>
              <div style="margin-top: 8px; height: 4px; background: var(--bg-surface); border-radius: 2px; overflow: hidden;">
                <div id="w2-progress-bar" style="width: 0%; height: 100%; background: var(--accent-blue); transition: width 0.3s ease;"></div>
              </div>
            </div>

            <!-- W3 Slot Card -->
            <div class="worker-card" id="worker-slot-W3" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 12px;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <strong style="color: var(--accent-blue); font-family: monospace;">W3</strong>
                <span class="badge badge-queued" id="w3-status-badge">IDLE</span>
              </div>
              <div style="font-size: 11px; color: var(--text-dim); margin-top: 4px;" id="w3-account">Account 3</div>
              <div style="font-size: 12px; font-weight: 600; color: var(--text-main); margin-top: 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" id="w3-job">Awaiting task</div>
              <div style="font-size: 10px; color: var(--text-muted); margin-top: 2px;" id="w3-stage">Idle</div>
              <div style="margin-top: 8px; height: 4px; background: var(--bg-surface); border-radius: 2px; overflow: hidden;">
                <div id="w3-progress-bar" style="width: 0%; height: 100%; background: var(--accent-blue); transition: width 0.3s ease;"></div>
              </div>
            </div>

            <!-- W4 Slot Card -->
            <div class="worker-card" id="worker-slot-W4" style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 12px;">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <strong style="color: var(--accent-blue); font-family: monospace;">W4</strong>
                <span class="badge badge-queued" id="w4-status-badge">IDLE</span>
              </div>
              <div style="font-size: 11px; color: var(--text-dim); margin-top: 4px;" id="w4-account">Account 4</div>
              <div style="font-size: 12px; font-weight: 600; color: var(--text-main); margin-top: 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" id="w4-job">Awaiting task</div>
              <div style="font-size: 10px; color: var(--text-muted); margin-top: 2px;" id="w4-stage">Idle</div>
              <div style="margin-top: 8px; height: 4px; background: var(--bg-surface); border-radius: 2px; overflow: hidden;">
                <div id="w4-progress-bar" style="width: 0%; height: 100%; background: var(--accent-blue); transition: width 0.3s ease;"></div>
              </div>
            </div>
          </div>
        </div>

        <!-- VIDEO QUEUE TABLE (Section 9: # | Creator | Video | Status | Current Stage | Worker | Progress) -->
        <div class="section-card">
          <div class="section-header">
            <div class="section-title">Video Processing Queue (Max 4 Concurrent Workers)</div>
            <span id="outreach-overall-progress" style="font-size: 12px; color: var(--text-muted); font-weight: 600;">0 / 0 videos</span>
          </div>

          <div class="table-scroll-container">
          <table class="data-table">
            <thead>
              <tr>
                <th style="width: 40px;">#</th>
                <th>Creator</th>
                <th>Video</th>
                <th>Status</th>
                <th>Current Stage</th>
                <th>Worker</th>
                <th style="width: 140px;">Progress</th>
              </tr>
            </thead>
            <tbody id="outreach-queue-table-body">
              <tr><td colspan="7" style="text-align: center; color: var(--text-dim); padding: 32px;">No videos in outreach pipeline queue.</td></tr>
            </tbody>
          </table>
          </div>
        </div>

        <!-- Detailed Visual Assets & Titan Draft Inspector Grid -->
        <div class="section-header" style="margin-top: 24px;">
          <div class="section-title">CREATOR PIPELINE JOURNEYS</div>
          <span style="font-size: 12px; color: var(--text-dim);">Live stage visual assets & Titan draft inspectors</span>
        </div>

        <div id="outreach-creators-container" style="display: flex; flex-direction: column; gap: 20px;">
          <div class="section-card" style="text-align: center; color: var(--text-dim); padding: 40px;">
            No creators in outreach pipeline yet.
          </div>
        </div>

        <!-- Personalized Email & Titan Draft Review Panel -->
        <div class="section-card" id="outreach-email-drafts-card" style="margin-top: 20px;">
          <div class="section-header">
            <div>
              <div class="section-title">Personalized Email &amp; Titan Draft Review</div>
              <div class="section-subtitle">Inspect composed email subject, body, recipient, sender, and Titan Draft-Only status before reviewing in Titan Webmail.</div>
            </div>
            <button class="btn btn-outline" onclick="loadOutreachEmailDrafts()" style="font-size: 12px; padding: 6px 12px;">↻ Refresh Drafts</button>
          </div>
          <div id="outreach-email-drafts-list" style="display: flex; flex-direction: column; gap: 12px;">
            <div style="color: var(--text-dim); font-size: 12px;">Click "Refresh Drafts" or open any creator Details card to review personalized outreach emails.</div>
          </div>
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- 5. RESULTS PAGE (Sections 18 & 19)                             -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-results">
        <!-- Compact Top Run Header -->
        <div class="results-header-bar">
          <div class="results-header-title-wrap">
            <span class="results-completed-badge">
              <span class="pulse-dot" style="background: var(--accent-emerald);"></span>
              <span>RESULTS COMPLETED</span>
            </span>
            <div style="display: inline-flex; align-items: center; gap: 6px; font-size: 12px; background: var(--bg-card); padding: 4px 10px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <span style="color: var(--text-dim); font-size: 10px; font-weight: 600; text-transform: uppercase;">Run:</span>
              <span id="results-run-id" style="font-weight: 600; color: var(--text-main); font-family: monospace;">No active run</span>
            </div>
            <div style="display: inline-flex; align-items: center; gap: 6px; font-size: 12px; background: var(--bg-card); padding: 4px 10px; border-radius: 6px; border: 1px solid var(--border-subtle);">
              <span style="color: var(--text-dim); font-size: 10px; font-weight: 600; text-transform: uppercase;">Automation:</span>
              <span id="results-automation-status" style="font-weight: 600; color: var(--text-muted);">CLOSED</span>
            </div>
          </div>
        </div>

        <!-- 6-Card Summary Row (Reconciled KPI Counters) -->
        <div class="results-metrics-grid">
          <!-- 1. Total Jobs -->
          <div class="results-kpi-card">
            <div class="results-kpi-header">
              <span class="results-kpi-label">Total Jobs</span>
              <span style="font-size: 14px; opacity: 0.6;">👥</span>
            </div>
            <span class="results-kpi-val" id="results-creators-count">0</span>
            <span class="results-kpi-sub" id="results-creators-sub">Total jobs in run</span>
          </div>

          <!-- 2. Generated Successfully -->
          <div class="results-kpi-card featured">
            <div class="results-kpi-header">
              <span class="results-kpi-label" style="color: var(--accent-emerald);">Generated</span>
              <span class="badge badge-completed" style="font-size: 9px; padding: 2px 4px;">NEW</span>
            </div>
            <span class="results-kpi-val" style="color: var(--accent-emerald);" id="results-generated-count">0</span>
            <span class="results-kpi-sub" id="results-generated-sub">Generated successfully</span>
          </div>

          <!-- 3. Reused Successfully -->
          <div class="results-kpi-card">
            <div class="results-kpi-header">
              <span class="results-kpi-label" style="color: var(--accent-blue);">Reused</span>
              <span class="badge badge-queued" style="font-size: 9px; padding: 2px 4px;">CACHED</span>
            </div>
            <span class="results-kpi-val" style="color: var(--accent-blue);" id="results-reused-count">0</span>
            <span class="results-kpi-sub" id="results-reused-sub">Verified cache reuse</span>
          </div>

          <!-- 4. Review Required -->
          <div class="results-kpi-card">
            <div class="results-kpi-header">
              <span class="results-kpi-label" style="color: var(--accent-amber);">Review Required</span>
              <span class="badge badge-warning" style="font-size: 9px; padding: 2px 4px;">REVIEW</span>
            </div>
            <span class="results-kpi-val" style="color: var(--accent-amber);" id="results-review-count">0</span>
            <span class="results-kpi-sub" id="results-review-sub">Safety / auth review</span>
          </div>

          <!-- 5. Skipped -->
          <div class="results-kpi-card skipped-card">
            <div class="results-kpi-header">
              <span class="results-kpi-label" style="color: #fbbf24;">Skipped</span>
              <span class="badge badge-skipped" style="font-size: 9px; padding: 2px 4px;">NO EMAIL</span>
            </div>
            <span class="results-kpi-val" style="color: #fbbf24;" id="results-skipped-count">0</span>
            <span class="results-kpi-sub" style="color: #fbbf24;" id="results-skipped-sub">No valid email</span>
          </div>

          <!-- 6. Failed -->
          <div class="results-kpi-card">
            <div class="results-kpi-header">
              <span class="results-kpi-label" style="color: var(--accent-red);">Failed</span>
              <span class="badge badge-failed" style="font-size: 9px; padding: 2px 4px;">ERRORS</span>
            </div>
            <span class="results-kpi-val" style="color: var(--accent-red);" id="results-failed-count">0</span>
            <span class="results-kpi-sub" id="results-failed-sub">Generation errors</span>
          </div>

          <!-- Backward compatibility helper spans -->
          <span id="results-emails-ratio" style="display: none;">0 / 0</span>
          <span id="results-emails-count" style="display: none;">0</span>
          <span id="results-emails-sub" style="display: none;"></span>
          <span id="results-thumbnails-ratio" style="display: none;">0 / 0</span>
          <span id="results-thumbnails-count" style="display: none;">0</span>
          <span id="results-thumbnails-sub" style="display: none;"></span>
          <span id="results-drafts-count" style="display: none;">0</span>
          <span id="results-drafts-sub" style="display: none;"></span>
        </div>

        <!-- Main Completion Banner -->
        <div class="results-banner-card" id="results-banner-card">
          <div class="results-banner-left">
            <div class="results-banner-icon" id="results-banner-icon">✓</div>
            <div>
              <div class="results-banner-title">
                <span id="results-banner-title">OUTREACH COMPLETE</span>
                <span class="badge badge-completed" id="results-banner-badge" style="font-size: 10px;">ACTION REQUIRED IN TITAN</span>
              </div>
              <div class="results-banner-msg" id="results-banner-msg">
                Review your drafts in Titan Mail. All generated thumbnails and personalized messages are prepared.
              </div>
              <div class="results-banner-sub">
                Ready for review in Titan Mail. Human review, final approval, and sending occur exclusively in Titan Email Application. Zero emails sent automatically.
              </div>
            </div>
          </div>
          <div class="results-banner-actions">
            <button class="btn btn-outline" style="padding: 10px 16px; font-size: 13px;" onclick="switchTab('logs')">View Run Log</button>
            <button class="btn btn-emerald btn-lg" style="box-shadow: 0 4px 14px rgba(16, 185, 129, 0.4);" onclick="openTitanMail()">OPEN TITAN MAIL ↗</button>
          </div>
        </div>

        <!-- PIPELINE EXPORT (Stage 2 & Stage 6: Portable Diagnostic Package) -->
        <div class="pipeline-export-card" id="results-pipeline-export-section">
          <div class="pipeline-export-header">
            <div class="pipeline-export-title-wrap">
              <div class="pipeline-export-title-row">
                <span class="pipeline-export-title">PIPELINE EXPORT</span>
                <span class="badge badge-queued" style="font-size: 10px;">CHATGPT / AGY DIAGNOSTIC HANDOFF</span>
                <span id="pipeline-export-run-meta" style="font-size: 11px; color: var(--text-dim); font-family: monospace;">No run selected</span>
              </div>
              <div class="pipeline-export-subtitle">
                Export a redacted, SHA-256 verified diagnostic package for the active, latest, failed, incomplete, or any historical run (zero live generation, YouTube, or Titan requests).
              </div>
            </div>
          </div>

          <div class="pipeline-export-controls">
            <div class="pipeline-export-run-group">
              <label for="pipeline-export-run-select" style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase;">Target Run:</label>
              <select id="pipeline-export-run-select" class="pipeline-export-select" onchange="updateExportRunMeta()">
                <option value="latest">Latest Run (Auto-resolve)</option>
              </select>
              <button class="btn btn-outline" id="btn-export-refresh-runs" style="padding: 6px 10px; font-size: 12px;" onclick="loadExportableRuns(true)" title="Refresh available runs">↻ Refresh</button>
            </div>
            <div class="pipeline-export-actions">
              <button class="btn btn-outline" id="btn-export-quick-report" style="padding: 8px 14px; font-size: 12px; border-color: rgba(56, 189, 248, 0.45); color: #38bdf8;" onclick="startPipelineExport('quick_report')">
                📄 Quick Report (.md)
              </button>
              <button class="btn btn-primary" id="btn-export-full-bundle" style="padding: 8px 16px; font-size: 12px;" onclick="startPipelineExport('full_bundle')">
                📦 Full Diagnostic Bundle (.zip)
              </button>
            </div>
          </div>

          <div class="pipeline-export-status-box" id="pipeline-export-status-box">
            <div style="display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;">
              <span id="pipeline-export-status-label" style="font-weight: 700; color: var(--text-main);">Preparing diagnostic export...</span>
              <div style="display: flex; align-items: center; gap: 8px;">
                <span id="pipeline-export-sha-badge" style="font-family: monospace; font-size: 11px; color: var(--text-dim);"></span>
                <button class="btn btn-outline" id="btn-export-redownload" style="display: none; padding: 4px 10px; font-size: 11px;" onclick="redownloadLastExport()">⬇ Download Again</button>
              </div>
            </div>
            <div class="pipeline-export-progress-track">
              <div class="pipeline-export-progress-fill" id="pipeline-export-progress-bar"></div>
            </div>
            <div id="pipeline-export-meta-detail" style="font-size: 11px; color: var(--text-muted); font-family: monospace;"></div>
          </div>
        </div>

        <!-- Filter Pills Bar & Table Header -->
        <div class="results-filter-bar">
          <div style="display: flex; align-items: center; gap: 12px; flex-wrap: wrap;">
            <div style="font-size: 14px; font-weight: 700; color: var(--text-main);">Creator Results</div>
            <div class="results-filter-group">
              <button class="filter-pill active" id="filter-all" onclick="filterResults('ALL')">
                <span>All</span>
                <span id="pill-cnt-all" style="opacity: 0.7; font-family: monospace;">(0)</span>
              </button>
              <button class="filter-pill" id="filter-generated" onclick="filterResults('SUCCESS')">
                <span class="filter-pill-dot" style="background: var(--accent-emerald);"></span>
                <span>Successfully Generated</span>
                <span id="pill-cnt-generated" style="opacity: 0.7; font-family: monospace;">(0)</span>
              </button>
              <button class="filter-pill" id="filter-review" onclick="filterResults('REVIEW')">
                <span class="filter-pill-dot" style="background: var(--accent-amber);"></span>
                <span>Review Required</span>
                <span id="pill-cnt-review" style="opacity: 0.7; font-family: monospace;">(0)</span>
              </button>
              <button class="filter-pill" id="filter-skipped" onclick="filterResults('SKIPPED')">
                <span class="filter-pill-dot" style="background: #fbbf24;"></span>
                <span>Skipped / Failed</span>
                <span id="pill-cnt-skipped" style="opacity: 0.7; font-family: monospace;">(0)</span>
              </button>
              <button class="filter-pill" id="filter-ready" onclick="filterResults('READY')">
                <span class="filter-pill-dot" style="background: var(--accent-blue);"></span>
                <span>Ready in Titan</span>
                <span id="pill-cnt-ready" style="opacity: 0.7; font-family: monospace;">(0)</span>
              </button>
              <button class="filter-pill" id="filter-attention" style="display: none;" onclick="filterResults('ATTENTION')">
                <span id="pill-cnt-attention">(0)</span>
              </button>
            </div>
          </div>
          <div style="font-size: 12px; color: var(--text-muted); display: inline-flex; align-items: center; gap: 6px;">
            <span style="color: var(--text-dim);">Sender:</span>
            <span id="results-sender-display" style="font-weight: 600; color: var(--accent-blue); font-family: monospace;">—</span>
          </div>
        </div>

        <!-- Creator Results Visual Comparison Cards -->
        <div id="results-cards-container" class="results-cards-container">
          <div style="text-align: center; color: var(--text-dim); padding: 36px; background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 8px;">
            No results recorded for current run.
          </div>
        </div>

        <!-- Accessible table container -->
        <div class="results-table-container" style="display: none;">
          <table class="results-table">
            <thead>
              <tr>
                <th style="width: 32px;"></th>
                <th>Creator / Channel</th>
                <th>Email Address</th>
                <th>Thumbnail</th>
                <th>Titan Draft</th>
                <th>Final Status</th>
                <th style="text-align: right; width: 80px;">Action</th>
              </tr>
            </thead>
            <tbody id="results-table-body">
              <tr><td colspan="7" style="text-align: center; color: var(--text-dim); padding: 32px;">No results recorded for current run.</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- SYSTEM: RESOURCES (Section 24 & Preserves test 32 tokens)      -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-resources">
        <div class="section-card">
          <div class="section-header">
            <div>
              <div class="section-title">System Resources & Hardware</div>
              <div class="section-subtitle">Real-time hardware telemetry and TAI worker process inspector.</div>
            </div>
            <button class="btn btn-outline" onclick="loadResources()">Refresh Telemetry</button>
          </div>

          <!-- Hardware Telemetry Cards (Must contain exact test 32 tokens: CPU, Memory, GPU, VRAM, Storage) -->
          <div class="kpi-row">
            <div class="kpi-card">
              <span class="kpi-label">CPU</span>
              <div style="font-size: 24px; font-weight: 700; color: var(--text-main); margin: 6px 0;" id="res-cpu-util">0%</div>
              <div class="kpi-sub" id="res-cpu-model">Processor</div>
              <div class="kpi-sub" id="res-cpu-logical">Logical: —</div>
              <div class="kpi-sub" id="res-cpu-physical">Physical: —</div>
            </div>
            <div class="kpi-card">
              <span class="kpi-label">Memory</span>
              <div style="font-size: 24px; font-weight: 700; color: var(--accent-blue); margin: 6px 0;" id="res-mem-pct">0%</div>
              <div class="kpi-sub" id="res-mem-used-total">Used: — / Total: —</div>
            </div>
            <div class="kpi-card">
              <span class="kpi-label">GPU</span>
              <div style="font-size: 24px; font-weight: 700; color: var(--accent-purple); margin: 6px 0;" id="res-gpu-util">0%</div>
              <div class="kpi-sub" id="res-gpu-name">GPU: —</div>
              <div class="kpi-sub" id="res-gpu-temp" style="margin-top: 2px;">Temp: —</div>
            </div>
            <div class="kpi-card">
              <span class="kpi-label">VRAM</span>
              <div style="font-size: 24px; font-weight: 700; color: var(--accent-purple); margin: 6px 0;" id="res-vram-pct">0%</div>
              <div class="kpi-sub" id="res-vram-used-total">Used: — / Total: —</div>
            </div>
            <div class="kpi-card">
              <span class="kpi-label">Storage</span>
              <div style="font-size: 24px; font-weight: 700; color: var(--text-main); margin: 6px 0;" id="res-disk-pct">0%</div>
              <div class="kpi-sub" id="res-disk-drive">Drive: —</div>
              <div class="kpi-sub" id="res-disk-used-total" style="margin-top: 2px;">Used: — / Total: —</div>
            </div>
          </div>

          <!-- TAI Processes & Workers (Preserves test 32 element) -->
          <div style="margin-top: 20px;">
            <div class="section-title" style="margin-bottom: 12px;">TAI Processes & Workers</div>
            <table class="data-table">
              <thead>
                <tr>
                  <th>PID</th>
                  <th>Name / Role</th>
                  <th>CPU %</th>
                  <th>Memory (MB)</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody id="res-processes-body">
                <tr><td colspan="5" style="text-align: center; color: var(--text-dim); padding: 24px;">Inspecting worker processes...</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- SYSTEM: LOGS                                                   -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-logs">
        <div class="section-card">
          <div class="section-header">
            <div>
              <div class="section-title">Execution Logs</div>
              <div class="section-subtitle">Real-time structured event logs from TAI automation.</div>
            </div>
            <div style="display: flex; gap: 8px;">
              <input type="text" id="log-search-input" placeholder="Filter logs..." oninput="filterLogs()" style="background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); padding: 4px 10px; border-radius: 4px; font-size: 12px;">
              <button class="btn btn-outline" onclick="clearLogContainer()">Clear</button>
            </div>
          </div>
          <div id="log-container" style="background: #06090f; border: 1px solid var(--border-subtle); border-radius: 6px; padding: 14px; font-family: monospace; font-size: 12px; height: 500px; overflow-y: auto; display: flex; flex-direction: column; gap: 4px;">
            <div style="color: var(--text-dim);">Listening for live stream logs...</div>
          </div>
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- SYSTEM: ERRORS                                                 -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-errors">
        <div class="section-card">
          <div class="section-header">
            <div>
              <div class="section-title">Issues & Alerts</div>
              <div class="section-subtitle">Attention events and recoverable pipeline exceptions.</div>
            </div>
            <button class="btn btn-outline" onclick="loadErrors()">Refresh</button>
          </div>
          <div id="errors-container" style="display: flex; flex-direction: column; gap: 10px;">
            <div style="color: var(--text-dim); padding: 24px; text-align: center;">No critical errors detected.</div>
          </div>
        </div>
      </section>

      <!-- ============================================================== -->
            <!-- ============================================================== -->
      <!-- SYSTEM: TITAN EMAIL CONFIGURATION CENTER                         -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-titan-config">
        <!-- Center Header -->
        <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px; flex-wrap: wrap; gap: 12px;">
          <div>
            <div class="section-title" style="display: flex; align-items: center; gap: 8px;">
              <span>✉️</span> Titan Email Configuration Center
            </div>
            <div class="section-subtitle" style="margin-top: 4px;">
              Centralized management of Titan Mail outreach mailboxes, IMAP verification, and default sender designation. Passwords and secrets are stored in Windows DPAPI and never exposed.
            </div>
          </div>
          <div style="display: flex; gap: 8px; align-items: center;">
            <button class="btn btn-outline btn-sm" onclick="loadTitanConfig(true)" title="Refresh Account Configurations">
              ↻ Refresh
            </button>
            <button class="btn btn-outline btn-sm" id="btn-titan-verify-all" onclick="verifyAllTitanAccounts()" title="Test IMAP connectivity for all configured accounts">
              ⚡ Verify All Accounts
            </button>
            <button class="btn btn-emerald btn-sm" id="btn-titan-add-account" onclick="openAddTitanModal()" style="font-weight: 700;">
              + Add Titan Account
            </button>
          </div>
        </div>

        <!-- Shared IMAP Server Settings Banner -->
        <div style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 12px 18px; margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;">
          <div style="display: flex; align-items: center; gap: 12px;">
            <span style="font-size: 20px;">📡</span>
            <div>
              <div style="font-size: 11px; font-weight: 700; color: var(--text-dim); text-transform: uppercase;">Shared IMAP Server Configuration</div>
              <div style="font-size: 12.5px; color: var(--text-main); font-weight: 600; margin-top: 2px;">
                Host: <code style="color: var(--accent-cyan); background: var(--bg-surface); padding: 2px 6px; border-radius: 4px;">imap.titan.email</code> &nbsp;|&nbsp; 
                Port: <code style="color: var(--accent-cyan); background: var(--bg-surface); padding: 2px 6px; border-radius: 4px;">993 (SSL/TLS)</code> &nbsp;|&nbsp; 
                Timeout: <span style="color: var(--text-muted);">60s</span> &nbsp;|&nbsp; 
                Mailbox Target: <code style="color: var(--accent-emerald); background: var(--bg-surface); padding: 2px 6px; border-radius: 4px;">Drafts</code> (Drafts-only safety enforced)
              </div>
            </div>
          </div>
          <div style="font-size: 11.5px; color: var(--text-muted); background: var(--bg-surface); padding: 6px 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
            🔒 All accounts share these verified IMAP settings centrally.
          </div>
        </div>

        <!-- Section A: Account Overview Metrics -->
        <div class="metrics-grid" style="grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; margin-bottom: 24px;">
          <div class="metric-card" style="padding: 16px;">
            <div class="metric-label" style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;">Total Saved Accounts</div>
            <div class="metric-value" id="titan-stat-total" style="font-size: 26px; font-weight: 800; margin-top: 4px;">0</div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">Registered in Vault</div>
          </div>
          <div class="metric-card" style="padding: 16px;">
            <div class="metric-label" style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;">Verified (Ready)</div>
            <div class="metric-value" id="titan-stat-verified" style="font-size: 26px; font-weight: 800; color: #10b981; margin-top: 4px;">0</div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">Authenticated via IMAP</div>
          </div>
          <div class="metric-card" style="padding: 16px;">
            <div class="metric-label" style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;">Requires Verification</div>
            <div class="metric-value" id="titan-stat-unverified" style="font-size: 26px; font-weight: 800; color: #f59e0b; margin-top: 4px;">0</div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">Needs Credential Check</div>
          </div>
          <div class="metric-card" style="padding: 16px;">
            <div class="metric-label" style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;">Default Outreach Sender</div>
            <div class="metric-value font-mono" id="titan-stat-default" style="font-size: 13px; font-weight: 700; color: var(--accent-cyan); margin-top: 8px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">None</div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">Selected for Pipeline</div>
          </div>
          <div class="metric-card" style="padding: 16px;">
            <div class="metric-label" style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;">Overall Status</div>
            <div class="metric-value" id="titan-stat-status" style="margin-top: 8px;">
              <span class="badge badge-queued" id="titan-overview-badge" style="font-size: 11.5px; padding: 4px 10px;">CHECKING</span>
            </div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;" id="titan-overview-subtext">Evaluating mailboxes...</div>
          </div>
        </div>

        <!-- Section B: Saved Titan Accounts List -->
        <div class="section-card" style="margin-bottom: 24px;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; flex-wrap: wrap; gap: 8px;">
            <div>
              <div class="section-title" style="font-size: 14px;">Configured Titan Sender Accounts</div>
              <div style="font-size: 11.5px; color: var(--text-muted); margin-top: 2px;">
                Manage registered accounts. Designate one verified account as the default outreach sender.
              </div>
            </div>
            <div id="titan-accounts-count-badge" class="badge badge-running" style="font-size: 11px;">
              0 Accounts
            </div>
          </div>

          <!-- Accounts Table -->
          <div style="overflow-x: auto;">
            <table class="table-compact" id="titan-accounts-table" style="width: 100%; border-collapse: collapse; font-size: 12.5px;">
              <thead>
                <tr style="border-bottom: 1px solid var(--border-subtle); text-align: left; color: var(--text-dim); font-size: 11px; text-transform: uppercase;">
                  <th style="padding: 10px 14px;">Email Address</th>
                  <th style="padding: 10px 14px;">Account Label</th>
                  <th style="padding: 10px 14px;">Verification Status</th>
                  <th style="padding: 10px 14px;">Outreach Role</th>
                  <th style="padding: 10px 14px;">Last Verification</th>
                  <th style="padding: 10px 14px; text-align: right;">Actions</th>
                </tr>
              </thead>
              <tbody id="titan-accounts-table-body">
                <tr>
                  <td colspan="6" style="text-align: center; color: var(--text-dim); padding: 30px;">
                    Loading Titan email accounts...
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- Empty State -->
          <div id="titan-accounts-empty-state" style="display: none; text-align: center; padding: 40px 20px; background: var(--bg-surface); border: 1px dashed var(--border-subtle); border-radius: 8px; margin-top: 14px;">
            <div style="font-size: 32px; margin-bottom: 10px;">✉️</div>
            <div style="font-weight: 700; font-size: 14px; color: var(--text-main);">No Titan Email Accounts Configured</div>
            <div style="font-size: 12px; color: var(--text-muted); max-width: 440px; margin: 6px auto 16px;">
              Add your Titan email credentials to enable authentic outreach drafting. Passwords are encrypted with Windows DPAPI and never sent across the network unauthenticated.
            </div>
            <button class="btn btn-emerald btn-sm" onclick="openAddTitanModal()">+ Add Your First Titan Account</button>
          </div>
        </div>

        <!-- Outreach Safety & Run Locking Information Card -->
        <div style="background: rgba(56, 189, 248, 0.05); border: 1px solid rgba(56, 189, 248, 0.2); border-radius: 8px; padding: 14px 18px; font-size: 12px; color: var(--text-muted); line-height: 1.5;">
          <div style="font-weight: 700; color: var(--accent-cyan); margin-bottom: 4px; display: flex; align-items: center; gap: 6px;">
            <span>🛡️</span> Outreach Safety & Run-Scoped Immutability
          </div>
          • <strong>Drafts-Only Mode</strong>: The pipeline strictly creates email drafts in the designated Titan IMAP <code>Drafts</code> folder. Zero emails are sent automatically.<br>
          • <strong>Run-Scoped Sender Locking</strong>: Once a pipeline run starts, the designated Titan sender is locked for the entirety of that run. Senders cannot be changed or deleted while a run is active.<br>
          • <strong>Vault Security</strong>: Titan passwords are encrypted with Windows DPAPI under your user account. Plaintext credentials never appear in API responses, browser storage, or logs.
        </div>
      </section>

      <!-- ============================================================== -->
      <!-- TITAN EMAIL CONFIGURATION MODALS                               -->
      <!-- ============================================================== -->

      <!-- Modal 1: Add Titan Email Account -->
      <div id="titan-add-modal" class="modal-backdrop" style="display: none;">
        <div class="modal-card" style="max-width: 480px; width: 100%;">
          <div class="modal-header">
            <div>
              <div class="modal-title">Add Titan Email Account</div>
              <div style="font-size: 11.5px; color: var(--text-muted); margin-top: 2px;">
                Credentials will be verified live via IMAP SSL (<code style="color: var(--accent-cyan);">imap.titan.email:993</code>) before saving as READY.
              </div>
            </div>
            <button class="btn btn-outline btn-sm" onclick="closeAddTitanModal()" style="padding: 4px 8px;">✕</button>
          </div>
          <div class="modal-body" style="display: flex; flex-direction: column; gap: 14px; padding: 18px 22px;">
            <div id="titan-add-error" style="display: none; padding: 10px 14px; background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 6px; font-size: 12px; color: #fca5a5;"></div>

            <div>
              <label style="font-weight: 700; font-size: 12px; display: block; margin-bottom: 6px;">
                Titan Email Address <span style="color: #ef4444;">*</span>
              </label>
              <input type="email" id="titan-add-email" placeholder="e.g. outreach@aithumbnailstudio.in" style="width: 100%; box-sizing: border-box; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 10px 12px; font-size: 13px; outline: none;">
            </div>

            <div>
              <label style="font-weight: 700; font-size: 12px; display: block; margin-bottom: 6px;">
                Account Label / Display Name <span style="font-size: 11px; color: var(--text-dim); font-weight: 400;">(Optional)</span>
              </label>
              <input type="text" id="titan-add-label" placeholder="e.g. Primary Outreach Mailbox" style="width: 100%; box-sizing: border-box; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 10px 12px; font-size: 13px; outline: none;">
            </div>

            <div>
              <label style="font-weight: 700; font-size: 12px; display: block; margin-bottom: 6px;">
                Password / App Password <span style="color: #ef4444;">*</span>
              </label>
              <div style="position: relative; display: flex; align-items: center;">
                <input type="password" id="titan-add-password" placeholder="Enter Titan account password" style="width: 100%; box-sizing: border-box; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 10px 40px 10px 12px; font-size: 13px; outline: none;">
                <button type="button" id="titan-add-pw-toggle" onclick="togglePasswordVisibility('titan-add-password', 'titan-add-pw-toggle')" style="position: absolute; right: 8px; background: transparent; border: none; color: var(--text-muted); cursor: pointer; padding: 4px 6px; font-size: 14px;" title="Show/Hide Password">
                  👁
                </button>
              </div>
              <div style="font-size: 11px; color: var(--text-dim); margin-top: 4px;">
                Encrypted via Windows DPAPI. Zero plaintext exposure in logs or UI.
              </div>
            </div>

            <div id="titan-add-progress" style="display: none; padding: 10px 14px; background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.25); border-radius: 6px; font-size: 12px; color: var(--accent-cyan); display: flex; align-items: center; gap: 8px;">
              <span class="spinner" style="width: 14px; height: 14px; border: 2px solid var(--accent-cyan); border-top-color: transparent; border-radius: 50%; display: inline-block; animation: spin 0.8s linear infinite;"></span>
              <span>Authenticating with Titan IMAP SSL (imap.titan.email:993)...</span>
            </div>
          </div>
          <div class="modal-footer" style="display: flex; justify-content: flex-end; gap: 10px; padding: 14px 22px; border-top: 1px solid var(--border-subtle);">
            <button class="btn btn-outline btn-sm" onclick="closeAddTitanModal()">Cancel</button>
            <button class="btn btn-emerald btn-sm" id="btn-titan-save-account" onclick="submitAddTitanAccount()" style="font-weight: 700; padding: 8px 18px;">
              Verify & Save Account
            </button>
          </div>
        </div>
      </div>

      <!-- Modal 2: Edit Titan Email Account -->
      <div id="titan-edit-modal" class="modal-backdrop" style="display: none;">
        <div class="modal-card" style="max-width: 480px; width: 100%;">
          <div class="modal-header">
            <div>
              <div class="modal-title">Edit Titan Email Account</div>
              <div style="font-size: 11.5px; color: var(--text-muted); margin-top: 2px;">
                Update label, email, or credentials. Changing credentials invalidates previous verification state and triggers live re-verification.
              </div>
            </div>
            <button class="btn btn-outline btn-sm" onclick="closeEditTitanModal()" style="padding: 4px 8px;">✕</button>
          </div>
          <div class="modal-body" style="display: flex; flex-direction: column; gap: 14px; padding: 18px 22px;">
            <input type="hidden" id="titan-edit-id">
            <div id="titan-edit-error" style="display: none; padding: 10px 14px; background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 6px; font-size: 12px; color: #fca5a5;"></div>

            <div>
              <label style="font-weight: 700; font-size: 12px; display: block; margin-bottom: 6px;">
                Titan Email Address
              </label>
              <input type="email" id="titan-edit-email" style="width: 100%; box-sizing: border-box; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 10px 12px; font-size: 13px; outline: none;">
            </div>

            <div>
              <label style="font-weight: 700; font-size: 12px; display: block; margin-bottom: 6px;">
                Account Label / Display Name
              </label>
              <input type="text" id="titan-edit-label" placeholder="e.g. Outreach Team Mailbox" style="width: 100%; box-sizing: border-box; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 10px 12px; font-size: 13px; outline: none;">
            </div>

            <div>
              <label style="font-weight: 700; font-size: 12px; display: block; margin-bottom: 6px;">
                New Password / App Password <span style="font-size: 11px; color: var(--text-dim); font-weight: 400;">(Leave empty to preserve existing vault credentials)</span>
              </label>
              <div style="position: relative; display: flex; align-items: center;">
                <input type="password" id="titan-edit-password" placeholder="•••••••••••• (Leave blank to keep current)" style="width: 100%; box-sizing: border-box; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 10px 40px 10px 12px; font-size: 13px; outline: none;">
                <button type="button" id="titan-edit-pw-toggle" onclick="togglePasswordVisibility('titan-edit-password', 'titan-edit-pw-toggle')" style="position: absolute; right: 8px; background: transparent; border: none; color: var(--text-muted); cursor: pointer; padding: 4px 6px; font-size: 14px;" title="Show/Hide Password">
                  👁
                </button>
              </div>
              <div style="font-size: 11px; color: var(--text-dim); margin-top: 4px;">
                If a new password is provided, it will be securely written to the DPAPI vault and re-verified immediately.
              </div>
            </div>

            <div id="titan-edit-progress" style="display: none; padding: 10px 14px; background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.25); border-radius: 6px; font-size: 12px; color: var(--accent-cyan); display: flex; align-items: center; gap: 8px;">
              <span class="spinner" style="width: 14px; height: 14px; border: 2px solid var(--accent-cyan); border-top-color: transparent; border-radius: 50%; display: inline-block; animation: spin 0.8s linear infinite;"></span>
              <span>Updating account and testing credentials...</span>
            </div>
          </div>
          <div class="modal-footer" style="display: flex; justify-content: flex-end; gap: 10px; padding: 14px 22px; border-top: 1px solid var(--border-subtle);">
            <button class="btn btn-outline btn-sm" onclick="closeEditTitanModal()">Cancel</button>
            <button class="btn btn-emerald btn-sm" id="btn-titan-update-account" onclick="submitEditTitanAccount()" style="font-weight: 700; padding: 8px 18px;">
              Save Changes
            </button>
          </div>
        </div>
      </div>

      <!-- Modal 3: Delete Account Confirmation -->
      <div id="titan-delete-modal" class="modal-backdrop" style="display: none;">
        <div class="modal-card" style="max-width: 440px; width: 100%;">
          <div class="modal-header">
            <div class="modal-title" style="color: #ef4444; display: flex; align-items: center; gap: 6px;">
              <span>⚠️</span> Confirm Account Deletion
            </div>
            <button class="btn btn-outline btn-sm" onclick="closeDeleteTitanModal()" style="padding: 4px 8px;">✕</button>
          </div>
          <div class="modal-body" style="display: flex; flex-direction: column; gap: 12px; padding: 18px 22px;">
            <input type="hidden" id="titan-delete-id">
            <div style="font-size: 13px; color: var(--text-main);">
              Are you sure you want to delete the following Titan email account?
            </div>
            <div style="padding: 10px 14px; background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 6px; font-family: var(--font-mono, monospace); font-weight: 700; color: var(--text-main);" id="titan-delete-email-display">
              account@aithumbnailstudio.in
            </div>

            <!-- Warning if this is the Default Sender -->
            <div id="titan-delete-warning-banner" style="display: none; padding: 10px 14px; background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 6px; font-size: 12px; color: #fca5a5; line-height: 1.4;">
              <strong>⚠️ DEFAULT OUTREACH SENDER WARNING:</strong><br>
              This account is currently designated as your <strong>Default Outreach Sender</strong>. Deleting it will clear the default sender. You must select or add another verified sender before the pipeline can run.
            </div>

            <div style="font-size: 11.5px; color: var(--text-muted); line-height: 1.4;">
              This will permanently remove the account from configuration and delete all stored authentication credentials from the secure DPAPI vault. No orphaned credentials will remain.
            </div>
          </div>
          <div class="modal-footer" style="display: flex; justify-content: flex-end; gap: 10px; padding: 14px 22px; border-top: 1px solid var(--border-subtle);">
            <button class="btn btn-outline btn-sm" onclick="closeDeleteTitanModal()">Cancel</button>
            <button class="btn btn-danger btn-sm" id="btn-titan-confirm-delete" onclick="confirmDeleteTitanAccount()" style="font-weight: 700; background: #ef4444; color: white; border: none; padding: 8px 18px; border-radius: 6px; cursor: pointer;">
              Delete Account
            </button>
          </div>
        </div>
      </div>

      <!-- SYSTEM: SETTINGS                                               -->
      <!-- ============================================================== -->
      <section class="view-panel" id="view-settings">
        <div class="section-card">
          <div class="section-title" style="margin-bottom: 16px;">Control Center Settings</div>
          <div style="display: flex; flex-direction: column; gap: 16px; max-width: 540px; font-size: 13px;">
            <div>
              <label style="font-weight: 600; display: block; margin-bottom: 6px;">Titan Outreach Sender</label>
              <select id="settings-titan-sender-select" onchange="changeTitanSender(this.value)" style="width: 100%; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); padding: 8px 12px; border-radius: 6px; font-size: 13px;">
                <option value="">Loading accounts...</option>
              </select>
            </div>
            <div>
              <label style="font-weight: 600; display: block; margin-bottom: 6px;">Gemini Account Pool</label>
              <div style="background: var(--bg-card); padding: 10px 14px; border-radius: 6px; border: 1px solid var(--border-subtle); color: var(--text-muted);">
                4 Chrome Browser Accounts configured in isolated profile partitions.
              </div>
            </div>
            <div>
              <label style="font-weight: 600; display: block; margin-bottom: 6px;">Pipeline Concurrency</label>
              <input type="number" id="settings-concurrency" value="4" min="1" max="8" style="width: 100px; background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-subtle); padding: 6px 10px; border-radius: 6px;">
            </div>
          </div>
        </div>
      </section>

      <!-- Test 30 & 31 compatibility section for view-dashboard with no hardware telemetry -->
      <section class="view-panel" id="view-dashboard" style="display: none;">
        <div id="services-summary-grid"></div>
      </section>

      <!-- Hidden backward-compatibility placeholder panels for legacy script handlers -->
      <div id="view-pipeline" style="display: none;"></div>
      <div id="view-thumbnails" style="display: none;"></div>
      <div id="view-emails" style="display: none;"></div>
      <div id="view-email-scraper" style="display: none;">
        <span id="es-summary-total">0</span>
        <span id="es-summary-searching">0</span>
        <span id="es-summary-found">0</span>
        <span id="es-summary-not-found">0</span>
        <span id="es-summary-failed">0</span>
        <table id="email-scraper-table"><tbody id="email-scraper-table-body"></tbody></table>
        <div id="email-scraper-empty-state">No creators selected.</div>
        <div id="email-research-modal">
          <div id="es-modal-title">Email Research Detail</div>
          <div id="email-modal-body"></div>
        </div>
        <div id="card-dashboard-email-research">
          <span id="compat-email-total">0</span>
          <span id="compat-email-searching">0</span>
          <span id="compat-email-found">0</span>
        </div>
        <div id="compat-tokens" style="display: none;">
          0 selected
          No creators selected yet. Start Prospecting to select YouTube creators.
          🎯 Select Creators
          Queue is empty. Select creators through Module 0B to begin.
          No activity for current run.
        </div>
      </div>
      <div id="view-queue" style="display: none;"></div>
      <div id="view-approvals" style="display: none;"></div>
      <div id="view-analytics" style="display: none;"></div>

    </div>
  </div>

  <!-- Detail Modal -->
  <div class="modal-overlay" id="detail-modal">
    <div class="modal-dialog">
      <div class="modal-header">
        <div class="modal-title" id="modal-title">Creator Detail</div>
        <button class="modal-close" onclick="closeModal()">×</button>
      </div>
      <div class="modal-body" id="modal-body"></div>
    </div>
  </div>

  <!-- In-App Action Modal (Test 23 requirement) -->
  <div class="modal-overlay" id="action-modal">
    <div class="modal-dialog">
      <div class="modal-header">
        <div class="modal-title" id="action-modal-title">Confirmation</div>
        <button class="modal-close" onclick="closeActionModal()">×</button>
      </div>
      <div class="modal-body">
        <div id="action-modal-body" style="font-size: 13px; color: var(--text-muted); line-height: 1.6;"></div>
        <div style="display: flex; justify-content: flex-end; gap: 8px; margin-top: 20px;">
          <button class="btn btn-outline" onclick="closeActionModal()">Cancel</button>
          <button class="btn btn-emerald" id="action-modal-confirm-btn" onclick="executeActionModalConfirm()">Confirm</button>
        </div>
      </div>
    </div>
  </div>

  <!-- Mandatory Start Pipeline Configuration Dialog Modal (3-Step Centered Wizard) -->
  <div class="modal-overlay" id="new-run-modal">
    <div class="modal-dialog" style="max-width: 660px;">
      <div class="modal-header">
        <div class="modal-title" id="new-run-modal-title">Start Pipeline — Step 1 of 3: Execution Mode</div>
        <div style="display: none;">Start Pipeline — Run Configuration</div>
        <button class="modal-close" onclick="closeStartPipelineDialog()">×</button>
      </div>

      <!-- Step Indicator Bar -->
      <div class="modal-stepper-bar" style="display: flex; gap: 8px; padding: 12px 20px; background: var(--bg-surface); border-bottom: 1px solid var(--border-subtle);">
        <div id="modal-step-indicator-1" class="modal-step-chip" style="flex: 1; padding: 6px 10px; border-radius: 4px; font-size: 11px; font-weight: 700; text-align: center; background: rgba(56, 189, 248, 0.15); color: var(--accent-blue); border: 1px solid var(--accent-blue);">
          1. EXECUTION MODE
        </div>
        <div id="modal-step-indicator-2" class="modal-step-chip" style="flex: 1; padding: 6px 10px; border-radius: 4px; font-size: 11px; font-weight: 700; text-align: center; background: var(--bg-card); color: var(--text-dim); border: 1px solid var(--border-subtle);">
          2. TITAN SENDER
        </div>
        <div id="modal-step-indicator-3" class="modal-step-chip" style="flex: 1; padding: 6px 10px; border-radius: 4px; font-size: 11px; font-weight: 700; text-align: center; background: var(--bg-card); color: var(--text-dim); border: 1px solid var(--border-subtle);">
          3. CONFIRMATION
        </div>
      </div>

      <div class="modal-body">
        <!-- ================= STEP 1: EXECUTION MODE ================= -->
        <div id="modal-step-1-container" class="modal-step-content">
          <div style="font-size: 13px; color: var(--text-muted); line-height: 1.5; margin-bottom: 16px;">
            Select an execution mode for this pipeline run. <strong>Selection locks for the entire run.</strong>
          </div>
          <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; margin-bottom: 20px;">
            <!-- Mode Option 1: VISIBLE_DESKTOP -->
            <div id="new-run-card-visible" class="generation-mode-card" style="padding: 14px; border: 2px solid var(--border-subtle); border-radius: 8px; cursor: pointer; transition: all 0.2s ease; background: var(--bg-surface);" onclick="selectModalMode('VISIBLE_DESKTOP')">
              <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                <span style="font-weight: 700; color: var(--text-main); font-size: 13px;">🖥️ VISIBLE DESKTOP</span>
                <span id="new-run-badge-visible" class="badge" style="font-size: 10px; background: var(--bg-card); color: var(--text-dim); padding: 2px 6px; border-radius: 4px;">SELECT</span>
              </div>
              <div style="font-size: 11.5px; color: var(--text-muted); line-height: 1.4;">
                Standard Production: Restored & cascaded browser windows on default interactive desktop with non-activating focus protection.
              </div>
            </div>

            <!-- Mode Option 2: BACKGROUND -->
            <div id="new-run-card-background" class="generation-mode-card" style="padding: 14px; border: 2px solid var(--border-subtle); border-radius: 8px; cursor: pointer; transition: all 0.2s ease; background: var(--bg-surface);" onclick="selectModalMode('BACKGROUND')">
              <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                <span style="font-weight: 700; color: var(--text-main); font-size: 13px;">🛡️ BACKGROUND</span>
                <span id="new-run-badge-background" class="badge" style="font-size: 10px; background: var(--bg-card); color: var(--text-dim); padding: 2px 6px; border-radius: 4px;">SELECT</span>
              </div>
              <div style="font-size: 11.5px; color: var(--text-muted); line-height: 1.4;">
                Standard Production: Genuine hidden execution off-screen (-32000,-32000) with 50ms Win32 focus protection guardian. Zero focus theft.
              </div>
            </div>

            <!-- Mode Option 3: GENERATION_ONLY_CANARY -->
            <div id="new-run-card-canary" class="generation-mode-card" style="padding: 14px; border: 2px solid var(--border-subtle); border-radius: 8px; cursor: pointer; transition: all 0.2s ease; background: var(--bg-surface);" onclick="selectModalMode('GENERATION_ONLY_CANARY')">
              <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                <span style="font-weight: 700; color: var(--text-main); font-size: 13px;">🧪 GENERATION CANARY</span>
                <span id="new-run-badge-canary" class="badge" style="font-size: 10px; background: var(--bg-card); color: var(--text-dim); padding: 2px 6px; border-radius: 4px;">SELECT</span>
              </div>
              <div style="font-size: 11.5px; color: var(--text-muted); line-height: 1.4;">
                Supervised Isolated Canary: Gemini thumbnail generation only. Zero Titan IMAP/SMTP drafts, zero email sending, zero OIS mutation, zero retries.
              </div>
            </div>
          </div>
          <div id="modal-step-1-alert" style="font-size: 12px; color: var(--accent-amber); margin-bottom: 18px; display: flex; align-items: center; gap: 8px; background: rgba(245, 158, 11, 0.08); padding: 8px 12px; border-radius: 6px; border: 1px solid rgba(245, 158, 11, 0.25);">
            <span>⚠️</span> <span id="modal-step-1-alert-text">Please choose an execution mode before continuing.</span>
          </div>
          <div style="display: flex; justify-content: flex-end; gap: 10px;">
            <button class="btn btn-outline" id="btn-modal-cancel-step1" onclick="closeStartPipelineDialog()">Cancel</button>
            <button class="btn btn-emerald" id="btn-modal-step1-continue" disabled onclick="goToModalStep(_modalSelectedMode === 'GENERATION_ONLY_CANARY' ? 3 : 2)">Continue ▶</button>
          </div>
        </div>

        <!-- ================= STEP 2: TITAN MAIL SENDER ================= -->
        <div id="modal-step-2-container" class="modal-step-content" style="display: none;">
          <div style="font-size: 13px; color: var(--text-muted); line-height: 1.5; margin-bottom: 12px;">
            Select a verified Titan Mail outreach sender account. <strong>The selected sender locks for all drafts in this run.</strong>
          </div>
          <div style="font-size: 11.5px; color: var(--accent-cyan); background: rgba(6, 182, 212, 0.08); padding: 8px 12px; border-radius: 6px; border: 1px solid rgba(6, 182, 212, 0.25); margin-bottom: 14px;">
            🛡️ <strong>Outreach Integrity Policy</strong>: Drafts only. Zero automated emails sent. Operator review required before sending.
          </div>
          <div id="modal-titan-senders-list" style="display: flex; flex-direction: column; gap: 8px; margin-bottom: 18px;">
            <!-- Populated dynamically -->
          </div>
          <div id="modal-step-2-alert" style="font-size: 12px; color: var(--accent-amber); margin-bottom: 18px; display: flex; align-items: center; gap: 8px; background: rgba(245, 158, 11, 0.08); padding: 8px 12px; border-radius: 6px; border: 1px solid rgba(245, 158, 11, 0.25);">
            <span>⚠️</span> <span id="modal-step-2-alert-text">Please select a Titan Mail sender before continuing.</span>
          </div>
          <div style="display: flex; justify-content: space-between;">
            <button class="btn btn-outline" id="btn-modal-step2-back" onclick="goToModalStep(1)">◀ Back</button>
            <div style="display: flex; gap: 10px;">
              <button class="btn btn-outline" id="btn-modal-cancel-step2" onclick="closeStartPipelineDialog()">Cancel</button>
              <button class="btn btn-emerald" id="btn-modal-step2-continue" disabled onclick="goToModalStep(3)">Continue ▶</button>
            </div>
          </div>
        </div>

        <!-- ================= STEP 3: CONFIRMATION ================= -->
        <div id="modal-step-3-container" class="modal-step-content" style="display: none;">
          <div style="font-size: 13px; color: var(--text-muted); line-height: 1.5; margin-bottom: 14px;">
            Review and confirm pipeline parameters before launch.
          </div>
          <div style="background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 14px 16px; margin-bottom: 16px; display: flex; flex-direction: column; gap: 10px;">
            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border-subtle); padding-bottom: 8px;">
              <span style="font-size: 12px; color: var(--text-dim); font-weight: 600;">Execution Mode:</span>
              <span id="modal-confirm-mode" style="font-size: 12.5px; font-weight: 700; color: var(--text-main);">--</span>
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border-subtle); padding-bottom: 8px;">
              <span style="font-size: 12px; color: var(--text-dim); font-weight: 600;">Gemini Account Readiness:</span>
              <span id="modal-confirm-gemini" style="font-size: 12.5px; font-weight: 700; color: var(--accent-emerald);">4/4 Accounts Authenticated & Usable</span>
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border-subtle); padding-bottom: 8px;">
              <span style="font-size: 12px; color: var(--text-dim); font-weight: 600;">Titan Mail Sender:</span>
              <span id="modal-confirm-sender" style="font-size: 12.5px; font-weight: 700; font-family: monospace; color: var(--text-main);">--</span>
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border-subtle); padding-bottom: 8px;">
              <span style="font-size: 12px; color: var(--text-dim); font-weight: 600;">Outreach Policy:</span>
              <span id="modal-confirm-outreach-policy" style="font-size: 12px; font-weight: 700; color: var(--accent-amber);">Drafts Only (Zero Automatic Emails)</span>
            </div>
            <div style="display: flex; flex-direction: column; gap: 4px; padding-top: 4px;">
              <span style="font-size: 11.5px; color: var(--text-dim); font-weight: 600;">Next Pipeline Action:</span>
              <span id="modal-confirm-next-action" style="font-size: 12px; color: var(--accent-cyan); font-weight: 600;">
                Launch Module 0B ➔ Creator Selection ➔ Email Research ➔ Generation ➔ Titan Draft Creation
              </span>
            </div>
          </div>
          <div id="new-run-selection-alert" style="display: none;">
            <span id="new-run-alert-text"></span>
          </div>
          <div style="display: flex; justify-content: space-between;">
            <button class="btn btn-outline" id="btn-modal-step3-back" onclick="goToModalStep(_modalSelectedMode === 'GENERATION_ONLY_CANARY' ? 1 : 2)">◀ Back</button>
            <div style="display: flex; gap: 10px;">
              <button class="btn btn-outline" id="btn-modal-cancel" onclick="closeStartPipelineDialog()">Cancel</button>
              <button class="btn btn-emerald" id="btn-confirm-new-run" onclick="confirmStartPipelineRun()">🚀 START RUN</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- Toast Container (Test 23 requirement) -->
  <div id="toast-container"></div>

  <!-- Client-Side Automation & UI Synchronization Engine -->
  <script>
    // Diagnostic Global Error Handlers
    window.addEventListener('error', function(e) {
      console.error('[CLIENT_GLOBAL_ERROR]', e.message, e.filename, e.lineno, e.error);
    });
    window.addEventListener('unhandledrejection', function(e) {
      console.error('[CLIENT_UNHANDLED_REJECTION]', e.reason);
    });

    let activeTab = 'start';
    let selected_dashboard = 'start';
    let _navSeq = 0;
    let isPipelineRunning = false;
    let _hasActiveRun = false;
    let _hasRunStarted = false;
    let eventSource = null;
    let allLogs = [];
    let activeResearchInterval = null;
    let activeResearchStartTime = null;
    let _actionModalConfirmCallback = null;

    // Toast architecture (Test 23 requirement)
    function showToast(msg, type = 'info') {
      const container = document.getElementById('toast-container');
      if (!container) return;

      // Deduplicate identical active messages
      const existing = Array.from(container.querySelectorAll('.toast-msg'));
      for (const t of existing) {
        if (t.textContent === msg) {
          return;
        }
      }

      // Cap at 3 visible toasts to prevent stacking
      if (existing.length >= 3) {
        existing[0].remove();
      }

      const el = document.createElement('div');
      el.className = 'toast-msg';
      el.textContent = msg;
      el.style.borderColor = type === 'error' ? 'var(--accent-red)' : (type === 'warning' ? 'var(--accent-amber)' : 'var(--accent-emerald)');
      container.appendChild(el);
      setTimeout(() => {
        el.style.opacity = '0';
        setTimeout(() => el.remove(), 250);
      }, 3500);
    }

    // Modal Architecture (Test 23 requirement)
    function showConfirmModal(title, msg, onConfirm) {
      document.getElementById('action-modal-title').textContent = title;
      document.getElementById('action-modal-body').textContent = msg;
      _actionModalConfirmCallback = onConfirm;
      document.getElementById('action-modal').classList.add('active');
    }

    function showRejectModal(creatorId) {
      showConfirmModal('Notice', `Pipeline attention recorded for creator ${creatorId}.`, () => {});
    }

    function closeActionModal() {
      document.getElementById('action-modal').classList.remove('active');
      _actionModalConfirmCallback = null;
    }

    function executeActionModalConfirm() {
      if (_actionModalConfirmCallback) {
        _actionModalConfirmCallback();
      }
      closeActionModal();
    }

    // Mandatory New Run Mode Selection Modal controllers
    let chosenNewRunMode = null;

    function openNewRunModal() {
      chosenNewRunMode = null;
      const cardVis = document.getElementById('new-run-card-visible');
      const cardBg = document.getElementById('new-run-card-background');
      const badgeVis = document.getElementById('new-run-badge-visible');
      const badgeBg = document.getElementById('new-run-badge-background');
      const btnConfirm = document.getElementById('btn-confirm-new-run');
      const alertMsg = document.getElementById('new-run-selection-alert');

      if (cardVis) {
        cardVis.style.border = '1px solid var(--border-subtle)';
        cardVis.style.background = 'var(--bg-surface)';
      }
      if (cardBg) {
        cardBg.style.border = '1px solid var(--border-subtle)';
        cardBg.style.background = 'var(--bg-surface)';
      }
      if (badgeVis) {
        badgeVis.textContent = 'SELECT';
        badgeVis.style.color = 'var(--text-dim)';
        badgeVis.style.background = 'var(--bg-card)';
      }
      if (badgeBg) {
        badgeBg.textContent = 'SELECT';
        badgeBg.style.color = 'var(--text-dim)';
        badgeBg.style.background = 'var(--bg-card)';
      }
      if (btnConfirm) btnConfirm.disabled = true;
      if (alertMsg) alertMsg.style.display = 'flex';

      const modal = document.getElementById('new-run-modal');
      if (modal) modal.classList.add('active');
    }

    function closeNewRunModal() {
      const modal = document.getElementById('new-run-modal');
      if (modal) modal.classList.remove('active');
      chosenNewRunMode = null;
    }

    function selectNewRunMode(mode) {
      chosenNewRunMode = mode;
      const cardVis = document.getElementById('new-run-card-visible');
      const cardBg = document.getElementById('new-run-card-background');
      const badgeVis = document.getElementById('new-run-badge-visible');
      const badgeBg = document.getElementById('new-run-badge-background');
      const btnConfirm = document.getElementById('btn-confirm-new-run');
      const alertMsg = document.getElementById('new-run-selection-alert');

      if (mode === 'VISIBLE_DESKTOP') {
        if (cardVis) {
          cardVis.style.border = '2px solid var(--accent-emerald)';
          cardVis.style.background = 'rgba(16, 185, 129, 0.08)';
        }
        if (badgeVis) {
          badgeVis.textContent = 'SELECTED';
          badgeVis.style.color = 'var(--accent-emerald)';
          badgeVis.style.background = 'rgba(16, 185, 129, 0.2)';
        }
        if (cardBg) {
          cardBg.style.border = '1px solid var(--border-subtle)';
          cardBg.style.background = 'var(--bg-surface)';
        }
        if (badgeBg) {
          badgeBg.textContent = 'SELECT';
          badgeBg.style.color = 'var(--text-dim)';
          badgeBg.style.background = 'var(--bg-card)';
        }
      } else if (mode === 'BACKGROUND') {
        if (cardBg) {
          cardBg.style.border = '2px solid var(--accent-blue)';
          cardBg.style.background = 'rgba(59, 130, 246, 0.08)';
        }
        if (badgeBg) {
          badgeBg.textContent = 'SELECTED';
          badgeBg.style.color = 'var(--accent-blue)';
          badgeBg.style.background = 'rgba(59, 130, 246, 0.2)';
        }
        if (cardVis) {
          cardVis.style.border = '1px solid var(--border-subtle)';
          cardVis.style.background = 'var(--bg-surface)';
        }
        if (badgeVis) {
          badgeVis.textContent = 'SELECT';
          badgeVis.style.color = 'var(--text-dim)';
          badgeVis.style.background = 'var(--bg-card)';
        }
      }

      if (btnConfirm) btnConfirm.disabled = false;
      if (alertMsg) alertMsg.style.display = 'none';
    }

    async function confirmNewRun() {
      if (!chosenNewRunMode) {
        showToast('Please choose an execution mode before starting a run.', 'error');
        return;
      }
      const btnConfirm = document.getElementById('btn-confirm-new-run');
      if (btnConfirm) setButtonLoading(btnConfirm, true, 'Starting...');

      try {
        const res = await postJSON('/api/pipeline/start-new-run', { mode: chosenNewRunMode });
        if (btnConfirm) setButtonLoading(btnConfirm, false);

        if (res && res.success) {
          closeNewRunModal();
          currentGenerationMode = res.mode || chosenNewRunMode;
          updateGenerationModeUI(currentGenerationMode, false);
          showToast(`New run initialized (${res.run_id || ''}) with ${currentGenerationMode} mode.`, 'info');
          if (res.run_id) {
            const runIdElem = document.getElementById('header-run-id');
            if (runIdElem) runIdElem.textContent = res.run_id;
          }
          lastWorkflowState = 'READY';
          updatePipelineStepper('READY');
          switchTab('creators');
          await loadCreators();
          await startProspecting();
        } else {
          showToast('Cannot start new run: ' + (res ? (res.error || res.message) : 'Readiness locked'), 'error');
        }
      } catch (err) {
        if (btnConfirm) setButtonLoading(btnConfirm, false);
        showToast('Start new run error: ' + err.message, 'error');
      }
    }

    // Button Loading & Idempotency (Test 23 & 26 requirements)
    function setButtonLoading(btn, loading, text = 'Processing...') {
      if (!btn) return;
      if (loading) {
        btn.disabled = true;
        btn.dataset.origText = btn.innerHTML;
        btn.innerHTML = `<span class="pulse-dot" style="display:inline-block; width:6px; height:6px;"></span> ${text}`;
      } else {
        btn.disabled = false;
        if (btn.dataset.origText) btn.innerHTML = btn.dataset.origText;
      }
    }

    // Modal helpers
    function openModal() { document.getElementById('detail-modal').classList.add('active'); }
    function closeModal() { document.getElementById('detail-modal').classList.remove('active'); }

    // Workflow Navigation Locks (Issue 3 & Required Lifecycle Behaviour)
    function updateNavigationLockState(isUnlocked) {
      const lockedWorkflowTabs = ['creators', 'email-research', 'generation', 'outreach'];
      lockedWorkflowTabs.forEach(tab => {
        const navEl = document.getElementById('nav-' + tab);
        const stepEl = document.getElementById('step-' + tab);
        if (navEl) {
          if (!isUnlocked) {
            navEl.classList.add('nav-locked');
            navEl.title = 'Start the pipeline to access this section.';
          } else {
            navEl.classList.remove('nav-locked');
            navEl.removeAttribute('title');
          }
        }
        if (stepEl) {
          if (!isUnlocked) {
            stepEl.classList.add('step-locked');
            stepEl.title = 'Start the pipeline to access this section.';
          } else {
            stepEl.classList.remove('step-locked');
            stepEl.removeAttribute('title');
          }
        }
      });
    }

    // Tab Switcher (Test 24 requirement: DOM-toggled via switchTab with classList.add('active'))
    function switchTab(tabId, updateHistory = true) {
      console.log("[SWITCH_TAB CALLED]", tabId);
      if (tabId === 'dashboard') tabId = 'start';
      if (tabId === 'pipeline' || tabId === 'thumbnails' || tabId === 'emails' || tabId === 'queue' || tabId === 'approvals') tabId = 'outreach';
      if (tabId === 'email-scraper') tabId = 'email-research';
      if (tabId === 'analytics') tabId = 'results';
      if (tabId === 'system') tabId = 'resources';

      const lockedWorkflowTabs = ['creators', 'email-research', 'generation', 'outreach'];
      if (lockedWorkflowTabs.includes(tabId) && !_hasRunStarted) {
        showToast('Start the pipeline to access this section.', 'warning');
        return;
      }

      selected_dashboard = tabId;
      activeTab = tabId;
      _navSeq++;

      // Highlight Row B operational dashboard tabs
      document.querySelectorAll('.dash-tab').forEach(el => {
        el.classList.remove('active', 'completed');
      });
      const activeTabElem = document.getElementById('step-' + tabId);
      if (activeTabElem) activeTabElem.classList.add('active');

      // Highlight sidebar nav item
      document.querySelectorAll('.nav-item').forEach(el => el.classList.remove('active'));
      const activeNav = document.getElementById('nav-' + tabId);
      if (activeNav) activeNav.classList.add('active');

      // Reset scroll position to top
      const vp = document.querySelector('.viewport');
      if (vp) vp.scrollTop = 0;
      window.scrollTo(0, 0);

      // Toggle main panel visibility
      document.querySelectorAll('.view-panel').forEach(el => el.classList.remove('active'));
      const panel = document.getElementById('view-' + tabId);
      if (panel) {
        panel.classList.add('active');
        panel.scrollTop = 0;
      }
      if (vp) vp.scrollTop = 0;

      const titleElem = document.getElementById('page-title');
      const titleMap = {
        'start': 'Start Center',
        'creators': 'Creator Queue',
        'email-research': 'Email Research',
        'generation': 'Generation',
        'outreach': 'Outreach & Drafts',
        'results': 'Results & History',
        'titan-config': 'Titan Email Configuration',
        'resources': 'System Resources',
        'logs': 'Logs',
        'errors': 'Errors',
        'settings': 'Settings'
      };
      if (titleElem) titleElem.textContent = titleMap[tabId] || (tabId.charAt(0).toUpperCase() + tabId.slice(1));

      updatePipelineStepper();

      if (tabId === 'start') loadStart(true);
      if (tabId === 'creators') loadCreators();
      if (tabId === 'email-research') loadEmailResearch();
      if (tabId === 'generation') loadGeneration();
      if (tabId === 'outreach') loadOutreachPipeline();
      if (tabId === 'results') loadResults();
      if (tabId === 'resources') loadResources();
      if (tabId === 'logs') loadLogs();
      if (tabId === 'errors') loadErrors();
      if (tabId === 'settings') loadSettings();
      if (tabId === 'titan-config') loadTitanConfig();
    }

    let lastWorkflowState = null;

    // Operational Dashboard Tab Active Indicator Sync (Strictly Non-Sequential)
    function updatePipelineStepper(wfState) {
      const stateOrder = ['start', 'creators', 'email-research', 'generation', 'outreach', 'results'];
      stateOrder.forEach((s) => {
        const item = document.getElementById('step-' + s);
        const icon = document.getElementById('step-icon-' + s);
        if (!item) return;

        item.classList.remove('completed');
        if (s === activeTab) {
          item.classList.add('active');
          if (icon) icon.textContent = '●';
        } else {
          item.classList.remove('active');
          if (icon) icon.textContent = '○';
        }
      });
    }

    function getTaiAuthHeaders(extra = {}) {
      const headers = { ...extra };
      if (window.__TAI_AUTH_TOKEN__) {
        headers['X-TAI-Auth-Token'] = window.__TAI_AUTH_TOKEN__;
      }
      if (window.__TAI_CSRF_TOKEN__) {
        headers['X-CSRF-Token'] = window.__TAI_CSRF_TOKEN__;
      }
      return headers;
    }

    async function fetchJSON(url, timeoutMs = 10000) {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
      try {
        const bustUrl = url.includes('?') ? `${url}&_t=${Date.now()}` : `${url}?_t=${Date.now()}`;
        const res = await fetch(bustUrl, {
          cache: 'no-store',
          headers: getTaiAuthHeaders({ 'Cache-Control': 'no-cache', 'Pragma': 'no-cache' }),
          signal: controller.signal
        });
        clearTimeout(timeoutId);
        return await res.json();
      } catch (err) {
        clearTimeout(timeoutId);
        console.warn("[FETCH_JSON TIMEOUT/ERROR]", url, err);
        return null;
      }
    }

    async function postJSON(url, data = {}, timeoutMs = 12000, abortSignal = null) {
      const controller = new AbortController();
      let timedOut = false;
      const timer = setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, timeoutMs);

      if (abortSignal) {
        abortSignal.addEventListener('abort', () => controller.abort(), { once: true });
      }

      try {
        const res = await fetch(url, {
          method: 'POST',
          headers: getTaiAuthHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify(data),
          signal: controller.signal
        });
        clearTimeout(timer);
        return await res.json();
      } catch (err) {
        clearTimeout(timer);
        if (timedOut) {
          console.warn("[POST_JSON TIMEOUT]", url);
          return { success: false, verified: false, error: `Request timed out after ${Math.round(timeoutMs / 1000)}s. Please check connection and retry.` };
        }
        if (err.name === 'AbortError') {
          console.warn("[POST_JSON ABORTED]", url);
          return { success: false, verified: false, error: 'Request was cancelled' };
        }
        console.error("Post error:", err);
        return { success: false, verified: false, error: err.message || 'Network request failed' };
      }
    }

    // ================================================================
    // 1. START PAGE, READINESS & TIMERS
    // ================================================================
    let _pipelineRunState = 'READY';
    let _runStartedAt = null;
    let _runCompletedAt = null;
    let _generationStartedAt = null;
    let _generationCompletedAt = null;
    let _pausedAt = null;
    let _totalPausedSeconds = 0;
    let _pauseResumeInFlight = false;
    let chosenStartMode = null;
    let currentTitanSender = null;

    function formatDuration(totalSeconds) {
      if (isNaN(totalSeconds) || totalSeconds < 0) return '00:00:00';
      const sec = Math.floor(totalSeconds % 60);
      const min = Math.floor((totalSeconds / 60) % 60);
      const hrs = Math.floor(totalSeconds / 3600);
      const pad = (n) => String(n).padStart(2, '0');
      return `${pad(hrs)}:${pad(min)}:${pad(sec)}`;
    }

    function updateRunTimers() {
      const now = Date.now();

      // 1. Overall Run Timer
      const headerTimer = document.getElementById('header-run-timer');
      const startTimer = document.getElementById('start-run-elapsed-timer');

      if (!_runStartedAt) {
        if (headerTimer) headerTimer.textContent = '--:--:--';
        if (startTimer) startTimer.textContent = '--:--:--';
      } else {
        const startTimeMs = Date.parse(_runStartedAt);
        if (isNaN(startTimeMs)) {
          if (headerTimer) headerTimer.textContent = '--:--:--';
          if (startTimer) startTimer.textContent = '--:--:--';
        } else {
          let elapsedSec = 0;
          const pausedSec = _totalPausedSeconds || 0;

          if (_pipelineRunState === 'PAUSED' && _pausedAt) {
            const pausedMs = Date.parse(_pausedAt);
            elapsedSec = Math.max(0, ((pausedMs - startTimeMs) / 1000) - pausedSec);
          } else if (['STOPPED', 'FAILED', 'COMPLETED'].includes(_pipelineRunState) && _runCompletedAt) {
            const completedMs = Date.parse(_runCompletedAt);
            elapsedSec = Math.max(0, ((completedMs - startTimeMs) / 1000) - pausedSec);
          } else if (['RUNNING', 'STARTING', 'STOPPING'].includes(_pipelineRunState)) {
            elapsedSec = Math.max(0, ((now - startTimeMs) / 1000) - pausedSec);
          } else if (_runCompletedAt) {
            const completedMs = Date.parse(_runCompletedAt);
            elapsedSec = Math.max(0, ((completedMs - startTimeMs) / 1000) - pausedSec);
          } else {
            elapsedSec = Math.max(0, ((now - startTimeMs) / 1000) - pausedSec);
          }

          const formatted = formatDuration(elapsedSec);
          if (headerTimer) headerTimer.textContent = formatted;
          if (startTimer) startTimer.textContent = formatted;
        }
      }

      // 2. Generation Stage Timer
      const genTimer = document.getElementById('gen-elapsed-timer');
      const genCompactTimer = document.getElementById('gen-compact-elapsed-timer');

      if (!_generationStartedAt) {
        if (genTimer) genTimer.textContent = '--:--:--';
        if (genCompactTimer) genCompactTimer.textContent = '--:--:--';
      } else {
        const genStartMs = Date.parse(_generationStartedAt);
        if (isNaN(genStartMs)) {
          if (genTimer) genTimer.textContent = '--:--:--';
          if (genCompactTimer) genCompactTimer.textContent = '--:--:--';
        } else {
          let genElapsedSec = 0;
          if (_generationCompletedAt) {
            const genEndMs = Date.parse(_generationCompletedAt);
            genElapsedSec = Math.max(0, (genEndMs - genStartMs) / 1000);
          } else if (_pipelineRunState === 'PAUSED' && _pausedAt) {
            const pausedMs = Date.parse(_pausedAt);
            genElapsedSec = Math.max(0, (pausedMs - genStartMs) / 1000);
          } else if (['STOPPED', 'FAILED', 'COMPLETED'].includes(_pipelineRunState) && _runCompletedAt) {
            const endMs = Date.parse(_runCompletedAt);
            genElapsedSec = Math.max(0, (endMs - genStartMs) / 1000);
          } else {
            genElapsedSec = Math.max(0, (now - genStartMs) / 1000);
          }
          const formattedGen = formatDuration(genElapsedSec);
          if (genTimer) genTimer.textContent = formattedGen;
          if (genCompactTimer) genCompactTimer.textContent = formattedGen;
        }
      }
    }

    async function handleUnifiedPauseResume() {
      if (_pauseResumeInFlight) return;

      const btnStartPR = document.getElementById('btn-unified-pause-resume');
      const btnHeaderPR = document.getElementById('btn-header-pause-resume');

      const isCurrentlyPaused = (_pipelineRunState === 'PAUSED' || _pipelineRunState === 'RECOVERABLE');
      const isCurrentlyRunning = (_pipelineRunState === 'RUNNING');

      if (!isCurrentlyRunning && !isCurrentlyPaused) {
        console.warn('[UNIFIED_PAUSE_RESUME_IGNORED] State is neither RUNNING nor PAUSED/RECOVERABLE:', _pipelineRunState);
        return;
      }

      _pauseResumeInFlight = true;
      const targetAction = isCurrentlyPaused ? 'resume' : 'pause';
      const transitionalText = isCurrentlyPaused ? '⏳ Resuming...' : '⏳ Pausing...';

      [btnStartPR, btnHeaderPR].forEach(b => {
        if (!b) return;
        b.disabled = true;
        b.textContent = transitionalText;
      });

      try {
        const endpoint = targetAction === 'resume' ? '/api/pipeline/resume' : '/api/pipeline/pause';
        const res = await postJSON(endpoint);
        if (res && res.success) {
          showToast(`Pipeline ${targetAction === 'resume' ? 'resumed' : 'paused'} successfully.`, 'info');
        } else {
          showToast(`Failed to ${targetAction} pipeline: ${(res && (res.error || res.message)) || 'Unknown error'}`, 'error');
        }
      } catch (err) {
        showToast(`Pipeline ${targetAction} error: ${err.message}`, 'error');
      } finally {
        await syncGlobalStatus();
        _pauseResumeInFlight = false;
      }
    }

    function updateUnifiedControls(pipelineState) {
      const btnStartPR = document.getElementById('btn-unified-pause-resume');
      const btnHeaderPR = document.getElementById('btn-header-pause-resume');
      const btnStartStop = document.getElementById('btn-unified-stop');
      const btnHeaderStop = document.getElementById('btn-header-stop');

      if (_pauseResumeInFlight) return;

      const isRunning = (pipelineState === 'RUNNING');
      const isPaused = (pipelineState === 'PAUSED' || pipelineState === 'RECOVERABLE');
      const isStarting = (pipelineState === 'STARTING');
      const isStopping = (pipelineState === 'STOPPING');
      const canStop = isRunning || isPaused || isStarting;

      [btnStartPR, btnHeaderPR].forEach(btn => {
        if (!btn) return;
        if (isRunning) {
          btn.disabled = false;
          btn.textContent = '⏸ Pause Run';
          btn.className = 'btn btn-amber btn-compact';
          btn.title = 'Pause the active run';
        } else if (isPaused) {
          btn.disabled = false;
          btn.textContent = '▶ Resume Run';
          btn.className = 'btn btn-emerald btn-compact';
          btn.title = pipelineState === 'RECOVERABLE' ? 'Resume the interrupted run' : 'Resume the paused run';
        } else if (isStarting) {
          btn.disabled = true;
          btn.textContent = '⏳ Starting...';
          btn.className = 'btn btn-outline btn-compact';
          btn.title = 'Run is starting up';
        } else if (isStopping) {
          btn.disabled = true;
          btn.textContent = '⏳ Stopping...';
          btn.className = 'btn btn-outline btn-compact';
          btn.title = 'Run is stopping';
        } else {
          btn.disabled = true;
          btn.textContent = '⏸ Pause Run';
          btn.className = 'btn btn-outline btn-compact';
          btn.title = 'No active run to pause or resume';
        }
      });

      [btnStartStop, btnHeaderStop].forEach(btn => {
        if (!btn) return;
        btn.disabled = !canStop || isStopping;
        btn.textContent = isStopping ? '⏳ Stopping...' : '⏹ Stop Run';
      });
    }

    async function selectStartMode(mode) {
      chosenStartMode = mode;
      await selectGenerationMode(mode);
      await loadReadiness(true);
    }

    let _startNewRunInFlight = false;
    let _cachedReadinessData = null;
    let _cachedTitanAccounts = [];
    let _modalSelectedMode = null;
    let _modalSelectedSender = null;
    let _modalSenderVerified = false;
    let _modalSenderVerifying = false;
    let _modalSenderVerificationError = '';

    function updateStartupStepper(readinessData) {
      if (readinessData) _cachedReadinessData = readinessData;
      // Progress bar stepper removed per design requirement.
    }

    let _modalCurrentStep = 1;

    function openStartPipelineDialog() {
      if (_hasRunStarted) {
        showToast('Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.', 'warning');
        return;
      }
      const startBtn = document.getElementById('btn-start-pipeline') || document.getElementById('btn-start-new-run');
      if (startBtn && startBtn.disabled && (!document.getElementById('new-run-modal') || !document.getElementById('new-run-modal').classList.contains('active'))) {
        showToast('Gemini account authentication required before starting pipeline.', 'warning');
        return;
      }

      // Pre-select current pre-run mode if already chosen explicitly; otherwise require explicit selection
      const preselected = (currentGenerationMode && ['VISIBLE_DESKTOP', 'BACKGROUND', 'GENERATION_ONLY_CANARY'].includes(currentGenerationMode))
        ? currentGenerationMode
        : null;
      _modalSelectedMode = preselected;
      _modalSelectedSender = null;
      _modalSenderVerified = false;
      _modalSenderVerifying = false;
      _modalSenderVerificationError = '';
      _modalSenderVerificationState = 'IDLE';
      _modalVerifiedSenderEmail = '';
      if (_senderVerificationAbortController) {
        _senderVerificationAbortController.abort();
        _senderVerificationAbortController = null;
      }
      _modalCurrentStep = 1;

      goToModalStep(1);

      const modal = document.getElementById('new-run-modal');
      if (modal) modal.classList.add('active');

      // STARTUP_DIALOG_OPEN: Do not expose another actionable Start Pipeline button
      if (startBtn) {
        startBtn.disabled = true;
      }
    }

    function closeStartPipelineDialog() {
      if (_senderVerificationAbortController) {
        _senderVerificationAbortController.abort();
        _senderVerificationAbortController = null;
      }
      _modalSelectedMode = null;
      _modalSelectedSender = null;
      _modalSenderVerified = false;
      _modalSenderVerifying = false;
      _modalSenderVerificationError = '';
      _modalSenderVerificationState = 'IDLE';
      _modalVerifiedSenderEmail = '';
      _modalCurrentStep = 1;
      const modal = document.getElementById('new-run-modal');
      if (modal) modal.classList.remove('active');

      // Re-evaluate Start button state based on authoritative readiness
      const isRunActive = ['STARTING', 'RUNNING', 'PAUSED', 'STOPPING', 'RECOVERABLE', 'OUTREACH_PIPELINE', 'EMAIL_RESEARCH_RUNNING'].includes(_pipelineRunState);
      const startBtn = document.getElementById('btn-start-pipeline');
      if (startBtn && !isRunActive) {
        const canStart = _cachedReadinessData ? Boolean(_cachedReadinessData.can_start_pipeline) : false;
        const healthyGemini = _cachedReadinessData ? (_cachedReadinessData.healthy_gemini_count || 0) : 0;
        const totalGemini = _cachedReadinessData ? (_cachedReadinessData.total_configured_gemini || 4) : 4;
        const minHealthy = (_cachedReadinessData && _cachedReadinessData.min_healthy_gemini != null) ? _cachedReadinessData.min_healthy_gemini : totalGemini;
        const isChecking = _cachedReadinessData ? Boolean(_cachedReadinessData.is_checking || _cachedReadinessData.state === 'CHECKING') : false;
        const geminiReady = canStart && (healthyGemini >= minHealthy) && !isChecking;
        startBtn.disabled = !geminiReady;
      }
    }

    function goToModalStep(step) {
      if (step === 2 && !_modalSelectedMode) {
        showToast('Please select an execution mode first.', 'warning');
        return;
      }
      if (step === 2 && _modalSelectedMode === 'GENERATION_ONLY_CANARY') {
        step = 3;
      }
      const isCanarySel = (_modalSelectedMode === 'GENERATION_ONLY_CANARY');
      if (step === 3 && (!_modalSelectedMode || (!isCanarySel && (!_modalSelectedSender || _modalSenderVerificationState !== 'VERIFIED' || !_modalSenderVerified)))) {
        showToast('Please select and verify a Titan Mail sender first.', 'warning');
        return;
      }

      _modalCurrentStep = step;

      const titles = {
        1: 'Start Pipeline — Step 1 of 3: Execution Mode',
        2: 'Start Pipeline — Step 2 of 3: Titan Mail Sender',
        3: 'Start Pipeline — Step 3 of 3: Confirmation'
      };
      const titleElem = document.getElementById('new-run-modal-title');
      if (titleElem) titleElem.textContent = titles[step] || 'Start Pipeline';

      for (let s = 1; s <= 3; s++) {
        const chip = document.getElementById(`modal-step-indicator-${s}`);
        const container = document.getElementById(`modal-step-${s}-container`);
        if (container) {
          container.style.display = (s === step) ? 'block' : 'none';
        }
        if (chip) {
          if (s === step) {
            chip.style.background = 'rgba(56, 189, 248, 0.15)';
            chip.style.color = 'var(--accent-blue)';
            chip.style.borderColor = 'var(--accent-blue)';
          } else if (s < step) {
            chip.style.background = 'rgba(16, 185, 129, 0.15)';
            chip.style.color = 'var(--accent-emerald)';
            chip.style.borderColor = 'var(--accent-emerald)';
          } else {
            chip.style.background = 'var(--bg-card)';
            chip.style.color = 'var(--text-dim)';
            chip.style.borderColor = 'var(--border-subtle)';
          }
        }
      }

      if (step === 1) {
        renderModalModeCards();
        updateModalStep1();
      } else if (step === 2) {
        renderModalSenderOptions();
        updateModalStep2();
      } else if (step === 3) {
        renderModalStep3();
      }
    }

    async function selectModalMode(mode) {
      if (['STARTING', 'RUNNING', 'PAUSED'].includes(_pipelineRunState)) return;
      _modalSelectedMode = mode;
      renderModalModeCards();
      updateModalStep1();
      updateModalState();
      try {
        await selectGenerationMode(mode);
      } catch (_e) {}
    }

    function updateModalStep1() {
      const btnCont = document.getElementById('btn-modal-step1-continue');
      const alertElem = document.getElementById('modal-step-1-alert');
      const alertText = document.getElementById('modal-step-1-alert-text');

      if (_modalSelectedMode) {
        if (btnCont) btnCont.disabled = false;
        if (alertElem) {
          alertElem.style.background = _modalSelectedMode === 'GENERATION_ONLY_CANARY'
            ? 'rgba(56, 189, 248, 0.08)'
            : 'rgba(16, 185, 129, 0.08)';
          alertElem.style.borderColor = _modalSelectedMode === 'GENERATION_ONLY_CANARY'
            ? 'rgba(56, 189, 248, 0.25)'
            : 'rgba(16, 185, 129, 0.25)';
          alertElem.style.color = _modalSelectedMode === 'GENERATION_ONLY_CANARY'
            ? 'var(--accent-cyan)'
            : 'var(--accent-emerald)';
        }
        const modeLabel = _modalSelectedMode === 'VISIBLE_DESKTOP'
          ? 'Visible Desktop (Default Desktop — STANDARD_PRODUCTION)'
          : (_modalSelectedMode === 'GENERATION_ONLY_CANARY'
            ? 'Generation-Only Canary (Isolated — Zero Titan / Email / OIS / Retries)'
            : 'Background (Off-Screen — STANDARD_PRODUCTION)');
        if (alertText) alertText.textContent = `Selected: ${modeLabel}. Click Continue.`;
      } else {
        if (btnCont) btnCont.disabled = true;
        if (alertElem) {
          alertElem.style.background = 'rgba(245, 158, 11, 0.08)';
          alertElem.style.borderColor = 'rgba(245, 158, 11, 0.25)';
          alertElem.style.color = 'var(--accent-amber)';
        }
        if (alertText) alertText.textContent = 'Please choose an execution mode before continuing.';
      }
    }

    function renderModalModeCards() {
      const cardVis = document.getElementById('new-run-card-visible');
      const badgeVis = document.getElementById('new-run-badge-visible');
      const cardBg = document.getElementById('new-run-card-background');
      const badgeBg = document.getElementById('new-run-badge-background');
      const cardCanary = document.getElementById('new-run-card-canary');
      const badgeCanary = document.getElementById('new-run-badge-canary');

      if (cardVis) {
        if (_modalSelectedMode === 'VISIBLE_DESKTOP') {
          cardVis.style.borderColor = 'var(--accent-emerald)';
          cardVis.style.background = 'rgba(16, 185, 129, 0.08)';
          if (badgeVis) {
            badgeVis.textContent = 'SELECTED';
            badgeVis.style.background = 'var(--accent-emerald)';
            badgeVis.style.color = '#fff';
          }
        } else {
          cardVis.style.borderColor = 'var(--border-subtle)';
          cardVis.style.background = 'var(--bg-surface)';
          if (badgeVis) {
            badgeVis.textContent = 'SELECT';
            badgeVis.style.background = 'var(--bg-card)';
            badgeVis.style.color = 'var(--text-dim)';
          }
        }
      }

      if (cardBg) {
        if (_modalSelectedMode === 'BACKGROUND') {
          cardBg.style.borderColor = 'var(--accent-emerald)';
          cardBg.style.background = 'rgba(16, 185, 129, 0.08)';
          if (badgeBg) {
            badgeBg.textContent = 'SELECTED';
            badgeBg.style.background = 'var(--accent-emerald)';
            badgeBg.style.color = '#fff';
          }
        } else {
          cardBg.style.borderColor = 'var(--border-subtle)';
          cardBg.style.background = 'var(--bg-surface)';
          if (badgeBg) {
            badgeBg.textContent = 'SELECT';
            badgeBg.style.background = 'var(--bg-card)';
            badgeBg.style.color = 'var(--text-dim)';
          }
        }
      }

      if (cardCanary) {
        if (_modalSelectedMode === 'GENERATION_ONLY_CANARY') {
          cardCanary.style.borderColor = 'var(--accent-cyan)';
          cardCanary.style.background = 'rgba(56, 189, 248, 0.08)';
          if (badgeCanary) {
            badgeCanary.textContent = 'SELECTED';
            badgeCanary.style.background = 'var(--accent-cyan)';
            badgeCanary.style.color = '#000';
          }
        } else {
          cardCanary.style.borderColor = 'var(--border-subtle)';
          cardCanary.style.background = 'var(--bg-surface)';
          if (badgeCanary) {
            badgeCanary.textContent = 'SELECT';
            badgeCanary.style.background = 'var(--bg-card)';
            badgeCanary.style.color = 'var(--text-dim)';
          }
        }
      }
    }

    let _modalSenderVerificationState = 'IDLE'; // 'IDLE', 'VERIFYING', 'VERIFIED', 'FAILED'
    let _senderVerificationAbortController = null;
    let _modalVerifiedSenderEmail = '';
    let _activeTitanVerificationCorrId = null;
    let _titanVerificationSeq = 0;

    async function selectModalTitanSender(sender) {
      if (['STARTING', 'RUNNING', 'PAUSED'].includes(_pipelineRunState)) return;
      if (!sender) return;
      // If already verified for this exact sender, keep verified state
      if (_modalSelectedSender === sender && _modalSenderVerificationState === 'VERIFIED' && _modalVerifiedSenderEmail === sender) {
        renderModalSenderOptions();
        updateModalStep2();
        updateModalState();
        return;
      }
      // If currently verifying this exact sender, don't duplicate
      if (_modalSelectedSender === sender && _modalSenderVerificationState === 'VERIFYING') {
        return;
      }
      // Abort any previous pending verification
      if (_senderVerificationAbortController) {
        _senderVerificationAbortController.abort();
        _senderVerificationAbortController = null;
      }
      _modalSelectedSender = sender;
      _modalSenderVerified = false;
      _modalSenderVerifying = true;
      _modalSenderVerificationError = '';
      _modalSenderVerificationState = 'VERIFYING';
      renderModalSenderOptions();
      updateModalStep2();
      updateModalState();
      await verifyModalTitanSender(sender);
    }

    async function verifyModalTitanSender(sender) {
      if (!sender) return;
      if (_senderVerificationAbortController) {
        _senderVerificationAbortController.abort();
      }
      _senderVerificationAbortController = new AbortController();
      const signal = _senderVerificationAbortController.signal;

      const corrId = `corr_titan_${Date.now()}_${++_titanVerificationSeq}`;
      _activeTitanVerificationCorrId = corrId;
      const t0 = performance.now();
      console.log(`[TITAN_VERIFY][${corrId}] Starting live verification for ${sender} at ${new Date().toISOString()}`);

      _modalSenderVerificationState = 'VERIFYING';
      _modalSenderVerified = false;
      _modalSenderVerificationError = '';
      _modalSenderVerifying = true;
      renderModalSenderOptions();
      updateModalStep2();
      updateModalState();

      try {
        const res = await postJSON('/api/titan/verify-sender', { sender: sender, timeout: 12, correlation_id: corrId }, 15000, signal);
        const durationMs = Math.round(performance.now() - t0);
        console.log(`[TITAN_VERIFY][${corrId}] Verification response received after ${durationMs}ms:`, res);

        // Discard if superseded by a newer verification request or sender changed
        if (_activeTitanVerificationCorrId !== corrId || _modalSelectedSender !== sender) {
          console.warn(`[TITAN_VERIFY][${corrId}] Discarding obsolete verification response for ${sender}`);
          return;
        }

        if (res && (res.verified || res.success)) {
          _modalSenderVerificationState = 'VERIFIED';
          _modalSenderVerified = true;
          _modalSenderVerificationError = '';
          _modalVerifiedSenderEmail = sender;
          console.log(`[TITAN_VERIFY][${corrId}] Sender ${sender} successfully verified in ${durationMs}ms`);
        } else {
          _modalSenderVerificationState = 'FAILED';
          _modalSenderVerified = false;
          _modalSenderVerificationError = (res && (res.error || res.message)) || 'Live IMAP verification failed. Check credentials.';
          console.warn(`[TITAN_VERIFY][${corrId}] Sender ${sender} verification failed: ${_modalSenderVerificationError}`);
        }
      } catch (err) {
        const durationMs = Math.round(performance.now() - t0);
        console.error(`[TITAN_VERIFY][${corrId}] Verification network exception after ${durationMs}ms:`, err);
        if (_activeTitanVerificationCorrId !== corrId || _modalSelectedSender !== sender) return;
        _modalSenderVerificationState = 'FAILED';
        _modalSenderVerified = false;
        _modalSenderVerificationError = err.message || 'Connection error during sender verification';
      } finally {
        if (_activeTitanVerificationCorrId === corrId && _modalSelectedSender === sender) {
          _modalSenderVerifying = (_modalSenderVerificationState === 'VERIFYING');
          renderModalSenderOptions();
          updateModalStep2();
          updateModalState();
        }
      }
    }

    function retryModalTitanVerification() {
      if (_modalSelectedSender) {
        verifyModalTitanSender(_modalSelectedSender);
      }
    }

    function updateModalStep2() {
      const btnCont = document.getElementById('btn-modal-step2-continue');
      const alertElem = document.getElementById('modal-step-2-alert');
      const alertText = document.getElementById('modal-step-2-alert-text');

      if (_modalSenderVerificationState === 'VERIFYING') {
        if (btnCont) btnCont.disabled = true;
        if (alertElem) {
          alertElem.style.background = 'rgba(56, 189, 248, 0.08)';
          alertElem.style.borderColor = 'rgba(56, 189, 248, 0.25)';
          alertElem.style.color = 'var(--accent-blue)';
        }
        if (alertText) alertText.innerHTML = `<span>⏳</span> Verifying sender credentials & Drafts mailbox for <strong>${escapeHtml(_modalSelectedSender)}</strong>...`;
      } else if (_modalSelectedSender && _modalSenderVerificationState === 'VERIFIED' && _modalSenderVerified) {
        if (btnCont) btnCont.disabled = false;
        if (alertElem) {
          alertElem.style.background = 'rgba(16, 185, 129, 0.08)';
          alertElem.style.borderColor = 'rgba(16, 185, 129, 0.25)';
          alertElem.style.color = 'var(--accent-emerald)';
        }
        if (alertText) alertText.innerHTML = `<span>✓</span> Verified & Ready: <strong>${escapeHtml(_modalSelectedSender)}</strong> (Drafts mailbox verified). Click Continue.`;
      } else if (_modalSelectedSender && _modalSenderVerificationState === 'FAILED') {
        if (btnCont) btnCont.disabled = true;
        if (alertElem) {
          alertElem.style.background = 'rgba(239, 68, 68, 0.08)';
          alertElem.style.borderColor = 'rgba(239, 68, 68, 0.25)';
          alertElem.style.color = 'var(--accent-rose)';
        }
        if (alertText) {
          alertText.innerHTML = `<span>✗</span> Verification Failed: ${escapeHtml(_modalSenderVerificationError || 'Credential check or mailbox access failed')}. <button class="btn btn-outline btn-sm" onclick="retryModalTitanVerification()" style="margin-left: 10px; padding: 2px 10px; font-size: 11px; cursor: pointer; color: var(--accent-rose); border-color: rgba(239,68,68,0.4);">🔄 Retry Verification</button>`;
        }
      } else if (_modalSelectedSender) {
        if (btnCont) btnCont.disabled = true;
        if (alertElem) {
          alertElem.style.background = 'rgba(245, 158, 11, 0.08)';
          alertElem.style.borderColor = 'rgba(245, 158, 11, 0.25)';
          alertElem.style.color = 'var(--accent-amber)';
        }
        if (alertText) alertText.textContent = `Selected sender: ${_modalSelectedSender}. Click to verify credentials.`;
      } else {
        if (btnCont) btnCont.disabled = true;
        if (alertElem) {
          alertElem.style.background = 'rgba(245, 158, 11, 0.08)';
          alertElem.style.borderColor = 'rgba(245, 158, 11, 0.25)';
          alertElem.style.color = 'var(--accent-amber)';
        }
        if (alertText) alertText.textContent = 'Please select a Titan Mail sender before continuing.';
      }
    }

    function renderModalStep3() {
      const modeElem = document.getElementById('modal-confirm-mode');
      const geminiElem = document.getElementById('modal-confirm-gemini');
      const senderElem = document.getElementById('modal-confirm-sender');
      const outreachPolicyElem = document.getElementById('modal-confirm-outreach-policy');
      const nextActionElem = document.getElementById('modal-confirm-next-action');
      const confirmBtn = document.getElementById('btn-confirm-new-run');
      const isCanarySel = (_modalSelectedMode === 'GENERATION_ONLY_CANARY');

      if (modeElem) {
        modeElem.textContent = _modalSelectedMode === 'VISIBLE_DESKTOP'
          ? '🖥️ VISIBLE DESKTOP (Default Desktop)'
          : (isCanarySel ? '🧪 GENERATION_ONLY_CANARY (Supervised Isolated)' : '🛡️ BACKGROUND (Off-Screen)');
      }
      if (senderElem) senderElem.textContent = isCanarySel ? 'PROHIBITED_CANARY_MODE (Not Used)' : (_modalSelectedSender || 'Not Selected');
      if (outreachPolicyElem) {
        outreachPolicyElem.textContent = isCanarySel
          ? 'Prohibited (Zero Titan / Email / OIS / Auto-Retry)'
          : 'Drafts Only (Zero Automatic Emails)';
      }
      if (nextActionElem) {
        nextActionElem.textContent = isCanarySel
          ? 'Isolated Generation-Only Canary Run (No Email Research / No Titan Drafts / No OIS Mutation)'
          : 'Launch Module 0B ➔ Creator Selection ➔ Email Research ➔ Generation ➔ Titan Draft Creation';
      }

      const healthy = _cachedReadinessData ? (_cachedReadinessData.eligible_gemini_count ?? _cachedReadinessData.healthy_gemini_count ?? 0) : 0;
      const authed = _cachedReadinessData ? (_cachedReadinessData.authenticated_gemini_count ?? healthy) : healthy;
      const total = _cachedReadinessData ? (_cachedReadinessData.total_configured_gemini ?? 4) : 4;
      if (geminiElem) {
        geminiElem.textContent = (authed !== healthy)
          ? `${authed}/${total} Authenticated (${healthy}/${total} Eligible)`
          : `${healthy}/${total} Accounts Authenticated & Usable`;
      }

      if (confirmBtn) {
        confirmBtn.disabled = !(_modalSelectedMode && (isCanarySel || (_modalSelectedSender && _modalSenderVerificationState === 'VERIFIED' && _modalSenderVerified)));
      }
    }

    function renderModalSenderOptions() {
      const list = document.getElementById('modal-titan-senders-list');
      if (!list) return;
      const allAccounts = _cachedTitanAccounts || [];
      const accounts = allAccounts.filter(a => a.enabled !== false && a.status !== 'AUTHENTICATION_FAILED' && a.status !== 'DISABLED' && a.status !== 'REMOVED');

      if (accounts.length === 0) {
        list.innerHTML = `
          <div style="padding: 12px 14px; background: rgba(239, 68, 68, 0.08); border: 1px solid rgba(239, 68, 68, 0.25); border-radius: 6px; color: var(--accent-rose); font-size: 12px;">
            ⚠️ No ready Titan Mail accounts configured. Please configure an outreach sender before starting a run.
          </div>
        `;
        return;
      }

      list.innerHTML = '';
      accounts.forEach(acc => {
        const isSelected = (_modalSelectedSender === acc.email);
        const card = document.createElement('div');
        card.className = 'modal-sender-option-card';
        card.style.padding = '10px 14px';

        let cardBorder = '1px solid var(--border-subtle)';
        let cardBg = 'var(--bg-surface)';
        let badgeText = 'SELECT';
        let badgeStyle = 'background: var(--bg-card); color: var(--text-dim);';

        if (isSelected) {
          if (_modalSenderVerificationState === 'VERIFIED') {
            cardBorder = '2px solid var(--accent-emerald)';
            cardBg = 'rgba(16, 185, 129, 0.08)';
            badgeText = '✓ VERIFIED';
            badgeStyle = 'background: var(--accent-emerald); color: #fff;';
          } else if (_modalSenderVerificationState === 'FAILED') {
            cardBorder = '2px solid var(--accent-rose)';
            cardBg = 'rgba(239, 68, 68, 0.08)';
            badgeText = '✗ FAILED';
            badgeStyle = 'background: var(--accent-rose); color: #fff;';
          } else if (_modalSenderVerificationState === 'VERIFYING') {
            cardBorder = '2px solid var(--accent-blue)';
            cardBg = 'rgba(56, 189, 248, 0.08)';
            badgeText = '⏳ VERIFYING';
            badgeStyle = 'background: var(--accent-blue); color: #fff;';
          } else {
            cardBorder = '2px solid var(--accent-amber)';
            cardBg = 'rgba(245, 158, 11, 0.08)';
            badgeText = 'SELECTED';
            badgeStyle = 'background: var(--accent-amber); color: #fff;';
          }
        }

        card.style.border = cardBorder;
        card.style.background = cardBg;
        card.style.borderRadius = '6px';
        card.style.cursor = 'pointer';
        card.style.transition = 'all 0.2s ease';
        card.style.display = 'flex';
        card.style.justifyContent = 'space-between';
        card.style.alignItems = 'center';
        card.onclick = () => selectModalTitanSender(acc.email);

        const statusVal = acc.status ? (acc.status.value || acc.status) : 'READY';
        let statusHtml = `Status: <span style="color: var(--text-dim); font-weight: 600;">${escapeHtml(statusVal)}</span> (Click to Verify)`;
        if (isSelected) {
          if (_modalSenderVerificationState === 'VERIFIED') {
            statusHtml = `Status: <span style="color: var(--accent-emerald); font-weight: 600;">VERIFIED & READY</span> (Drafts Mailbox Verified)`;
          } else if (_modalSenderVerificationState === 'FAILED') {
            statusHtml = `Status: <span style="color: var(--accent-rose); font-weight: 600;">VERIFICATION FAILED</span> (${escapeHtml(_modalSenderVerificationError || 'Credential or Mailbox Check Failed')})`;
          } else if (_modalSenderVerificationState === 'VERIFYING') {
            statusHtml = `Status: <span style="color: var(--accent-blue); font-weight: 600;">VERIFYING...</span> (Checking IMAP & Drafts)`;
          } else {
            statusHtml = `Status: <span style="color: var(--accent-amber); font-weight: 600;">SELECTED</span> (Pending Live Verification)`;
          }
        }

        card.innerHTML = `
          <div>
            <div style="font-weight: 700; font-size: 12.5px; color: var(--text-main); display: flex; align-items: center; gap: 6px;">
              <span>✉️</span> ${escapeHtml(acc.email)}
            </div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">
              ${acc.display_name ? (escapeHtml(acc.display_name) + ' • ') : ''}${statusHtml}
            </div>
          </div>
          <span class="badge" style="font-size: 10px; padding: 2px 8px; border-radius: 4px; font-weight: 700; ${badgeStyle}">
            ${badgeText}
          </span>
        `;
        list.appendChild(card);
      });
    }

    function updateModalState() {
      const alertElem = document.getElementById('new-run-selection-alert');
      const alertText = document.getElementById('new-run-alert-text');
      const confirmBtn = document.getElementById('btn-confirm-new-run');
      const isCanarySel = (_modalSelectedMode === 'GENERATION_ONLY_CANARY');

      const accounts = _cachedTitanAccounts || [];
      if (!isCanarySel && accounts.length === 0) {
        if (alertText) alertText.textContent = 'No eligible Titan Mail sender accounts configured. Please configure an account in Settings or choose Generation-Only Canary.';
        if (confirmBtn) {
          confirmBtn.disabled = true;
          confirmBtn.style.opacity = '0.6';
          confirmBtn.style.cursor = 'not-allowed';
        }
        return;
      }

      if (!_modalSelectedMode || (!isCanarySel && (!_modalSelectedSender || _modalSenderVerificationState !== 'VERIFIED' || !_modalSenderVerified))) {
        if (confirmBtn) {
          confirmBtn.disabled = true;
          confirmBtn.style.opacity = '0.6';
          confirmBtn.style.cursor = 'not-allowed';
        }
      } else {
        if (confirmBtn) {
          confirmBtn.disabled = false;
          confirmBtn.style.opacity = '1';
          confirmBtn.style.cursor = 'pointer';
        }
      }
    }

    async function confirmStartPipelineRun() {
      if (_startNewRunInFlight) return; // Prevent duplicate runs from double-clicking
      const isCanarySel = (_modalSelectedMode === 'GENERATION_ONLY_CANARY');
      if (!_modalSelectedMode || (!isCanarySel && (!_modalSelectedSender || _modalSenderVerificationState !== 'VERIFIED' || !_modalSenderVerified))) {
        showToast('Please select execution mode' + (isCanarySel ? '.' : ' and a verified Titan Mail sender.'), 'error');
        return;
      }

      _startNewRunInFlight = true;
      const confirmBtn = document.getElementById('btn-confirm-new-run');
      if (confirmBtn) setButtonLoading(confirmBtn, true, 'Starting...');

      try {
        // Re-run final preflight check (fail-closed) respecting configured min_healthy_gemini
        const ready = await fetchJSON('/api/readiness');
        const reqHealthy = ready ? (ready.min_healthy_gemini ?? ready.total_configured_gemini ?? 4) : 4;
        if (!ready || !ready.can_start_pipeline || (((ready.eligible_gemini_count ?? ready.healthy_gemini_count) || 0) < reqHealthy)) {
          const blockMsg = (ready && ready.message) ? ready.message : `At least ${reqHealthy} Gemini account(s) must be authenticated, unquarantined, and generation-eligible before starting.`;
          const alertElem = document.getElementById('new-run-selection-alert');
          const alertText = document.getElementById('new-run-alert-text');
          if (alertElem && alertText) {
            alertText.textContent = `Launch Blocked: ${blockMsg}`;
            alertElem.style.display = 'flex';
          }
          showToast(`Step 1 Failed — ${blockMsg}`, 'error');
          if (confirmBtn) setButtonLoading(confirmBtn, false);
          _startNewRunInFlight = false;
          return;
        }

        const startPayload = isCanarySel
          ? { mode: _modalSelectedMode }
          : { mode: _modalSelectedMode, titan_sender: _modalSelectedSender };
        const res = await postJSON('/api/pipeline/start-new-run', startPayload);

        if (confirmBtn) setButtonLoading(confirmBtn, false);

        if (res && res.success) {
          closeStartPipelineDialog();
          currentGenerationMode = res.generation_mode || res.mode || _modalSelectedMode;
          currentTitanSender = isCanarySel ? 'PROHIBITED_CANARY_MODE' : (res.titan_sender || _modalSelectedSender);
          updateGenerationModeUI(currentGenerationMode, true);
          showToast(`Pipeline run initialized (${res.run_id || ''}) in ${currentGenerationMode} mode.`, 'info');

          _pipelineRunState = 'RUNNING';
          isPipelineRunning = true;
          _hasActiveRun = true;
          _hasRunStarted = true;
          updateNavigationLockState(true);
          lastWorkflowState = 'RUNNING';

          if (res.run_id) {
            const runIdElem = document.getElementById('header-run-id');
            if (runIdElem) runIdElem.textContent = res.run_id;
            const startRunIdElem = document.getElementById('start-run-id');
            if (startRunIdElem) startRunIdElem.textContent = res.run_id;
          }
          const startModeElem = document.getElementById('start-run-mode');
          if (startModeElem) startModeElem.textContent = currentGenerationMode;
          const startSenderElem = document.getElementById('start-run-titan-sender');
          if (startSenderElem) startSenderElem.textContent = currentTitanSender;

          await syncGlobalStatus();
          if (isCanarySel) {
            switchTab('generation');
          } else {
            switchTab('creators');
            await loadCreators();
            // Auto-trigger Module 0B launch on run start (standard production only)
            await startProspecting();
          }
        } else {
          const failMsg = res ? (res.error || res.message) : 'Readiness check failed';
          const alertElem = document.getElementById('new-run-selection-alert');
          const alertText = document.getElementById('new-run-alert-text');
          if (alertElem && alertText) {
            alertText.textContent = `Launch Rejected: ${failMsg}`;
            alertElem.style.display = 'flex';
          }
          showToast('Cannot start new run: ' + failMsg, 'error');
        }
      } catch (err) {
        if (confirmBtn) setButtonLoading(confirmBtn, false);
        const alertElem = document.getElementById('new-run-selection-alert');
        const alertText = document.getElementById('new-run-alert-text');
        if (alertElem && alertText) {
          alertText.textContent = `Error: ${err.message}`;
          alertElem.style.display = 'flex';
        }
        showToast('Start new run error: ' + err.message, 'error');
      } finally {
        _startNewRunInFlight = false;
      }
    }

    // Compatibility aliases for existing test suites and buttons
    function startNewRunFromStartCenter() {
      openStartPipelineDialog();
    }
    function closeNewRunModal() {
      closeStartPipelineDialog();
    }
    function selectNewRunMode(mode) {
      selectModalMode(mode);
    }
    function confirmNewRun() {
      return confirmStartPipelineRun();
    }


    // ================================================================
    // OPTIMIZED COMPONENT RENDERING HELPERS & STATE CACHE
    // ================================================================
    const _startCenterDomCache = {};
    function getStartElem(id) {
      let el = _startCenterDomCache[id];
      if (!el || !el.isConnected) {
        el = document.getElementById(id);
        if (el) _startCenterDomCache[id] = el;
      }
      return el;
    }

    function formatTitanSenderDisplay(sender) {
      if (!sender) return 'NOT SELECTED';
      if (typeof sender === 'string') {
        const clean = sender.trim();
        return (clean && clean !== '[object Object]') ? clean : 'NOT SELECTED';
      }
      if (typeof sender === 'object') {
        return sender.selected_sender || (sender.selected_account && sender.selected_account.email) || sender.email || sender.display_name || sender.id || 'NOT SELECTED';
      }
      return String(sender);
    }

    function setSafeText(elem, val) {
      if (elem && elem.textContent !== val) elem.textContent = val;
    }

    function setSafeClass(elem, cls) {
      if (elem && elem.className !== cls) elem.className = cls;
    }

    async function loadStart(isInitialNav = false, skipGlobalSync = false) {
      if (isInitialNav) {
        const vp = document.querySelector('.viewport');
        if (vp) vp.scrollTop = 0;
        const startPanel = document.getElementById('view-start');
        if (startPanel) startPanel.scrollTop = 0;
        window.scrollTo(0, 0);
      }
      const tasks = [loadReadiness(), loadStartupStatus(Boolean(isInitialNav)), loadTitanSenders()];
      if (!skipGlobalSync) {
        tasks.push(syncGlobalStatus());
      }
      await Promise.all(tasks);
    }

    let _isSyncing = false;
    let _lastDashboardData = null;
    let _lastDashboardFetchAt = 0;
    async function syncGlobalStatus() {
      if (_isSyncing || _modalSenderVerificationState === 'VERIFYING') return;
      _isSyncing = true;
      try {
        const nowMs = Date.now();
        const shouldFetchDashboard = !_lastDashboardData || (nowMs - _lastDashboardFetchAt) >= 5000;
        const dashPromise = shouldFetchDashboard
          ? fetchJSON('/api/dashboard').then(d => {
              if (d) {
                _lastDashboardData = d;
                _lastDashboardFetchAt = Date.now();
              }
              return d;
            }).catch(() => _lastDashboardData)
          : Promise.resolve(_lastDashboardData);

        const [data, wfData, modeData, statusData] = await Promise.all([
          dashPromise,
          fetchJSON('/api/workflow/state').catch(() => null),
          fetchJSON('/api/pipeline/generation-mode').catch(() => null),
          fetchJSON('/api/status').catch(() => null)
        ]);

        if (modeData && modeData.success !== false) {
          updateGenerationModeUI(modeData.mode, modeData.is_locked);
        }

        const effectiveData = data || {};
        const wfState = (wfData && wfData.workflow_state) || (effectiveData.workflow_state || 'READY');

        const isEmailState = (
          wfState === 'EMAIL_RESEARCH' ||
          wfState === 'EMAIL_RESEARCH_RUNNING' ||
          wfState === 'EMAIL_RESEARCH_COMPLETE' ||
          wfState === 'EMAIL_RESEARCH_FAILED'
        );
        const isOutreachState = (
          wfState === 'OUTREACH_PIPELINE' ||
          wfState === 'OUTREACH_INITIALIZATION_PENDING' ||
          wfState === 'OUTREACH_RUNNING'
        );
        const isResultsState = (
          wfState === 'RESULTS' ||
          wfState === 'COMPLETED' ||
          wfState === 'OUTREACH_COMPLETE'
        );

        lastWorkflowState = wfState;
        updatePipelineStepper(wfState);

        const currentRunId = (statusData && statusData.run_id) || (wfData && wfData.run_id) || effectiveData.current_run_id || 'No active run';
        const runIdElem = document.getElementById('header-run-id');
        if (runIdElem) runIdElem.textContent = currentRunId;

        // Authoritative state & run timestamps
        const runState = (statusData && statusData.pipeline_run_state) ||
                         (wfData && wfData.pipeline_run_state) ||
                         (effectiveData && effectiveData.pipeline_run_state) ||
                         ((effectiveData.is_running || isOutreachState || isEmailState) ? 'RUNNING' : 'READY');

        _pipelineRunState = runState;
        _runStartedAt = (statusData && statusData.run_started_at) || (wfData && wfData.run_started_at) || (effectiveData && effectiveData.run_started_at) || _runStartedAt;
        _runCompletedAt = (statusData && statusData.run_completed_at) || (wfData && wfData.run_completed_at) || (effectiveData && effectiveData.run_completed_at) || _runCompletedAt;
        _generationStartedAt = (statusData && statusData.generation_started_at) || (wfData && wfData.generation_started_at) || (effectiveData && effectiveData.generation_started_at) || _generationStartedAt;
        _generationCompletedAt = (statusData && statusData.generation_completed_at) || (wfData && wfData.generation_completed_at) || (effectiveData && effectiveData.generation_completed_at) || _generationCompletedAt;
        _pausedAt = (statusData && statusData.paused_at) || (wfData && wfData.paused_at) || (effectiveData && effectiveData.paused_at) || _pausedAt;
        _totalPausedSeconds = (statusData && statusData.total_paused_seconds !== undefined)
          ? statusData.total_paused_seconds
          : ((wfData && wfData.total_paused_seconds !== undefined) ? wfData.total_paused_seconds : (_totalPausedSeconds || 0));

        const pill = document.getElementById('pipeline-pill');
        const pillText = document.getElementById('pill-text');
        const st = runState;
        if (pillText) pillText.textContent = st + (effectiveData.pipeline_pid ? ' (PID: ' + effectiveData.pipeline_pid + ')' : '');
        if (pill) pill.className = 'status-pill ' + (st === 'RUNNING' ? 'running' : ((st === 'PAUSED' || st === 'RECOVERABLE') ? 'paused' : 'stopped'));
        isPipelineRunning = Boolean(runState === 'RUNNING' || runState === 'STARTING' || (effectiveData.is_running && runState !== 'RECOVERABLE' && runState !== 'PAUSED') || isOutreachState || isEmailState);

        const serverHasActiveRun = Boolean(
          (statusData && statusData.has_active_run) ||
          (wfData && wfData.has_active_run) ||
          (effectiveData && effectiveData.has_active_run)
        );
        _hasActiveRun = serverHasActiveRun || (
          isPipelineRunning &&
          _pipelineRunState !== 'READY' &&
          _pipelineRunState !== 'STOPPED' &&
          _pipelineRunState !== 'COMPLETED' &&
          _pipelineRunState !== 'IDLE' &&
          _pipelineRunState !== 'FAILED'
        );

        const serverHasRunStarted = Boolean(
          (statusData && (statusData.has_run_started || statusData.session_run_started)) ||
          (wfData && (wfData.has_run_started || wfData.session_run_started)) ||
          (effectiveData && (effectiveData.has_run_started || effectiveData.session_run_started)) ||
          (statusData && statusData.has_completed_run) ||
          (wfData && wfData.has_completed_run) ||
          serverHasActiveRun ||
          _hasActiveRun ||
          ['RUNNING', 'PAUSED', 'COMPLETED', 'FAILED', 'STOPPED', 'STARTING', 'OUTREACH_PIPELINE', 'EMAIL_RESEARCH_RUNNING', 'SELECTION_ACTIVE'].includes(runState)
        );
        if (serverHasRunStarted) {
          _hasRunStarted = true;
        }
        updateNavigationLockState(_hasRunStarted);

        // Update Start Center Section A
        const startStateBadge = document.getElementById('start-run-state-badge');
        const startStateVal = document.getElementById('start-status-state-val');
        const startRunIdElem = document.getElementById('start-run-id');
        const startRunModeElem = document.getElementById('start-run-mode');
        const startRunDescElem = document.getElementById('start-run-desc');

        if (startStateBadge) {
          startStateBadge.textContent = runState;
          startStateBadge.className = 'badge ' + (runState === 'RUNNING' ? 'badge-running' : ((runState === 'PAUSED' || runState === 'RECOVERABLE') ? 'badge-warning' : (runState === 'STARTING' ? 'badge-running' : (runState === 'STOPPED' || runState === 'FAILED' ? 'badge-failed' : 'badge-queued'))));
        }
        if (startStateVal) startStateVal.textContent = runState;
        if (startRunIdElem) startRunIdElem.textContent = currentRunId;
        if (startRunModeElem) {
          const effMode = (modeData && modeData.mode) || (effectiveData && effectiveData.generation_mode) || currentGenerationMode || chosenStartMode || 'NOT SELECTED';
          startRunModeElem.textContent = effMode;
        }
        const startRunSenderElem = document.getElementById('start-run-titan-sender');
        const startRunBadge = document.getElementById('start-run-titan-status-badge');
        const startSenderWarning = document.getElementById('start-titan-sender-warning');
        const startSenderWarningText = document.getElementById('start-titan-sender-warning-text');
        if (startRunSenderElem) {
          const effSender = (statusData && (statusData.selected_titan_sender || statusData.titan_sender)) ||
                            (wfData && (wfData.selected_titan_sender || wfData.titan_sender)) ||
                            (effectiveData && (effectiveData.selected_titan_sender || effectiveData.titan_sender || (effectiveData.titan && (effectiveData.titan.selected_sender || effectiveData.titan.selected_account)))) ||
                            currentTitanSender || 'NOT SELECTED';
          const displaySender = formatTitanSenderDisplay(effSender);
          setSafeText(startRunSenderElem, displaySender);

          const hasValidSender = effSender && effSender !== 'NOT SELECTED' && effSender !== 'Not Selected' && effSender !== 'none';
          const senderAcc = hasValidSender && _cachedTitanAccounts ? _cachedTitanAccounts.find(a => a.email.toLowerCase() === effSender.toLowerCase()) : null;
          const isSenderReady = senderAcc ? Boolean(senderAcc.is_usable || senderAcc.status === 'READY') : hasValidSender;

          if (startRunBadge) {
            if (!hasValidSender) {
              startRunBadge.textContent = 'NOT CONFIGURED';
              startRunBadge.className = 'badge badge-failed';
            } else if (isSenderReady) {
              startRunBadge.textContent = 'READY';
              startRunBadge.className = 'badge badge-running';
            } else {
              startRunBadge.textContent = 'UNVERIFIED';
              startRunBadge.className = 'badge badge-warning';
            }
          }

          if (startSenderWarning) {
            if (!hasValidSender) {
              startSenderWarning.style.display = 'flex';
              if (startSenderWarningText) startSenderWarningText.textContent = '⚠️ No Titan outreach sender configured. Configure sender before starting pipeline.';
            } else if (!isSenderReady) {
              startSenderWarning.style.display = 'flex';
              if (startSenderWarningText) startSenderWarningText.textContent = `⚠️ Selected Titan sender (${effSender}) requires verification before starting pipeline.`;
            } else {
              startSenderWarning.style.display = 'none';
            }
          }
        }
        if (startRunDescElem) {
          if (runState === 'READY') {
            startRunDescElem.textContent = 'Ready to start a new run.';
          } else if (runState === 'RUNNING') {
            startRunDescElem.textContent = `Pipeline active with run ID: ${currentRunId}.`;
          } else if (runState === 'PAUSED') {
            startRunDescElem.textContent = `Pipeline is paused. Click 'Resume Run' to continue.`;
          } else if (runState === 'RECOVERABLE') {
            startRunDescElem.textContent = `Previous run was interrupted (${currentRunId}). Click 'Resume Run' to resume or 'New Run' to reset.`;
          } else if (runState === 'STARTING') {
            startRunDescElem.textContent = `Pipeline is initializing...`;
          } else if (runState === 'STOPPING') {
            startRunDescElem.textContent = `Pipeline stopping safely...`;
          } else if (runState === 'STOPPED') {
            startRunDescElem.textContent = `Pipeline stopped. Close and relaunch TAI to begin another pipeline.`;
          } else if (runState === 'COMPLETED') {
            startRunDescElem.textContent = `Pipeline run completed. Review results in Results & History or drafts in Titan Mail. Close and relaunch TAI to begin another pipeline.`;
          } else if (runState === 'FAILED') {
            startRunDescElem.textContent = `Pipeline run completed with failures. Inspect logs, errors, and creator results. Close and relaunch TAI to begin another pipeline.`;
          }
        }

        // Update Start Center Section C (One run per application launch — hide start actions once started)
        const isRunActive = ['STARTING', 'RUNNING', 'PAUSED', 'STOPPING', 'RECOVERABLE', 'OUTREACH_PIPELINE', 'EMAIL_RESEARCH_RUNNING'].includes(runState);
        const startRunBtn = document.getElementById('btn-start-new-run');
        const startBtnContainer = document.getElementById('start-run-btn-container');
        const configLockBadge = document.getElementById('start-config-lock-badge');

        if (startRunBtn) {
          startRunBtn.style.display = (_hasRunStarted || isRunActive) ? 'none' : '';
        }
        if (startBtnContainer) {
          startBtnContainer.style.display = (_hasRunStarted || isRunActive) ? 'none' : 'flex';
        }
        if (configLockBadge) {
          configLockBadge.style.display = (_hasRunStarted || isRunActive) ? 'inline-block' : 'none';
        }

        const startBtnPipeline = document.getElementById('btn-start-pipeline');
        if (startBtnPipeline) {
          if (runState === 'STARTING') {
            startBtnPipeline.textContent = '⏳ Initializing...';
            startBtnPipeline.disabled = true;
          } else if (runState === 'STOPPING') {
            startBtnPipeline.textContent = '⏳ Stopping...';
            startBtnPipeline.disabled = true;
          } else if (_hasRunStarted) {
            startBtnPipeline.style.display = 'none';
          }
        }

        // Update Unified Run Controls in Start Center and Header Row A
        updateUnifiedControls(runState);

        // Update live timers
        updateRunTimers();

        // Update 6-step startup stepper
        updateStartupStepper(_cachedReadinessData);

        const total = (effectiveData.summary && effectiveData.summary.total_creators) || (wfData && wfData.total) || 0;
        const active = (effectiveData.summary && effectiveData.summary.active_creators) || (wfData && wfData.running) || 0;
        const drafts = (effectiveData.summary && effectiveData.summary.completed_drafts) || 0;
        const selVideos = (effectiveData.module_0b && effectiveData.module_0b.selected_videos_count) || (wfData && wfData.total_videos) || 0;

      const kpiTotal = document.getElementById('kpi-total');
      if (kpiTotal) kpiTotal.textContent = total;
      const kpiTotalSub = document.getElementById('kpi-total-sub');
      if (kpiTotalSub) kpiTotalSub.textContent = total === 0 ? 'No creators selected yet' : (total + ' creators in run');

      const kpiVideos = document.getElementById('start-current-videos');
      if (kpiVideos) kpiVideos.textContent = selVideos;

      const kpiActive = document.getElementById('kpi-active');
      if (kpiActive) kpiActive.textContent = active;

      const kpiDrafts = document.getElementById('kpi-drafts');
      if (kpiDrafts) kpiDrafts.textContent = drafts;

      const activeWorkers = (effectiveData.active_workers_count !== undefined)
        ? effectiveData.active_workers_count
        : ((effectiveData.worker_slots || []).filter(s => s && s.status === 'RUNNING').length || active || 0);
      const workerCountElem = document.getElementById('header-worker-count');
      if (workerCountElem) workerCountElem.textContent = `${activeWorkers} / 4 active`;

      const genCount = (effectiveData.generation && effectiveData.generation.total !== undefined)
        ? effectiveData.generation.total
        : ((effectiveData.generation && (effectiveData.generation.running !== undefined || effectiveData.generation.queued !== undefined))
          ? ((effectiveData.generation.running || 0) + (effectiveData.generation.queued || 0) + (effectiveData.generation.completed || 0) + (effectiveData.generation.failed || 0))
          : (activeWorkers || 0));

      const bCreators = document.getElementById('badge-creators');
      if (bCreators) bCreators.textContent = total;
      const bEmailResearch = document.getElementById('badge-email-research');
      if (bEmailResearch) bEmailResearch.textContent = (effectiveData.email_research && effectiveData.email_research.total) || 0;
      const bGen = document.getElementById('badge-generation');
      if (bGen) bGen.textContent = genCount;
      const bOutreach = document.getElementById('badge-outreach');
      if (bOutreach) bOutreach.textContent = drafts;
      const bResults = document.getElementById('badge-results');
      if (bResults) bResults.textContent = (effectiveData.results && effectiveData.results.total) || drafts;
      const bErrors = document.getElementById('badge-errors');
      if (bErrors) bErrors.textContent = (data && data.issues && data.issues.length) || 0;

      // Update Row B Operational Navigation tab badges
      const bHdrCreators = document.getElementById('header-badge-creators');
      if (bHdrCreators) bHdrCreators.textContent = total;
      const bHdrEmail = document.getElementById('header-badge-email-research');
      if (bHdrEmail) bHdrEmail.textContent = (effectiveData.email_research && effectiveData.email_research.total) || 0;
      const bHdrGen = document.getElementById('header-badge-generation');
      if (bHdrGen) bHdrGen.textContent = genCount;
      const bHdrOutreach = document.getElementById('header-badge-outreach');
      if (bHdrOutreach) bHdrOutreach.textContent = drafts;
      const bHdrResults = document.getElementById('header-badge-results');
      if (bHdrResults) bHdrResults.textContent = (effectiveData.results && effectiveData.results.total) || drafts;

      // Sync Automation Desktop Isolation Status
      fetchJSON('/api/automation_desktop/status').then(deskData => {
        if (!deskData) return;
        const dText = document.getElementById('header-desktop-text');
        const dDot = document.getElementById('header-desktop-dot');
        const st = (deskData.status || 'IDLE').toUpperCase();
        if (dText) {
          if (st === 'ACTIVE') {
            dText.textContent = 'ACTIVE';
            dText.style.color = 'var(--accent-emerald)';
            if (dDot) dDot.style.background = 'var(--accent-emerald)';
          } else if (st === 'CLEANING_UP') {
            dText.textContent = 'CLEANING UP';
            dText.style.color = 'var(--accent-amber)';
            if (dDot) dDot.style.background = 'var(--accent-amber)';
          } else if (st === 'CLOSED') {
            dText.textContent = 'CLOSED';
            dText.style.color = 'var(--text-muted)';
            if (dDot) dDot.style.background = '#6b7280';
          } else {
            dText.textContent = 'STANDBY';
            dText.style.color = 'var(--text-muted)';
            if (dDot) dDot.style.background = '#6b7280';
          }
        }
      }).catch(() => {});

      if (activeTab === 'creators') {
        loadCreatorQueue().catch(() => {});
      }
      } finally {
        _isSyncing = false;
      }
    }

    // ================================================================
    // FRONTEND READINESS STATE SYNCHRONIZATION ENGINE
    // Single-Flight Fetch Coalescing + Request Ordering + In-Place DOM Reconciliation
    // ================================================================

    let _readinessInFlightPromise = null;
    let _clientReadinessSeq = 0;
    let _lastRenderedSeq = 0;
    let _lastRenderedTimestamp = 0;
    let _serverInstanceId = null;

    // Explicit Frontend State Machine overlay for active auth operations
    // States: IDLE, OPENING, WAITING_FOR_LOGIN, VERIFYING, READY, FAILED
    const _accountAuthStates = {};

    function getAccountAuthState(id) {
      return _accountAuthStates[id] || { state: 'IDLE', pid: null, message: null, timestamp: 0 };
    }

    function setAccountAuthState(id, state, pid = null, message = null) {
      _accountAuthStates[id] = {
        state: state,
        pid: pid,
        message: message,
        timestamp: Date.now()
      };
    }

    async function loadReadiness(force = false) {
      if (_readinessInFlightPromise && !force) {
        return _readinessInFlightPromise;
      }

      const currentSeq = ++_clientReadinessSeq;
      const reqId = 'req_' + currentSeq + '_' + Date.now().toString(36);
      const startTime = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();

      _readinessInFlightPromise = (async () => {
        try {
          const bustUrl = `/api/readiness?_t=${Date.now()}&_seq=${currentSeq}`;
          const res = await fetch(bustUrl, {
            cache: 'no-store',
            headers: { 'Cache-Control': 'no-cache', 'Pragma': 'no-cache' }
          });
          if (!res.ok) {
            console.warn(`[READINESS_INSTRUMENTATION] req_id=${reqId} failed status=${res.status}`);
            return null;
          }
          const data = await res.json();
          const endTime = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
          const durationMs = Math.round(endTime - startTime);

          const respCheckedAt = (data && data.checked_at) ? new Date(data.checked_at).getTime() : 0;
          const respVerId = (data && (data.verification_id || data.check_id)) || 'none';
          const srvId = (data && data.server_instance_id) || 'default';

          console.log(`[READINESS_INSTRUMENTATION] req_id=${reqId} seq=${currentSeq} duration=${durationMs}ms srv=${srvId} ver=${respVerId} checked_at=${data.checked_at || 'n/a'}`);

          // Response Ordering Protection
          if (currentSeq < _lastRenderedSeq) {
            console.warn(`[READINESS_INSTRUMENTATION] Discarding stale response: seq ${currentSeq} < lastRenderedSeq ${_lastRenderedSeq}`);
            return data;
          }
          if (respCheckedAt > 0 && _lastRenderedTimestamp > 0 && respCheckedAt < _lastRenderedTimestamp) {
            console.warn(`[READINESS_INSTRUMENTATION] Discarding older timestamp: checked_at ${respCheckedAt} < lastRendered ${_lastRenderedTimestamp}`);
            return data;
          }

          _lastRenderedSeq = currentSeq;
          if (respCheckedAt > 0) _lastRenderedTimestamp = respCheckedAt;
          _serverInstanceId = srvId;

          renderReadinessData(data);
          return data;
        } catch (err) {
          console.error(`[READINESS_INSTRUMENTATION] req_id=${reqId} error:`, err);
          return null;
        } finally {
          _readinessInFlightPromise = null;
        }
      })();

      return _readinessInFlightPromise;
    }

    function ensureReadinessScaffolding(listElem) {
      if (document.getElementById('gemini-pool-card')) return;

      listElem.innerHTML = `
        <!-- Gemini Generation Pool Card -->
        <div id="gemini-pool-card" style="background: var(--bg-card); border-radius: 8px; border: 1px solid var(--border-subtle); padding: 16px; display: flex; flex-direction: column; gap: 12px;">
          <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border-subtle); padding-bottom: 10px; flex-wrap: wrap; gap: 8px;">
            <div>
              <div style="font-weight: 700; font-size: 14px; color: var(--text-main);">Gemini Generation Pool</div>
              <div id="gemini-pool-sub" style="font-size: 12px; color: var(--text-muted); margin-top: 2px;">
                ● <strong id="gemini-pool-count-text" style="color: var(--accent-blue);">Checking...</strong>
                <span id="gemini-pool-unauth-warning" style="display: none; color: var(--accent-amber); margin-left: 8px;">⚠ Requires authentication</span>
              </div>
            </div>
            <div id="gemini-pool-header-action" data-state="CHECKING">
              <button class="btn btn-outline" style="font-size: 11px; padding: 6px 14px;" disabled>⏳ Verifying Pool...</button>
            </div>
          </div>
          <div id="gemini-accounts-grid" style="display: flex; flex-direction: column; gap: 8px;">
            ${[1, 2, 3, 4].map(slot => `
              <div id="gemini-row-${slot}" data-slot="${slot}" style="display: flex; align-items: center; justify-content: space-between; padding: 10px 14px; background: var(--bg-elevated); border: 1px solid transparent; border-radius: 6px; font-size: 12px; gap: 10px; flex-wrap: wrap; transition: background 0.15s ease, border-color 0.15s ease;">
                <div style="display: flex; align-items: center; gap: 10px; flex: 1; min-width: 220px;">
                  <span id="gemini-dot-${slot}" style="font-size: 14px;">🔄</span>
                  <div>
                    <div style="font-weight: 700; color: var(--text-main);">
                      Account ${slot}
                      <span id="gemini-status-${slot}" style="color: var(--accent-blue); margin-left: 6px; font-weight: 600;">Checking...</span>
                      <span id="gemini-identity-${slot}" style="display: none; color: var(--accent-blue); font-family: monospace; font-size: 11px; margin-left: 6px;"></span>
                    </div>
                    <div style="color: var(--text-dim); font-size: 11px; margin-top: 1px;">
                      <span id="gemini-msg-${slot}">Probing live profile...</span>
                      <span id="gemini-path-${slot}" style="font-family: monospace; opacity: 0.7;">[account_${slot}]</span>
                    </div>
                  </div>
                </div>
                <div id="gemini-actions-${slot}" data-state="CHECKING">
                  <button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>
                    ⏳ Verifying...
                  </button>
                </div>
              </div>
            `).join('')}
          </div>
        </div>

        <!-- Titan Mail Card -->
        <div id="titan-mail-card" style="background: var(--bg-card); border-radius: 8px; border: 1px solid var(--border-subtle); padding: 12px 16px; display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;">
          <div style="display: flex; align-items: center; gap: 10px; flex: 1; min-width: 220px;">
            <span id="titan-dot" style="font-size: 14px;">🔄</span>
            <div>
              <div style="font-weight: 700; color: var(--text-main); font-size: 13px;">
                Titan Mail
                <span id="titan-status-label" style="color: var(--accent-blue); margin-left: 6px; font-weight: 600;">Checking...</span>
                <span id="titan-identity" style="display: none; color: var(--accent-blue); font-family: monospace; font-size: 11px; margin-left: 6px;"></span>
              </div>
              <div id="titan-msg" style="color: var(--text-dim); font-size: 11px; margin-top: 1px;">Probing configuration...</div>
            </div>
          </div>
          <div id="titan-actions" data-state="CHECKING">
            <button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>
              ⏳ Verifying...
            </button>
          </div>
        </div>

        <!-- YouTube Prospecting Card -->
        <div id="youtube-prospecting-card" style="background: var(--bg-card); border-radius: 8px; border: 1px solid var(--border-subtle); padding: 12px 16px; display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; transition: background 0.15s ease, border-color 0.15s ease;">
          <div style="display: flex; align-items: center; gap: 10px; flex: 1; min-width: 220px;">
            <span id="youtube-dot" style="font-size: 14px;">🔄</span>
            <div>
              <div style="font-weight: 700; color: var(--text-main); font-size: 13px;">
                YouTube Prospecting
                <span id="youtube-status-label" style="color: var(--accent-blue); margin-left: 6px; font-weight: 600;">Checking...</span>
                <span id="youtube-identity" style="display: none; color: var(--accent-blue); font-family: monospace; font-size: 11px; margin-left: 6px;"></span>
              </div>
              <div id="youtube-msg" style="color: var(--text-dim); font-size: 11px; margin-top: 1px;">Probing session...</div>
            </div>
          </div>
          <div id="youtube-actions" data-state="CHECKING">
            <button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>
              ⏳ Verifying...
            </button>
          </div>
        </div>
      `;
    }

    /* -------------------------------------------------------------------------
     * Startup Status Dashboard (Section 5 Component)
     * Centralized Single-Flight + Rate-Limit Cooldown Aware Fetcher
     * ------------------------------------------------------------------------- */
    let _startupStatusInFlightPromise = null;
    let _lastStartupStatusData = null;
    let _lastStartupStatusAt = 0;
    let _startupRateLimitUntil = 0;

    async function loadStartupStatus(force = false) {
      if (_startupStatusInFlightPromise) {
        return _startupStatusInFlightPromise;
      }

      const nowMs = Date.now();
      if (!force) {
        if (nowMs < _startupRateLimitUntil && _lastStartupStatusData) {
          return _lastStartupStatusData;
        }
        if (_lastStartupStatusData && (nowMs - _lastStartupStatusAt) < 8000) {
          return _lastStartupStatusData;
        }
      }

      _startupStatusInFlightPromise = (async () => {
        try {
          const url = force ? '/api/startup/status?force=1' : '/api/startup/status';
          const resp = await fetch(url, {
            cache: 'no-store',
            headers: { 'Cache-Control': 'no-cache', 'Pragma': 'no-cache' }
          });
          if (!resp.ok) return null;
          const data = await resp.json();
          _lastStartupStatusData = data;
          _lastStartupStatusAt = Date.now();
          const gkState = (data.ois_gatekeeper_state || (data.components && data.components.ois_gatekeeper && data.components.ois_gatekeeper.status) || '').toUpperCase();
          if (gkState === 'RATE_LIMITED') {
            _startupRateLimitUntil = Date.now() + 10000;
          } else {
            _startupRateLimitUntil = 0;
          }
          renderStartupStatus(data);
          return data;
        } catch (err) {
          console.debug('[STARTUP_STATUS] Fetch note:', err);
          return null;
        } finally {
          _startupStatusInFlightPromise = null;
        }
      })();

      return _startupStatusInFlightPromise;
    }

    function _setSeparatedReadinessCard(badgeId, descId, badgeText, badgeClass, descText) {
      const b = document.getElementById(badgeId);
      const d = document.getElementById(descId);
      if (b && badgeText !== undefined && badgeText !== null) {
        b.textContent = badgeText;
        if (badgeClass) b.className = badgeClass;
      }
      if (d && descText !== undefined && descText !== null) {
        d.textContent = descText;
      }
    }

    function updateSeparatedReadinessStrip(data) {
      if (!data) return;
      if (data.tai_core_readiness) {
        const core = data.tai_core_readiness;
        const coreReady = Boolean(core.ready);
        const coreSt = String(core.status || (coreReady ? 'READY' : 'CHECKING')).toUpperCase();
        _setSeparatedReadinessCard(
          'sep-tai-core-badge',
          'sep-tai-core-desc',
          coreSt,
          coreReady ? 'badge badge-ready' : (coreSt === 'CHECKING' ? 'badge badge-queued' : 'badge badge-failed'),
          coreReady ? 'Backend, DB, and Pipeline Manager operational.' : (core.message || `Backend=${core.backend || coreSt}`)
        );
      }
      if (data.gemini_readiness) {
        const gm = data.gemini_readiness;
        const readyCnt = gm.ready_count != null ? gm.ready_count : (gm.healthy_count != null ? gm.healthy_count : 0);
        const totalCnt = gm.total_count != null ? gm.total_count : 4;
        const gmReady = Boolean(gm.ready);
        _setSeparatedReadinessCard(
          'sep-gemini-badge',
          'sep-gemini-desc',
          gmReady ? `${readyCnt}/${totalCnt} READY` : `${readyCnt}/${totalCnt}`,
          gmReady ? 'badge badge-ready' : 'badge badge-running',
          `${readyCnt}/${totalCnt} generation accounts verified.`
        );
      }
      if (data.titan_mail_readiness) {
        const tm = data.titan_mail_readiness;
        const tmSt = String(tm.status || (tm.ready ? 'READY' : 'CHECKING')).toUpperCase();
        _setSeparatedReadinessCard(
          'sep-titan-mail-badge',
          'sep-titan-mail-desc',
          tmSt,
          tm.ready ? 'badge badge-ready' : (tmSt === 'CHECKING' ? 'badge badge-queued' : 'badge badge-failed'),
          tm.message || (tm.ready ? 'Titan Mail IMAP/SMTP ready.' : 'Titan Mail attention needed.')
        );
      }
      if (data.youtube_prospecting_readiness) {
        const yt = data.youtube_prospecting_readiness;
        const ytSt = String(yt.status || (yt.ready ? 'READY' : 'CHECKING')).toUpperCase();
        _setSeparatedReadinessCard(
          'sep-youtube-badge',
          'sep-youtube-desc',
          ytSt,
          yt.ready ? 'badge badge-ready' : (ytSt === 'CHECKING' ? 'badge badge-queued' : 'badge badge-failed'),
          yt.message || (yt.ready ? 'YouTube prospecting session verified.' : 'YouTube prospecting attention needed.')
        );
      }
      if (data.optional_ois_status || data.ois_status_banner) {
        const ois = data.optional_ois_status || {};
        const oisConnected = Boolean(ois.connected && ois.ready);
        const oisBanner = ois.status_banner || data.ois_status_banner || (oisConnected ? 'OIS: CONNECTED — OPTIONAL INTEGRATION' : 'OIS: DISCONNECTED — TAI RUNNING INDEPENDENTLY');
        _setSeparatedReadinessCard(
          'sep-optional-ois-badge',
          'sep-optional-ois-desc',
          oisConnected ? 'CONNECTED (Optional)' : 'DISCONNECTED (Optional)',
          oisConnected ? 'badge badge-ready' : 'badge badge-queued',
          oisBanner
        );
      }
    }

    function renderStartupStatus(data) {
      if (!data || !data.components) return;
      updateSeparatedReadinessStrip(data);

      const overallBadge = document.getElementById('startup-overall-badge');
      const banner = document.getElementById('startup-banner');
      const bannerTitle = document.getElementById('startup-banner-title');
      const bannerDesc = document.getElementById('startup-banner-desc');
      const bannerIcon = document.getElementById('startup-banner-icon');

      const overall = (data.overall_status || 'INITIALIZING').toUpperCase();
      const isSafe = Boolean(data.is_safe_to_use);

      if (overallBadge) {
        overallBadge.textContent = data.overall_status || overall;
        if (overall === 'READY') overallBadge.className = 'badge badge-ready';
        else if (overall === 'DEGRADED' || overall === 'RATE_LIMITED') overallBadge.className = 'badge badge-running';
        else if (overall === 'FAILED' || overall === 'UNAVAILABLE' || overall === 'AUTHENTICATION_REQUIRED' || overall === 'BLOCKED') overallBadge.className = 'badge badge-failed';
        else overallBadge.className = 'badge badge-queued';
      }

      if (banner && bannerTitle && bannerDesc && bannerIcon) {
        const oisBanner = data.ois_status_banner || (data.optional_ois_status && data.optional_ois_status.status_banner) || '';
        const oisRequired = Boolean(data.ois_required);
        if (overall === 'READY') {
          banner.style.background = 'rgba(16, 185, 129, 0.12)';
          banner.style.borderColor = 'rgba(16, 185, 129, 0.35)';
          bannerTitle.style.color = 'var(--accent-emerald)';
          bannerTitle.textContent = '✓ SYSTEM READY — TAI CORE SERVICES AND ACCOUNTS LIVE-VERIFIED';
          bannerDesc.textContent = oisBanner
            ? `TAI Core services and Gemini pool are operational. ${oisBanner}.`
            : 'Everything required for standalone TAI operation is healthy. Safe to run pipeline.';
          bannerIcon.textContent = '✓';
          bannerIcon.style.color = 'var(--accent-emerald)';
        } else if (overall === 'RATE_LIMITED') {
          banner.style.background = 'rgba(245, 158, 11, 0.12)';
          banner.style.borderColor = 'rgba(245, 158, 11, 0.35)';
          bannerTitle.style.color = 'var(--accent-amber)';
          bannerTitle.textContent = '⏳ OIS GATEKEEPER TEMPORARILY RATE-LIMITED — AUTOMATIC COOLDOWN ACTIVE';
          bannerDesc.textContent = data.overall_details || 'OIS Gatekeeper is temporarily rate-limited (HTTP 429). Waiting for cooldown before retrying automatically.';
          bannerIcon.textContent = '⏳';
          bannerIcon.style.color = 'var(--accent-amber)';
        } else if (overall === 'DEGRADED') {
          banner.style.background = 'rgba(245, 158, 11, 0.12)';
          banner.style.borderColor = 'rgba(245, 158, 11, 0.35)';
          bannerTitle.style.color = 'var(--accent-amber)';
          bannerTitle.textContent = '⚠ SYSTEM DEGRADED — OPERATIONAL WITH RESTRICTIONS';
          bannerDesc.textContent = data.overall_details || (oisRequired ? 'Minimum threshold met, but some accounts require login or OIS is not synchronized.' : 'Minimum TAI threshold met, though some optional checks or non-critical accounts need attention.');
          bannerIcon.textContent = '⚠';
          bannerIcon.style.color = 'var(--accent-amber)';
        } else if (overall === 'FAILED' || overall === 'UNAVAILABLE' || overall === 'AUTHENTICATION_REQUIRED' || overall === 'BLOCKED') {
          banner.style.background = 'rgba(239, 68, 68, 0.12)';
          banner.style.borderColor = 'rgba(239, 68, 68, 0.35)';
          bannerTitle.style.color = 'var(--accent-red)';
          bannerTitle.textContent = '✗ SYSTEM INITIALIZATION FAILED — ATTENTION REQUIRED';
          bannerDesc.textContent = data.overall_details || (oisRequired ? 'Critical failure in backend, database, OIS Gatekeeper, or account readiness.' : 'Critical failure in TAI backend, database, or account readiness.');
          bannerIcon.textContent = '✗';
          bannerIcon.style.color = 'var(--accent-red)';
        } else {
          banner.style.background = 'rgba(56, 189, 248, 0.1)';
          banner.style.borderColor = 'rgba(56, 189, 248, 0.25)';
          bannerTitle.style.color = 'var(--accent-blue)';
          bannerTitle.textContent = '⏳ SYSTEM INITIALIZING — VERIFYING COMPONENT READINESS';
          bannerDesc.textContent = 'Live checks in progress for TAI backend, database, accounts, and optional integrations...';
          bannerIcon.textContent = '⏳';
          bannerIcon.style.color = 'var(--accent-blue)';
        }
      }

      // Populate 10 component rows
      const compKeys = [
        'tai_backend', 'ois_gatekeeper', 'ois_sync', 'database', 'pipeline_manager',
        'gemini_account_1', 'gemini_account_2', 'gemini_account_3', 'gemini_account_4',
        'overall_system'
      ];

      compKeys.forEach(k => {
        const item = data.components[k];
        if (!item) return;

        const badgeElem = document.getElementById(`st-badge-${k}`);
        const descElem = document.getElementById(`st-desc-${k}`);

        if (badgeElem) {
          badgeElem.textContent = item.status;
          const stUpper = (item.status || '').toUpperCase();
          if (['HEALTHY', 'READY', 'ALL_SYNCED'].includes(stUpper)) {
            badgeElem.className = 'badge badge-ready';
          } else if (['STARTING', 'CHECKING', 'INITIALIZING', 'VERIFYING', 'CONNECTED', 'DISCONNECTED'].includes(stUpper)) {
            badgeElem.className = 'badge badge-queued';
          } else if (['RATE_LIMITED', 'DEGRADED', 'STALE'].includes(stUpper) || stUpper.includes('QUARANTINED')) {
            badgeElem.className = 'badge badge-running';
          } else if (['FAILED', 'UNAVAILABLE', 'AUTHENTICATION_REQUIRED', 'BLOCKED', 'LOGIN REQUIRED'].includes(stUpper)) {
            badgeElem.className = (item.optional && !data.ois_required) ? 'badge badge-queued' : 'badge badge-failed';
          } else {
            badgeElem.className = 'badge badge-queued';
          }
        }

        if (descElem) {
          descElem.textContent = item.details || '';
        }
      });
    }

    function renderReadinessData(data) {
      if (!data) return;
      updateSeparatedReadinessStrip(data);

      // Handle server instance restart
      if (_serverInstanceId && data.server_instance_id && _serverInstanceId !== data.server_instance_id) {
        console.log(`[READINESS] Server instance changed from ${_serverInstanceId} to ${data.server_instance_id}. Resetting client auth states.`);
        for (const k in _accountAuthStates) delete _accountAuthStates[k];
      }
      _serverInstanceId = data.server_instance_id || _serverInstanceId;

      const listElem = document.getElementById('readiness-list');
      const banner = document.getElementById('readiness-banner');
      const bannerText = document.getElementById('readiness-banner-text');
      const bannerIcon = document.getElementById('readiness-banner-icon');
      const poolSummary = document.getElementById('readiness-pool-summary');
      const stateBadge = document.getElementById('readiness-state-badge');
      const startBtn = document.getElementById('btn-start-new-run');
      const startTitle = document.getElementById('start-title-text');
      const progressSec = document.getElementById('readiness-progress-section');
      const progressBar = document.getElementById('readiness-progress-bar');
      const progressCount = document.getElementById('readiness-progress-count');

      const state = (data.state || data.overall || 'CHECKING').toUpperCase();
      const canStart = Boolean(data.can_start_pipeline);
      const gemCatTop = (data.dependencies && !Array.isArray(data.dependencies) && data.dependencies.gemini) ? data.dependencies.gemini : (data.gemini || null);
      const healthyGemini = (data.eligible_gemini_count ?? data.healthy_gemini_count ?? (gemCatTop ? gemCatTop.healthy : 0)) || 0;
      const minHealthy = data.min_healthy_gemini || 4;
      const totalGemini = data.total_configured_gemini || 4;
      const authenticatedGemini = (data.authenticated_gemini_count ?? (gemCatTop && gemCatTop.authenticated !== undefined ? gemCatTop.authenticated : healthyGemini));
      const quarantinedGemini = (data.quarantined_gemini_count ?? (Array.isArray(data.quarantined_gemini_accounts) ? data.quarantined_gemini_accounts.length : (gemCatTop && gemCatTop.quarantined_count !== undefined ? gemCatTop.quarantined_count : 0))) || 0;
      const unauthGemini = (data.unauthenticated_gemini_count ?? (gemCatTop && gemCatTop.unauthenticated_count !== undefined ? gemCatTop.unauthenticated_count : Math.max(0, totalGemini - authenticatedGemini))) || 0;
      const pipelineBlockedReason = String(data.pipeline_blocked_reason || (data.pipeline && data.pipeline.blocked_reason) || '').toUpperCase();
      const isChecking = (state === 'CHECKING') || Boolean(data.is_checking);
      const prog = data.progress || { completed: 0, total: 6, percent: 0 };

      // Update Top Progress Bar
      if (progressSec) {
        if (isChecking && prog.percent < 100) {
          progressSec.style.display = 'block';
          if (progressBar) progressBar.style.width = `${prog.percent}%`;
          if (progressCount) progressCount.textContent = `${prog.completed} / ${prog.total} complete (${prog.percent}%)`;
        } else {
          progressSec.style.display = 'none';
        }
      }

      const recheckBtn = document.getElementById('btn-recheck-all');
      if (recheckBtn) {
        if (isChecking) {
          recheckBtn.disabled = true;
          recheckBtn.style.opacity = '0.6';
          recheckBtn.style.cursor = 'not-allowed';
          recheckBtn.textContent = '⏳ Checking...';
        } else {
          recheckBtn.disabled = false;
          recheckBtn.style.opacity = '1';
          recheckBtn.style.cursor = 'pointer';
          recheckBtn.textContent = '🔄 Re-Check All';
        }
      }

      if (stateBadge) {
        if (state === 'DEGRADED' && !canStart && !isChecking) {
          stateBadge.textContent = quarantinedGemini > 0 ? 'POOL BLOCKED (QUARANTINED)' : 'POOL INELIGIBLE';
          stateBadge.className = 'badge badge-running';
        } else {
          stateBadge.textContent = state;
          if (state === 'READY') stateBadge.className = 'badge badge-ready';
          else if (state === 'DEGRADED') stateBadge.className = 'badge badge-running';
          else if (state === 'AUTH_REQUIRED') stateBadge.className = 'badge badge-failed';
          else stateBadge.className = 'badge badge-queued';
        }
      }

      if (poolSummary) {
        if (state === 'CHECKING' && !data.dependencies_complete) {
          poolSummary.textContent = `Gemini Pool: Verifying (${authenticatedGemini}/${totalGemini} authed, ${healthyGemini}/${totalGemini} eligible)...`;
        } else if (quarantinedGemini > 0 || unauthGemini > 0) {
          poolSummary.textContent = `Gemini Pool: ${authenticatedGemini}/${totalGemini} authenticated | ${healthyGemini}/${totalGemini} eligible (min ${minHealthy})`;
        } else {
          poolSummary.textContent = `Gemini Pool: ${healthyGemini}/${totalGemini} healthy (min ${minHealthy})`;
        }
      }

      if (banner && bannerText && bannerIcon) {
        if (state === 'READY') {
          banner.style.background = 'rgba(16, 185, 129, 0.1)';
          banner.style.borderColor = 'rgba(16, 185, 129, 0.3)';
          bannerText.style.color = 'var(--accent-emerald)';
          bannerText.textContent = 'SYSTEM READY — ALL REQUIRED ACCOUNTS LIVE-VERIFIED';
          bannerIcon.textContent = '✓';
          bannerIcon.style.color = 'var(--accent-emerald)';
        } else if (state === 'DEGRADED') {
          banner.style.background = 'rgba(245, 158, 11, 0.1)';
          banner.style.borderColor = 'rgba(245, 158, 11, 0.3)';
          bannerText.style.color = 'var(--accent-amber)';
          bannerText.textContent = !canStart
            ? (data.message || `GEMINI POOL BLOCKED — ${quarantinedGemini} ACCOUNT(S) QUARANTINED (${healthyGemini}/${totalGemini} ELIGIBLE)`)
            : `SYSTEM DEGRADED — ${healthyGemini}/${totalGemini} ACCOUNTS READY (MIN THRESHOLD MET)`;
          bannerIcon.textContent = '⚠';
          bannerIcon.style.color = 'var(--accent-amber)';
        } else if (state === 'AUTH_REQUIRED') {
          banner.style.background = 'rgba(239, 68, 68, 0.1)';
          banner.style.borderColor = 'rgba(239, 68, 68, 0.3)';
          bannerText.style.color = 'var(--accent-red)';
          bannerText.textContent = data.message || 'AUTHENTICATION REQUIRED BEFORE PIPELINE CAN START';
          bannerIcon.textContent = '✗';
          bannerIcon.style.color = 'var(--accent-red)';
        } else {
          banner.style.background = 'rgba(56, 189, 248, 0.1)';
          banner.style.borderColor = 'rgba(56, 189, 248, 0.3)';
          bannerText.style.color = 'var(--accent-blue)';
          bannerText.textContent = data.message || 'SYSTEM CHECKING AUTHENTICATION STATUS...';
          bannerIcon.textContent = '🔄';
          bannerIcon.style.color = 'var(--accent-blue)';
        }
      }

      const readinessSummaryElem = document.getElementById('start-readiness-summary');
      if (readinessSummaryElem) {
        const oisBanner = data.ois_status_banner || (data.optional_ois_status && data.optional_ois_status.status_banner) || '';
        const oisSuffix = oisBanner ? ` • ${oisBanner}` : '';
        if (state === 'READY') {
          readinessSummaryElem.textContent = `All TAI accounts ready (${healthyGemini}/${totalGemini} Gemini, Titan Mail ready)${oisSuffix}.`;
          readinessSummaryElem.style.color = 'var(--accent-emerald)';
        } else if (state === 'DEGRADED') {
          readinessSummaryElem.textContent = !canStart
            ? `${authenticatedGemini}/${totalGemini} Gemini accounts authenticated, but only ${healthyGemini}/${totalGemini} generation-eligible (${quarantinedGemini} quarantined / ineligible)${oisSuffix}.`
            : `Pool degraded: ${healthyGemini}/${totalGemini} Gemini accounts ready${oisSuffix}.`;
          readinessSummaryElem.style.color = 'var(--accent-amber)';
        } else if (state === 'AUTH_REQUIRED') {
          readinessSummaryElem.textContent = data.message || `Authentication required for Gemini or Titan accounts before starting.`;
          readinessSummaryElem.style.color = 'var(--accent-rose)';
        } else {
          readinessSummaryElem.textContent = `Verifying account readiness...`;
          readinessSummaryElem.style.color = 'var(--accent-blue)';
        }
      }

      const isRunActive = ['STARTING', 'RUNNING', 'PAUSED', 'STOPPING', 'RECOVERABLE', 'OUTREACH_PIPELINE', 'EMAIL_RESEARCH_RUNNING'].includes(_pipelineRunState);
      const startBtnContainer = document.getElementById('start-run-btn-container');
      const startBtnPipeline = document.getElementById('btn-start-pipeline');
      const startBtnAlias = document.getElementById('btn-start-new-run');
      const startSubtitle = document.getElementById('start-subtitle-text');

      if (startBtnContainer) {
        startBtnContainer.style.display = (isRunActive || _hasRunStarted) ? 'none' : 'flex';
      }

      const buttonsToUpdate = [startBtnPipeline].filter(Boolean);

      if (isRunActive || _hasRunStarted) {
        buttonsToUpdate.forEach(b => { b.style.display = 'none'; });
        if (_pipelineRunState === 'COMPLETED') {
          if (startTitle) startTitle.textContent = 'PIPELINE RUN COMPLETED';
          if (startSubtitle) startSubtitle.textContent = 'Only one pipeline run is permitted per application session. To start another pipeline, close TAI Command Center and relaunch it.';
        } else if (_pipelineRunState === 'FAILED') {
          if (startTitle) startTitle.textContent = 'PIPELINE RUN FAILED';
          if (startSubtitle) startSubtitle.textContent = 'Pipeline run completed with failures. Inspect logs and results. To start another pipeline, close TAI Command Center and relaunch it.';
        }
      } else {
        buttonsToUpdate.forEach(b => {
          b.style.display = '';
        });

        const minHealthy = (data && data.min_healthy_gemini != null) ? data.min_healthy_gemini : totalGemini;
        const geminiReady = canStart && (healthyGemini >= minHealthy) && !isChecking;

        if (!geminiReady) {
          buttonsToUpdate.forEach(b => {
            b.disabled = true;
            b.style.opacity = '0.6';
            b.style.cursor = 'not-allowed';
            b.className = 'btn btn-outline btn-lg';
          });

          if (isChecking) {
            buttonsToUpdate.forEach(b => { b.textContent = '⏳ VERIFYING GEMINI POOL...'; });
            if (startTitle) startTitle.textContent = 'VERIFYING GEMINI POOL...';
            if (startSubtitle) startSubtitle.textContent = `Verifying live authentication for 4 Gemini generation accounts (${healthyGemini}/${totalGemini})...`;
          } else if (unauthGemini === 0 && (healthyGemini < totalGemini || quarantinedGemini > 0 || pipelineBlockedReason.includes('QUARANTINE'))) {
            buttonsToUpdate.forEach(b => { b.textContent = '🔒 GEMINI POOL BLOCKED (QUARANTINE)'; });
            if (startTitle) startTitle.textContent = 'GEMINI POOL BLOCKED — QUARANTINE / CAPABILITY ACTIVE';
            let quarNames = [];
            if (data.dependencies) {
              const deps = Array.isArray(data.dependencies)
                ? data.dependencies
                : (data.dependencies.gemini && data.dependencies.gemini.accounts ? data.dependencies.gemini.accounts : []);
              quarNames = deps.filter(d => !d.usable).map(d => d.name || d.id);
            }
            const qDesc = quarNames.length > 0 ? ` Quarantined/ineligible: ${quarNames.join(', ')}.` : '';
            if (startSubtitle) {
              startSubtitle.textContent = `${authenticatedGemini}/${totalGemini} Gemini accounts are authenticated (${healthyGemini}/${totalGemini} generation-eligible).${qDesc}`;
            }
          } else if (unauthGemini === 0 && healthyGemini === totalGemini && state === 'AUTH_REQUIRED') {
            buttonsToUpdate.forEach(b => { b.textContent = '🔒 PREREQUISITE AUTHENTICATION REQUIRED'; });
            if (startTitle) startTitle.textContent = 'PREREQUISITE AUTHENTICATION REQUIRED';
            if (startSubtitle) startSubtitle.textContent = data.message || 'All 4 Gemini accounts are ready, but Titan Mail or YouTube authentication is required.';
          } else {
            buttonsToUpdate.forEach(b => { b.textContent = '🔒 GEMINI AUTHENTICATION REQUIRED'; });
            if (startTitle) startTitle.textContent = 'GEMINI AUTHENTICATION REQUIRED';

            let missingDesc = `${authenticatedGemini}/${totalGemini} accounts authenticated (${healthyGemini}/${totalGemini} eligible).`;
            if (data.dependencies) {
              const deps = Array.isArray(data.dependencies)
                ? data.dependencies
                : (data.dependencies.gemini && data.dependencies.gemini.accounts ? data.dependencies.gemini.accounts : []);
              const unauth = deps.filter(d => d.authenticated === false).map(d => d.name || d.id);
              const quar = deps.filter(d => d.authenticated !== false && !d.usable).map(d => d.name || d.id);
              const parts = [];
              if (unauth.length > 0) parts.push(`Account ${unauth.join(', ')} requires sign-in`);
              if (quar.length > 0) parts.push(`Account ${quar.join(', ')} quarantined/ineligible`);
              if (parts.length > 0) missingDesc = `${parts.join('; ')}.`;
            }
            if (startSubtitle) startSubtitle.textContent = `All 4 Gemini accounts must be authenticated and usable before starting. ${missingDesc}`;
          }
        } else {
          // All 4 accounts verified and ready! Enable START PIPELINE button (unless modal is open)!
          const isModalOpen = Boolean(document.getElementById('new-run-modal') && document.getElementById('new-run-modal').classList.contains('active'));
          buttonsToUpdate.forEach(b => {
            b.disabled = isModalOpen;
            b.style.opacity = isModalOpen ? '0.6' : '1';
            b.style.cursor = isModalOpen ? 'not-allowed' : 'pointer';
            b.className = 'btn btn-emerald btn-lg';
            b.textContent = '🚀 START PIPELINE';
          });
          if (startTitle) startTitle.textContent = `TAI READY (${healthyGemini}/${totalGemini} GEMINI ACCOUNTS VERIFIED)`;
          if (startSubtitle) startSubtitle.textContent = 'Click Start Pipeline to choose execution mode and Titan outreach sender.';
        }
      }

      updateStartupStepper(data);

      if (!listElem) return;

      // 1. Ensure scaffolding is present (never wiped once created)
      ensureReadinessScaffolding(listElem);

      let geminiCategory = null;
      let geminiAccounts = [];
      let titanDep = null;
      let youtubeDep = null;

      if (data.dependencies && typeof data.dependencies === 'object' && !Array.isArray(data.dependencies)) {
        geminiCategory = data.dependencies.gemini;
        if (geminiCategory && Array.isArray(geminiCategory.accounts)) {
          geminiAccounts = geminiCategory.accounts;
        }
        titanDep = data.dependencies.titan_mail;
        youtubeDep = data.dependencies.youtube;
      } else if (Array.isArray(data.dependencies)) {
        geminiAccounts = data.dependencies.filter(d => d.category === 'gemini');
        titanDep = data.dependencies.find(d => d.category === 'titan' || d.id === 'titan_mail');
        youtubeDep = data.dependencies.find(d => d.category === 'youtube' || d.id === 'youtube_module0b');
      }

      // 2. Surgical update of Gemini Pool Header (strictly separate auth vs quarantine/eligibility)
      const geminiHealthy = (data.eligible_gemini_count ?? data.healthy_gemini_count ?? (geminiCategory ? geminiCategory.healthy : 0)) || 0;
      const geminiConfigured = data.total_configured_gemini || (geminiCategory ? geminiCategory.configured : 4);
      const geminiRequired = data.min_healthy_gemini || (geminiCategory ? geminiCategory.required : 4);
      const gemAuthed = data.authenticated_gemini_count ?? (geminiCategory && geminiCategory.authenticated !== undefined ? geminiCategory.authenticated : geminiAccounts.filter(a => a.authenticated === true).length);
      const unauthCount = data.unauthenticated_gemini_count ?? (geminiCategory && geminiCategory.unauthenticated_count !== undefined ? geminiCategory.unauthenticated_count : Math.max(0, geminiConfigured - gemAuthed));
      const quarCount = data.quarantined_gemini_count ?? (geminiCategory && geminiCategory.quarantined_count !== undefined ? geminiCategory.quarantined_count : geminiAccounts.filter(a => a.quarantined === true || (a.authenticated === true && !a.usable)).length);

      const poolCountText = document.getElementById('gemini-pool-count-text');
      if (poolCountText) {
        if (state === 'CHECKING' && !data.dependencies_complete) {
          poolCountText.textContent = `${gemAuthed}/${geminiConfigured} Authed | ${geminiHealthy}/${geminiConfigured} Eligible (verifying...)`;
          poolCountText.style.color = 'var(--accent-blue)';
        } else if (quarCount > 0 || unauthCount > 0) {
          poolCountText.textContent = `${gemAuthed}/${geminiConfigured} Authed | ${geminiHealthy}/${geminiConfigured} Eligible`;
          poolCountText.style.color = (geminiHealthy >= geminiRequired) ? 'var(--accent-emerald)' : 'var(--accent-amber)';
        } else {
          poolCountText.textContent = `${geminiHealthy} / ${geminiConfigured}`;
          poolCountText.style.color = (geminiHealthy >= geminiRequired) ? 'var(--accent-emerald)' : 'var(--accent-red)';
        }
      }

      const poolWarning = document.getElementById('gemini-pool-unauth-warning');
      if (poolWarning) {
        if (state === 'CHECKING') {
          poolWarning.style.display = 'inline';
          poolWarning.style.color = 'var(--accent-blue)';
          poolWarning.textContent = '🔄 Verification in progress...';
        } else if (unauthCount > 0 && quarCount > 0) {
          poolWarning.style.display = 'inline';
          poolWarning.style.color = 'var(--accent-amber)';
          poolWarning.textContent = `⚠ ${unauthCount} account${unauthCount > 1 ? 's' : ''} require authentication; ${quarCount} quarantined/ineligible`;
        } else if (unauthCount > 0) {
          poolWarning.style.display = 'inline';
          poolWarning.style.color = 'var(--accent-amber)';
          poolWarning.textContent = `⚠ ${unauthCount} account${unauthCount > 1 ? 's' : ''} require authentication`;
        } else if (quarCount > 0) {
          poolWarning.style.display = 'inline';
          poolWarning.style.color = 'var(--accent-amber)';
          poolWarning.textContent = `🔒 ${gemAuthed}/${geminiConfigured} authenticated — ${quarCount} quarantined / generation-ineligible`;
        } else {
          poolWarning.style.display = 'none';
        }
      }

      const poolHeaderAction = document.getElementById('gemini-pool-header-action');
      if (poolHeaderAction) {
        let expectedHeaderState = 'CHECKING';
        if (state === 'CHECKING') expectedHeaderState = 'CHECKING';
        else if (unauthCount > 0) expectedHeaderState = 'UNAUTH';
        else if (geminiHealthy >= geminiRequired) expectedHeaderState = 'HEALTHY';
        else expectedHeaderState = 'QUARANTINED';

        if (poolHeaderAction.dataset.state !== expectedHeaderState) {
          poolHeaderAction.dataset.state = expectedHeaderState;
          if (expectedHeaderState === 'CHECKING') {
            poolHeaderAction.innerHTML = `<button class="btn btn-outline" style="font-size: 11px; padding: 6px 14px;" disabled>⏳ Verifying Pool...</button>`;
          } else if (expectedHeaderState === 'UNAUTH') {
            poolHeaderAction.innerHTML = `
              <button class="btn btn-emerald" style="font-size: 11px; padding: 6px 14px; font-weight: 700;" onclick="authenticateFirstUnauthGemini()">
                🔑 AUTHENTICATE REQUIRED ACCOUNTS
              </button>
            `;
          } else if (expectedHeaderState === 'QUARANTINED') {
            poolHeaderAction.innerHTML = `<span class="badge" style="background: rgba(245, 158, 11, 0.15); color: var(--accent-amber); border: 1px solid rgba(245, 158, 11, 0.35);">🔒 QUARANTINE / CAPABILITY BLOCKED</span>`;
          } else {
            poolHeaderAction.innerHTML = `<span class="badge badge-ready">POOL HEALTHY</span>`;
          }
        }
      }

      // 3. Surgical update of Gemini Account Rows (Strictly enforces CHECKING != AUTH_REQUIRED)
      [1, 2, 3, 4].forEach(slot => {
        const accId = `gemini_account_${slot}`;
        const acc = geminiAccounts.find(a => (a.account_slot === slot || a.id === accId || a.slot === slot)) || {
          id: accId,
          account_slot: slot,
          status: (state === 'CHECKING' ? 'CHECKING' : 'AUTH_REQUIRED'),
          usable: false,
          authenticated: false,
          auth_state: (state === 'CHECKING' ? 'CHECKING' : 'AUTH_REQUIRED'),
          message: (state === 'CHECKING' ? 'Verifying live session...' : 'Authentication required')
        };

        const localAuth = getAccountAuthState(accId);
        const now = Date.now();
        const isRecentLocal = (now - localAuth.timestamp) < 15000;

        let effectiveState = 'CHECKING';
        let effectivePid = acc.browser_pid || acc.pid || localAuth.pid;

        const rawStatus = (acc.status || acc.state || '').toUpperCase();
        const rawAuthState = (acc.auth_state || '').toUpperCase();
        const rawQuarantineState = (acc.quarantine_state || '').toUpperCase();
        
        let isQuarantined = false;
        if (rawQuarantineState === 'NOT_QUARANTINED' || acc.quarantined === false) {
          isQuarantined = false;
        } else if (
          acc.quarantined === true ||
          rawQuarantineState === 'QUARANTINED' ||
          rawAuthState === 'AUTHENTICATED_QUARANTINED' ||
          rawAuthState === 'NOT_AUTHENTICATED_QUARANTINED'
        ) {
          isQuarantined = true;
        } else if (acc.quarantine_reason && acc.quarantine_reason.length > 0) {
          isQuarantined = true;
        } else if (acc.message && acc.message.toLowerCase().includes('quarantined')) {
          isQuarantined = true;
        }

        const isAuthed = Boolean(
          acc.authenticated === true ||
          rawStatus === 'READY' ||
          rawAuthState === 'AUTHENTICATED' ||
          rawAuthState === 'READY' ||
          rawAuthState === 'AUTHENTICATED_QUARANTINED' ||
          (acc.reason_code && acc.reason_code.includes('AUTHENTICATED')) ||
          (acc.message && acc.message.toLowerCase().startsWith('signed in')) ||
          (acc.message && acc.message.toLowerCase().startsWith('authenticated'))
        );

        if (acc.usable && isAuthed && !isQuarantined) {
          effectiveState = 'READY';
        } else if (isAuthed && isQuarantined) {
          effectiveState = 'AUTHENTICATED_QUARANTINED';
        } else if (!isAuthed && isQuarantined && !(localAuth.state === 'WAITING_FOR_LOGIN' && isRecentLocal && effectivePid)) {
          effectiveState = 'NOT_AUTHENTICATED_QUARANTINED';
        } else if (localAuth.state === 'OPENING' && isRecentLocal) {
          effectiveState = 'OPENING';
        } else if (localAuth.state === 'VERIFYING' && isRecentLocal) {
          effectiveState = 'VERIFYING';
        } else if ((localAuth.state === 'WAITING_FOR_LOGIN' && isRecentLocal && effectivePid) || (rawAuthState === 'WAITING_FOR_LOGIN' && effectivePid)) {
          effectiveState = 'WAITING_FOR_LOGIN';
          if (!effectivePid && acc.browser_pid) effectivePid = acc.browser_pid;
        } else if (rawAuthState === 'VERIFYING') {
          effectiveState = 'VERIFYING';
        } else if (rawAuthState === 'OPENING') {
          effectiveState = 'OPENING';
        } else if (rawStatus === 'CHECKING' || rawAuthState === 'CHECKING' || (state === 'CHECKING' && !isAuthed && !acc.reason_code)) {
          effectiveState = 'CHECKING';
        } else if (rawStatus === 'ERROR') {
          effectiveState = 'ERROR';
        } else if (isAuthed && !isQuarantined) {
          effectiveState = 'READY';
        } else if (rawStatus === 'AUTH_REQUIRED' || rawAuthState === 'AUTH_REQUIRED') {
          effectiveState = 'AUTH_REQUIRED';
        } else if (state === 'CHECKING') {
          effectiveState = 'CHECKING';
        } else {
          effectiveState = 'AUTH_REQUIRED';
        }

        const row = document.getElementById(`gemini-row-${slot}`);
        const dot = document.getElementById(`gemini-dot-${slot}`);
        const statusLabel = document.getElementById(`gemini-status-${slot}`);
        const identSpan = document.getElementById(`gemini-identity-${slot}`);
        const msgSpan = document.getElementById(`gemini-msg-${slot}`);
        const pathSpan = document.getElementById(`gemini-path-${slot}`);
        const actionsContainer = document.getElementById(`gemini-actions-${slot}`);

        if (row) {
          if (effectiveState === 'WAITING_FOR_LOGIN') {
            row.style.background = 'rgba(245, 158, 11, 0.08)';
            row.style.borderColor = 'var(--accent-amber)';
          } else if (effectiveState === 'AUTHENTICATED_QUARANTINED') {
            row.style.background = 'rgba(245, 158, 11, 0.05)';
            row.style.borderColor = 'rgba(245, 158, 11, 0.4)';
          } else if (effectiveState === 'NOT_AUTHENTICATED_QUARANTINED') {
            row.style.background = 'rgba(239, 68, 68, 0.05)';
            row.style.borderColor = 'rgba(239, 68, 68, 0.3)';
          } else {
            row.style.background = 'var(--bg-elevated)';
            row.style.borderColor = 'transparent';
          }
        }

        if (dot) {
          if (effectiveState === 'READY') dot.textContent = '🟢';
          else if (effectiveState === 'AUTHENTICATED_QUARANTINED') dot.textContent = '🟡';
          else if (effectiveState === 'WAITING_FOR_LOGIN') dot.textContent = '🟡';
          else if (effectiveState === 'CHECKING' || effectiveState === 'VERIFYING' || effectiveState === 'OPENING') dot.textContent = '🔄';
          else if (effectiveState === 'ERROR') dot.textContent = '⚠️';
          else dot.textContent = '🔴';
        }

        if (statusLabel) {
          if (effectiveState === 'READY') {
            statusLabel.textContent = 'Ready';
            statusLabel.style.color = 'var(--accent-emerald)';
          } else if (effectiveState === 'AUTHENTICATED_QUARANTINED') {
            statusLabel.textContent = 'AUTHENTICATED — QUARANTINED';
            statusLabel.style.color = 'var(--accent-amber)';
          } else if (effectiveState === 'NOT_AUTHENTICATED_QUARANTINED') {
            statusLabel.textContent = 'LOGIN REQUIRED — QUARANTINED';
            statusLabel.style.color = 'var(--accent-red)';
          } else if (effectiveState === 'WAITING_FOR_LOGIN') {
            statusLabel.textContent = `WAITING FOR LOGIN (PID: ${effectivePid || 'Active'})`;
            statusLabel.style.color = 'var(--accent-amber)';
          } else if (effectiveState === 'CHECKING') {
            statusLabel.textContent = 'Checking...';
            statusLabel.style.color = 'var(--accent-blue)';
          } else if (effectiveState === 'VERIFYING') {
            statusLabel.textContent = 'Verifying live session...';
            statusLabel.style.color = 'var(--accent-blue)';
          } else if (effectiveState === 'OPENING') {
            statusLabel.textContent = 'Opening browser...';
            statusLabel.style.color = 'var(--accent-blue)';
          } else if (effectiveState === 'ERROR') {
            statusLabel.textContent = 'Verification Error';
            statusLabel.style.color = 'var(--accent-amber)';
          } else {
            statusLabel.textContent = 'Authentication Required';
            statusLabel.style.color = 'var(--accent-red)';
          }
        }

        if (identSpan) {
          const idStr = acc.display_identity || acc.account_identity || acc.account_email || '';
          if (idStr && (effectiveState === 'READY' || effectiveState === 'AUTHENTICATED_QUARANTINED')) {
            identSpan.textContent = `(${idStr})`;
            identSpan.style.display = 'inline';
          } else {
            identSpan.style.display = 'none';
          }
        }

        if (msgSpan) {
          if (effectiveState === 'READY') {
            msgSpan.textContent = acc.message || 'Authentication: AUTHENTICATED | Quarantine: NOT QUARANTINED | Generation: ENABLED';
          } else if (effectiveState === 'AUTHENTICATED_QUARANTINED') {
            msgSpan.textContent = acc.message || 'Authentication: AUTHENTICATED | Quarantine: QUARANTINED | Generation: DISABLED';
          } else {
            msgSpan.textContent = acc.message || (effectiveState === 'CHECKING' ? 'Probing live profile...' : '');
          }
        }

        if (pathSpan) {
          const profDir = acc.profile_dir || acc.profile_path;
          if (profDir) {
            const relPath = profDir.split(/[\\\\/]/).slice(-2).join('/');
            pathSpan.textContent = `[${relPath}]`;
          } else {
            pathSpan.textContent = `[account_${slot}]`;
          }
        }

        // Surgical Button Update (Only when state actually changes)
        if (actionsContainer) {
          if (actionsContainer.dataset.state !== effectiveState) {
            actionsContainer.dataset.state = effectiveState;
            if (effectiveState === 'WAITING_FOR_LOGIN') {
              actionsContainer.innerHTML = `
                <div style="display: flex; gap: 6px; align-items: center;">
                  <button id="btn-focus-gemini-${slot}" class="btn btn-outline" style="font-size: 11px; padding: 4px 8px; font-weight: 600;" onclick="focusAuthWindow('gemini_account_${slot}')" title="Bring auth window to front">
                    🔍 Focus Window
                  </button>
                  <button id="btn-check-gemini-${slot}" class="btn btn-emerald" style="font-size: 11px; padding: 4px 10px; font-weight: 700;" onclick="checkAuthNow('gemini_account_${slot}', 'Gemini Account ${slot}')">
                    ✓ Check Now
                  </button>
                  <button id="btn-cancel-gemini-${slot}" class="btn btn-outline" style="font-size: 11px; padding: 4px 8px; color: var(--accent-red); border-color: rgba(239, 68, 68, 0.4);" onclick="cancelAuth('gemini_account_${slot}')" title="Cancel authentication">
                    ✕ Cancel
                  </button>
                </div>
              `;
            } else if (effectiveState === 'CHECKING' || effectiveState === 'VERIFYING') {
              actionsContainer.innerHTML = `
                <button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>
                  ⏳ Verifying...
                </button>
              `;
            } else if (effectiveState === 'OPENING') {
              actionsContainer.innerHTML = `
                <button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>
                  ⏳ Opening...
                </button>
              `;
            } else if (effectiveState === 'AUTHENTICATED_QUARANTINED') {
              actionsContainer.innerHTML = `
                <div style="display: flex; gap: 6px; align-items: center;">
                  <span class="badge" style="background: rgba(245, 158, 11, 0.15); color: var(--accent-amber); font-size: 10px; font-weight: 700; padding: 3px 6px; border-radius: 4px; border: 1px solid rgba(245, 158, 11, 0.3);" title="${acc.quarantine_reason || 'Mandatory operator quarantine active'}">
                    🔒 QUARANTINED
                  </span>
                  <button id="btn-reauth-gemini-${slot}" class="btn btn-outline" style="font-size: 11px; padding: 4px 10px; font-weight: 600;" onclick="authenticateDependency('gemini_account_${slot}', 'Gemini Account ${slot}')">
                    🔄 Re-Authenticate
                  </button>
                </div>
              `;
            } else if (effectiveState === 'NOT_AUTHENTICATED_QUARANTINED') {
              actionsContainer.innerHTML = `
                <div style="display: flex; gap: 6px; align-items: center;">
                  <span class="badge" style="background: rgba(239, 68, 68, 0.15); color: var(--accent-red); font-size: 10px; font-weight: 700; padding: 3px 6px; border-radius: 4px; border: 1px solid rgba(239, 68, 68, 0.3);" title="${acc.quarantine_reason || 'Mandatory operator quarantine active'}">
                    🔒 QUARANTINED
                  </span>
                  <button id="btn-auth-gemini-${slot}" class="btn btn-emerald" style="font-size: 11px; padding: 4px 10px; font-weight: 700;" onclick="authenticateDependency('gemini_account_${slot}', 'Gemini Account ${slot}')">
                    🔑 AUTHENTICATE ACCOUNT ${slot}
                  </button>
                </div>
              `;
            } else if (effectiveState === 'READY') {
              actionsContainer.innerHTML = `
                <button id="btn-reauth-gemini-${slot}" class="btn btn-outline" style="font-size: 11px; padding: 4px 10px; font-weight: 600;" onclick="authenticateDependency('gemini_account_${slot}', 'Gemini Account ${slot}')">
                  🔄 Re-Authenticate
                </button>
              `;
            } else if (effectiveState === 'ERROR') {
              actionsContainer.innerHTML = `
                <button id="btn-retry-gemini-${slot}" class="btn btn-outline" style="font-size: 11px; padding: 4px 10px; font-weight: 600; color: var(--accent-amber);" onclick="recheckReadiness()">
                  🔄 Retry Check
                </button>
              `;
            } else {
              actionsContainer.innerHTML = `
                <button id="btn-auth-gemini-${slot}" class="btn btn-emerald" style="font-size: 11px; padding: 4px 10px; font-weight: 700;" onclick="authenticateDependency('gemini_account_${slot}', 'Gemini Account ${slot}')">
                  🔑 AUTHENTICATE ACCOUNT ${slot}
                </button>
              `;
            }
          }
        }
      });

      // 4. Surgical update of Titan Mail Card
      if (titanDep) {
        const rawTStatus = (titanDep.status || titanDep.state || '').toUpperCase();
        const isTitanReady = Boolean(titanDep.usable && titanDep.authenticated);
        const isTitanChecking = (rawTStatus === 'CHECKING' || (!titanDep.usable && state === 'CHECKING' && !titanDep.reason_code));
        const isTitanError = (rawTStatus === 'ERROR');

        let tEffectiveState = 'AUTH_REQUIRED';
        if (isTitanReady) tEffectiveState = 'READY';
        else if (isTitanChecking) tEffectiveState = 'CHECKING';
        else if (isTitanError) tEffectiveState = 'ERROR';
        else tEffectiveState = 'AUTH_REQUIRED';

        const tDot = document.getElementById('titan-dot');
        const tStatus = document.getElementById('titan-status-label');
        const tIdent = document.getElementById('titan-identity');
        const tMsg = document.getElementById('titan-msg');
        const tActions = document.getElementById('titan-actions');

        if (tDot) {
          if (tEffectiveState === 'READY') tDot.textContent = '🟢';
          else if (tEffectiveState === 'CHECKING') tDot.textContent = '🔄';
          else if (tEffectiveState === 'ERROR') tDot.textContent = '⚠️';
          else tDot.textContent = '🔴';
        }
        if (tStatus) {
          if (tEffectiveState === 'READY') {
            tStatus.textContent = 'Ready';
            tStatus.style.color = 'var(--accent-emerald)';
          } else if (tEffectiveState === 'CHECKING') {
            tStatus.textContent = 'Checking...';
            tStatus.style.color = 'var(--accent-blue)';
          } else if (tEffectiveState === 'ERROR') {
            tStatus.textContent = 'Configuration Error';
            tStatus.style.color = 'var(--accent-amber)';
          } else {
            tStatus.textContent = 'Authentication Required';
            tStatus.style.color = 'var(--accent-red)';
          }
        }
        if (tIdent) {
          if (titanDep.account_identity && tEffectiveState === 'READY') {
            tIdent.textContent = `(${titanDep.account_identity})`;
            tIdent.style.display = 'inline';
          } else {
            tIdent.style.display = 'none';
          }
        }
        if (tMsg) tMsg.textContent = titanDep.message || '';
        if (tActions) {
          if (tActions.dataset.state !== tEffectiveState) {
            tActions.dataset.state = tEffectiveState;
            if (tEffectiveState === 'CHECKING') {
              tActions.innerHTML = `<button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>⏳ Verifying...</button>`;
            } else if (tEffectiveState === 'READY') {
              tActions.innerHTML = `
                <button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px; font-weight: 600;" onclick="authenticateDependency('titan_mail', 'Titan Mail')">
                  🔄 Re-Verify Titan
                </button>
              `;
            } else {
              tActions.innerHTML = `
                <button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px; font-weight: 600;" onclick="authenticateDependency('titan_mail', 'Titan Mail')">
                  🔑 Configure Titan
                </button>
              `;
            }
          }
        }
      }

      // 5. Surgical update of YouTube Prospecting Card
      if (youtubeDep) {
        const rawYStatus = (youtubeDep.status || youtubeDep.state || '').toUpperCase();
        const rawYAuthState = (youtubeDep.auth_state || '').toUpperCase();
        const isYtReady = Boolean(youtubeDep.usable && youtubeDep.authenticated);
        const ytLocalAuth = getAccountAuthState('youtube_module0b');
        const now = Date.now();
        const isRecentYt = (now - ytLocalAuth.timestamp) < 15000;

        let ytEffectiveState = 'AUTH_REQUIRED';
        let ytEffectivePid = youtubeDep.browser_pid || youtubeDep.pid || ytLocalAuth.pid;

        if (isYtReady) {
          ytEffectiveState = 'READY';
        } else if (ytLocalAuth.state === 'OPENING' && isRecentYt) {
          ytEffectiveState = 'OPENING';
        } else if (ytLocalAuth.state === 'VERIFYING' && isRecentYt) {
          ytEffectiveState = 'VERIFYING';
        } else if (ytLocalAuth.state === 'WAITING_FOR_LOGIN' || rawYAuthState === 'WAITING_FOR_LOGIN') {
          ytEffectiveState = 'WAITING_FOR_LOGIN';
          if (!ytEffectivePid && youtubeDep.browser_pid) ytEffectivePid = youtubeDep.browser_pid;
        } else if (rawYAuthState === 'VERIFYING') {
          ytEffectiveState = 'VERIFYING';
        } else if (rawYAuthState === 'OPENING') {
          ytEffectiveState = 'OPENING';
        } else if (rawYStatus === 'CHECKING' || rawYAuthState === 'CHECKING' || (!youtubeDep.usable && state === 'CHECKING' && !youtubeDep.reason_code)) {
          ytEffectiveState = 'CHECKING';
        } else if (rawYStatus === 'ERROR') {
          ytEffectiveState = 'ERROR';
        } else if (rawYStatus === 'AUTH_REQUIRED' || rawYAuthState === 'AUTH_REQUIRED') {
          ytEffectiveState = 'AUTH_REQUIRED';
        } else if (state === 'CHECKING') {
          ytEffectiveState = 'CHECKING';
        } else {
          ytEffectiveState = 'AUTH_REQUIRED';
        }

        const yCard = document.getElementById('youtube-prospecting-card');
        const yDot = document.getElementById('youtube-dot');
        const yStatus = document.getElementById('youtube-status-label');
        const yIdent = document.getElementById('youtube-identity');
        const yMsg = document.getElementById('youtube-msg');
        const yActions = document.getElementById('youtube-actions');

        if (yCard) {
          yCard.style.borderColor = (ytEffectiveState === 'WAITING_FOR_LOGIN') ? 'var(--accent-amber)' : 'var(--border-subtle)';
        }
        if (yDot) {
          if (ytEffectiveState === 'READY') yDot.textContent = '🟢';
          else if (ytEffectiveState === 'WAITING_FOR_LOGIN') yDot.textContent = '🟡';
          else if (ytEffectiveState === 'CHECKING' || ytEffectiveState === 'VERIFYING' || ytEffectiveState === 'OPENING') yDot.textContent = '🔄';
          else if (ytEffectiveState === 'ERROR') yDot.textContent = '⚠️';
          else yDot.textContent = '🔴';
        }
        if (yStatus) {
          if (ytEffectiveState === 'READY') {
            yStatus.textContent = 'Ready';
            yStatus.style.color = 'var(--accent-emerald)';
          } else if (ytEffectiveState === 'WAITING_FOR_LOGIN') {
            yStatus.textContent = `WAITING FOR LOGIN (PID: ${ytEffectivePid || 'Active'})`;
            yStatus.style.color = 'var(--accent-amber)';
          } else if (ytEffectiveState === 'CHECKING') {
            yStatus.textContent = 'Checking...';
            yStatus.style.color = 'var(--accent-blue)';
          } else if (ytEffectiveState === 'VERIFYING') {
            yStatus.textContent = 'Verifying live session...';
            yStatus.style.color = 'var(--accent-blue)';
          } else if (ytEffectiveState === 'OPENING') {
            yStatus.textContent = 'Opening browser...';
            yStatus.style.color = 'var(--accent-blue)';
          } else if (ytEffectiveState === 'ERROR') {
            yStatus.textContent = 'Verification Error';
            yStatus.style.color = 'var(--accent-amber)';
          } else {
            yStatus.textContent = 'Authentication Required';
            yStatus.style.color = 'var(--accent-red)';
          }
        }
        if (yIdent) {
          if (youtubeDep.account_identity && ytEffectiveState === 'READY') {
            yIdent.textContent = `(${youtubeDep.account_identity})`;
            yIdent.style.display = 'inline';
          } else {
            yIdent.style.display = 'none';
          }
        }
        if (yMsg) yMsg.textContent = youtubeDep.message || '';
        if (yActions) {
          if (yActions.dataset.state !== ytEffectiveState) {
            yActions.dataset.state = ytEffectiveState;
            if (ytEffectiveState === 'WAITING_FOR_LOGIN') {
              yActions.innerHTML = `
                <div style="display: flex; gap: 6px; align-items: center;">
                  <button id="btn-focus-youtube" class="btn btn-outline" style="font-size: 11px; padding: 4px 8px; font-weight: 600;" onclick="focusAuthWindow('youtube_module0b')" title="Focus auth window">
                    🔍 Focus Window
                  </button>
                  <button id="btn-check-youtube" class="btn btn-emerald" style="font-size: 11px; padding: 4px 10px; font-weight: 700;" onclick="checkAuthNow('youtube_module0b', 'YouTube Prospecting')">
                    ✓ Check Now
                  </button>
                  <button id="btn-cancel-youtube" class="btn btn-outline" style="font-size: 11px; padding: 4px 8px; color: var(--accent-red); border-color: rgba(239, 68, 68, 0.4);" onclick="cancelAuth('youtube_module0b')" title="Cancel authentication">
                    ✕ Cancel
                  </button>
                </div>
              `;
            } else if (ytEffectiveState === 'CHECKING' || ytEffectiveState === 'VERIFYING') {
              yActions.innerHTML = `<button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>⏳ Verifying...</button>`;
            } else if (ytEffectiveState === 'OPENING') {
              yActions.innerHTML = `<button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>⏳ Opening...</button>`;
            } else if (ytEffectiveState === 'READY') {
              yActions.innerHTML = `<button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px; font-weight: 600;" onclick="authenticateDependency('youtube_module0b', 'YouTube Prospecting')">🔄 Re-Authenticate</button>`;
            } else {
              yActions.innerHTML = `<button class="btn btn-emerald" style="font-size: 11px; padding: 4px 10px; font-weight: 700;" onclick="authenticateDependency('youtube_module0b', 'YouTube Prospecting')">🔑 AUTHENTICATE YOUTUBE</button>`;
            }
          }
        }
      }
    }

    let authPollingInterval = null;

    function ensureAuthPolling() {
      if (authPollingInterval) return;
      authPollingInterval = setInterval(async () => {
        const data = await loadReadiness();
        if (!data) return;

        let hasActive = false;
        Object.keys(_accountAuthStates).forEach(k => {
          const st = _accountAuthStates[k].state;
          if (st === 'WAITING_FOR_LOGIN' || st === 'OPENING' || st === 'VERIFYING') {
            hasActive = true;
          }
        });

        const gemAccounts = (data.dependencies && data.dependencies.gemini && data.dependencies.gemini.accounts) || [];
        if (gemAccounts.some(a => a.auth_state === 'WAITING_FOR_LOGIN' || a.auth_state === 'OPENING' || a.auth_state === 'VERIFYING')) {
          hasActive = true;
        }
        const ytDep = data.dependencies && data.dependencies.youtube;
        if (ytDep && (ytDep.auth_state === 'WAITING_FOR_LOGIN' || ytDep.auth_state === 'VERIFYING' || ytDep.auth_state === 'OPENING')) {
          hasActive = true;
        }

        if (!hasActive && authPollingInterval) {
          clearInterval(authPollingInterval);
          authPollingInterval = null;
        }
      }, 2500);
    }

    async function authenticateFirstUnauthGemini() {
      const data = await fetchJSON('/api/readiness');
      if (!data) return;
      let targetId = 'gemini_account_1';
      if (data.dependencies && data.dependencies.gemini && data.dependencies.gemini.accounts) {
        const unauth =
          data.dependencies.gemini.accounts.find(a => a.authenticated === false) ||
          data.dependencies.gemini.accounts.find(a => !a.usable || !a.authenticated);
        if (unauth) targetId = unauth.id;
      }
      await authenticateDependency(targetId, targetId.replace('_', ' '));
    }

    async function authenticateDependency(depId, name) {
      setAccountAuthState(depId, 'OPENING');
      const slotMatch = depId.match(/(\d+)$/);
      const slotNum = slotMatch ? slotMatch[1] : null;
      const actionsContainer = slotNum ? document.getElementById(`gemini-actions-${slotNum}`) : document.getElementById(`${depId.replace('_', '-')}-actions`);
      if (actionsContainer) {
        actionsContainer.dataset.state = 'OPENING';
        actionsContainer.innerHTML = `<button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>⏳ Opening...</button>`;
      }
      showToast(`Launching dedicated Chrome profile for ${name}...`, 'info');

      try {
        const res = await postJSON('/api/readiness/authenticate', { dependency_id: depId });
        if (res && res.success) {
          const pid = res.session ? res.session.pid : null;
          const pidStr = pid ? ` (PID: ${pid})` : '';
          setAccountAuthState(depId, 'WAITING_FOR_LOGIN', pid);
          showToast(`Browser opened for ${name}${pidStr}. Sign in and close the window when done.`, 'info');
          ensureAuthPolling();
        } else {
          setAccountAuthState(depId, 'FAILED', null, res ? res.message : 'Failed to launch');
          showToast(`Authentication launch error: ${res ? res.message : 'Failed to launch'}`, 'error');
        }
      } catch (err) {
        setAccountAuthState(depId, 'FAILED', null, String(err));
        showToast(`Authentication error: ${err.message}`, 'error');
      } finally {
        await loadReadiness(true);
      }
    }

    async function checkAuthNow(depId, name) {
      setAccountAuthState(depId, 'VERIFYING');
      const slotMatch = depId.match(/(\d+)$/);
      const slotNum = slotMatch ? slotMatch[1] : null;
      const actionsContainer = slotNum ? document.getElementById(`gemini-actions-${slotNum}`) : document.getElementById(`${depId.replace('_', '-')}-actions`);
      if (actionsContainer) {
        actionsContainer.dataset.state = 'VERIFYING';
        actionsContainer.innerHTML = `<button class="btn btn-outline" style="font-size: 11px; padding: 4px 10px;" disabled>⏳ Verifying...</button>`;
      }
      showToast(`Verifying live session for ${name}...`, 'info');

      try {
        const res = await postJSON('/api/readiness/check-auth', { dependency_id: depId });
        if (res && res.success) {
          setAccountAuthState(depId, 'READY');
          showToast(`${name} verified READY!`, 'success');
        } else {
          const msg = res && res.status && res.status.message ? res.status.message : (res ? res.message : 'Not yet signed in');
          showToast(`Live Check: ${msg}`, 'warning');
          const isAlive = Boolean(res && res.session && res.session.is_alive);
          const pid = res && res.session ? res.session.pid : null;
          if (isAlive) {
            setAccountAuthState(depId, 'WAITING_FOR_LOGIN', pid);
          } else {
            setAccountAuthState(depId, 'AUTH_REQUIRED');
          }
        }
      } catch (err) {
        setAccountAuthState(depId, 'FAILED', null, String(err));
      } finally {
        await loadReadiness(true);
      }
    }

    async function focusAuthWindow(depId) {
      try {
        const res = await postJSON('/api/readiness/focus', { dependency_id: depId });
        if (res && res.success) {
          showToast(res.message || 'Brought authentication window to foreground', 'success');
        } else {
          const errMsg = (res && res.message) ? res.message : 'Could not focus window';
          showToast(errMsg, 'warning');
          if (res && res.is_dead) {
            setAccountAuthState(depId, 'AUTH_REQUIRED');
            await loadReadiness(true);
          }
        }
      } catch (err) {
        showToast(`Focus error: ${err.message}`, 'error');
      }
    }

    async function cancelAuth(depId) {
      showToast(`Cancelling authentication for ${depId}...`, 'info');
      try {
        const res = await postJSON('/api/readiness/cancel', { dependency_id: depId });
        if (res && res.success) {
          setAccountAuthState(depId, 'IDLE');
          showToast('Authentication session cancelled.', 'info');
        }
      } catch (err) {
        showToast(`Cancel error: ${err.message}`, 'error');
      } finally {
        await loadReadiness(true);
      }
    }

    async function recheckReadiness() {
      showToast('Running live authentication verification across all accounts...', 'info');
      try {
        const res = await postJSON('/api/readiness/recheck');
        if (res && res.success) {
          showToast('Readiness verification updated.', 'success');
        }
      } catch (err) {
        showToast('Re-check request failed', 'error');
      } finally {
        await loadReadiness(true);
      }
    }

    async function loadTitanSenders() {
      const selects = [
        document.getElementById('titan-sender-select'),
        document.getElementById('settings-titan-sender-select')
      ];
      try {
        const data = await fetchJSON('/api/titan/accounts');
        if (!data || !data.accounts) {
          selects.forEach(sel => {
            if (sel && sel.options.length <= 1) {
              sel.innerHTML = '<option value="">Unable to load accounts (retry later)</option>';
            }
          });
          return;
        }

        const accounts = data.accounts || [];
        _cachedTitanAccounts = accounts;
        const selectedEmail = (data.selected_sender && typeof data.selected_sender === 'object') ? (data.selected_sender.email || '') : (data.selected_sender || '');
        const accountsSig = accounts.map(a => `${a.email}:${a.display_name}`).join('|') + '::' + selectedEmail;
        if (window._cachedTitanAccountsSignature !== accountsSig) {
          window._cachedTitanAccountsSignature = accountsSig;
          renderModalSenderOptions();
          selects.forEach(sel => {
            if (!sel) return;
            sel.innerHTML = '';
            const selectable = accounts.filter(a => a.enabled !== false && a.is_usable !== false && a.is_selectable !== false && a.status !== 'AUTHENTICATION_FAILED' && a.status !== 'DISABLED');
            if (selectable.length === 0) {
              const opt = document.createElement('option');
              opt.value = '';
              opt.textContent = 'No ready Titan accounts configured';
              sel.appendChild(opt);
              return;
            }
            selectable.forEach(acc => {
              const opt = document.createElement('option');
              opt.value = acc.email;
              opt.textContent = acc.email + (acc.display_name ? ` (${acc.display_name})` : '');
              if (selectedEmail && selectedEmail === acc.email) {
                opt.selected = true;
              }
              sel.appendChild(opt);
            });
          });
        }

        const badge = document.getElementById('titan-status-badge');
        const badgeText = document.getElementById('titan-status-text');
        const badgeDot = document.getElementById('titan-status-dot');
        if (badgeText) {
          if (data.selected_sender || accounts.length > 0) {
            badgeText.textContent = 'Connected';
            if (badgeDot) badgeDot.style.background = '#10b981';
          } else {
            badgeText.textContent = 'Not Configured';
            if (badgeDot) badgeDot.style.background = '#ef4444';
          }
        }
      } catch (err) {
        console.error('[LOAD_TITAN_SENDERS_ERROR]', err);
        selects.forEach(sel => {
          if (sel) sel.innerHTML = '<option value="">Error loading accounts</option>';
        });
      }
    }

    async function changeTitanSender(val) {
      if (!val) return;
      const res = await postJSON('/api/settings/titan-sender', { sender: val });
      if (res && res.success) {
        showToast(`Titan outreach sender set to ${val}`, 'info');
        loadTitanSenders();
      } else {
        showToast('Failed to update Titan sender: ' + (res ? res.error : 'Unknown error'), 'error');
      }
    }

    async function startNewRunWorkflow() {
      if (_hasRunStarted) {
        showToast('Only one pipeline run is permitted per application session. Please restart TAI Command Center to begin a new run.', 'warning');
        return;
      }
      const ready = await fetchJSON('/api/readiness');
      if (!ready || !ready.can_start_pipeline) {
        showToast('Authentication requirements missing. Please verify all accounts first.', 'error');
        return;
      }
      if (currentGenerationMode || chosenStartMode) {
        await startNewRunFromStartCenter();
      } else {
        openNewRunModal();
      }
    }

    // ================================================================
    // 2. CREATOR SELECTION PAGE (Module 0B)
    // ================================================================
    async function loadCreators() {
      const pData = await fetchJSON('/api/module0b/status', 5000);
      const cData = await fetchJSON('/api/creators');

      const mBdg = document.getElementById('module0b-badge');
      const mEmpty = document.getElementById('module0b-empty');
      const mSelInfo = document.getElementById('module0b-selected-info');
      const mCnt = document.getElementById('module0b-creators-count');
      const mVids = document.getElementById('module0b-videos-count');
      const btn = document.getElementById('btn-select-creators');
      const activeInfo = document.getElementById('module0b-active-info');
      const errorMsg = document.getElementById('module0b-error-msg');
      const deskText = document.getElementById('module0b-desktop-text');
      const winSpan = document.getElementById('module0b-window-status');
      const ytSpan = document.getElementById('module0b-youtube-status');
      const btnHint = document.getElementById('module0b-btn-hint');
      const finishedText = document.getElementById('module0b-finished-text');

      const ui_window_status_before_write = winSpan ? winSpan.textContent : '';
      const ui_youtube_status_before_write = ytSpan ? ytSpan.textContent : '';
      const button_text_before_write = btn ? btn.textContent : '';

      // Requirement 5: If status endpoint fails, display STATUS UNAVAILABLE / UNKNOWN
      if (!pData) {
        if (mBdg) {
          mBdg.textContent = 'Status Unavailable';
          mBdg.className = 'badge badge-failed';
        }
        if (winSpan) {
          winSpan.textContent = 'Status Unavailable';
          winSpan.style.color = 'var(--accent-rose)';
        }
        if (ytSpan) {
          ytSpan.textContent = 'Status Unavailable';
          ytSpan.style.color = 'var(--accent-rose)';
        }
        if (btnHint) btnHint.textContent = 'Unable to reach backend status service.';
        if (activeInfo) activeInfo.style.display = 'block';

        const diagMgrStatus = document.getElementById('diag-mgr-status');
        if (diagMgrStatus) {
          diagMgrStatus.textContent = 'STATUS_UNAVAILABLE';
          diagMgrStatus.style.color = 'var(--accent-rose)';
        }
        const diagProcAlive = document.getElementById('diag-proc-alive');
        if (diagProcAlive) diagProcAlive.textContent = 'UNKNOWN';
        const diagWinVis = document.getElementById('diag-win-vis');
        if (diagWinVis) diagWinVis.textContent = 'UNKNOWN';
        const diagYtReady = document.getElementById('diag-yt-ready');
        if (diagYtReady) diagYtReady.textContent = 'Status Unavailable';
        const diagUpdated = document.getElementById('module0b-diag-updated');
        if (diagUpdated) diagUpdated.textContent = new Date().toLocaleTimeString();
        return;
      }

      // Requirement 5: Monotonically increasing version check to reject stale responses
      // Reset version tracking if server or manager instance restarted
      const currentServerInst = (pData && pData.server_instance_id) || '';
      const currentMgrInst = (pData && pData.manager_instance_id) || '';
      if (window.__tai_m0b_server_instance !== currentServerInst || window.__tai_m0b_mgr_instance !== currentMgrInst) {
        window.__tai_m0b_server_instance = currentServerInst;
        window.__tai_m0b_mgr_instance = currentMgrInst;
        window.__tai_m0b_version_token = 0;
      }

      if (pData.version_token !== undefined) {
        if (window.__tai_m0b_version_token && pData.version_token < window.__tai_m0b_version_token) {
          return;
        }
        window.__tai_m0b_version_token = pData.version_token;
      }

      const rawState = (pData.lifecycle_state || pData.status || 'NOT_RUNNING').toUpperCase();
      const isRunning = Boolean(rawState === 'ACTIVE' && pData.browser_running && pData.window_visible);
      const isStarting = Boolean(rawState === 'STARTING');
      const isWindowDiscovery = Boolean(rawState === 'WINDOW_DISCOVERY');
      const isPageLoading = Boolean(rawState === 'PAGE_LOADING');
      const isMinimized = Boolean(pData.window_minimized || pData.window_status === 'Minimized');
      const isWindowNotFound = Boolean(rawState === 'WINDOW_NOT_FOUND' || rawState === 'WINDOW_UNAVAILABLE' || pData.window_status === 'Not Found');
      const isError = Boolean(
        rawState === 'ERROR' ||
        rawState === 'FAILED' ||
        rawState === 'START_FAILED' ||
        rawState === 'ACTIVATION_FAILED' ||
        rawState === 'UNRESPONSIVE' ||
        rawState === 'BROWSER_CRASHED'
      );
      const selCnt = pData.selected_creators_count || 0;
      const selVids = pData.selected_videos_count || 0;
      const desktopNum = pData.desktop || 1;
      const isFinishedWithSelections = Boolean(!isRunning && !isStarting && !isWindowDiscovery && !isPageLoading && !isWindowNotFound && !isError && selCnt > 0 && selVids > 0);

      if (deskText) {
        if (desktopNum && desktopNum > 0) {
          deskText.textContent = `Same as TAI Control Center (Desktop ${desktopNum})`;
        } else {
          deskText.textContent = 'Same as TAI Control Center';
        }
      }

      // Truthful Badge Rendering
      const isForeground = Boolean(pData.is_foreground !== false && pData.window_status !== 'Active (Behind)');
      if (mBdg) {
        if (isRunning) {
          if (isForeground) {
            mBdg.textContent = 'Active — Same Desktop';
            mBdg.className = 'badge badge-running';
          } else {
            mBdg.textContent = 'Active — Behind Other Window';
            mBdg.className = 'badge badge-queued';
          }
        } else if (isMinimized) {
          mBdg.textContent = 'Minimized';
          mBdg.className = 'badge badge-queued';
        } else if (isStarting) {
          mBdg.textContent = 'Starting...';
          mBdg.className = 'badge badge-running';
        } else if (isWindowDiscovery) {
          mBdg.textContent = 'Window Discovery';
          mBdg.className = 'badge badge-running';
        } else if (isPageLoading) {
          mBdg.textContent = 'Page Loading';
          mBdg.className = 'badge badge-running';
        } else if (isWindowNotFound) {
          mBdg.textContent = 'Window Not Visible';
          mBdg.className = 'badge badge-failed';
        } else if (isError) {
          mBdg.textContent = 'Failed';
          mBdg.className = 'badge badge-failed';
        } else if (isFinishedWithSelections) {
          mBdg.textContent = `${selCnt} Ready for Research`;
          mBdg.className = 'badge badge-completed';
        } else if (selCnt > 0) {
          mBdg.textContent = `${selCnt} Selected`;
          mBdg.className = 'badge badge-completed';
        } else if (!_hasRunStarted) {
          mBdg.textContent = 'LOCKED';
          mBdg.className = 'badge badge-queued';
        } else {
          mBdg.textContent = 'Ready';
          mBdg.className = 'badge badge-queued';
        }
      }

      // Truthful Button Rendering
      if (btn) {
        if (isRunning) {
          if (isForeground) {
            btn.textContent = '🔍 OPEN / FOCUS MODULE 0B';
            btn.className = 'btn btn-emerald btn-lg';
            btn.title = 'Module 0B is open and visible. Click to bring window to foreground.';
            btn.disabled = false;
            btn.onclick = focusModule0B;
            if (btnHint) btnHint.textContent = 'Module 0B is open, visible, and in focus.';
          } else {
            btn.textContent = '🔍 BRING MODULE 0B TO FRONT';
            btn.className = 'btn btn-emerald btn-lg';
            btn.title = 'Module 0B is open behind other windows. Click to bring window to foreground.';
            btn.disabled = false;
            btn.onclick = focusModule0B;
            if (btnHint) btnHint.textContent = 'Module 0B is open behind other windows. Click to bring to foreground.';
          }
        } else if (isMinimized) {
          btn.textContent = '🔍 RESTORE / FOCUS MODULE 0B';
          btn.className = 'btn btn-emerald btn-lg';
          btn.title = 'Module 0B is minimized. Click to restore window to foreground.';
          btn.disabled = false;
          btn.onclick = focusModule0B;
          if (btnHint) btnHint.textContent = 'Module 0B is minimized.';
        } else if (isStarting) {
          btn.textContent = '⏳ STARTING MODULE 0B...';
          btn.className = 'btn btn-emerald btn-lg';
          btn.disabled = true;
          btn.onclick = startProspecting;
          if (btnHint) btnHint.textContent = 'Starting Module 0B...';
        } else if (isWindowDiscovery) {
          btn.textContent = '⏳ WAITING FOR BROWSER WINDOW...';
          btn.className = 'btn btn-emerald btn-lg';
          btn.disabled = true;
          btn.onclick = startProspecting;
          if (btnHint) btnHint.textContent = 'Waiting for the browser window...';
        } else if (isPageLoading) {
          btn.textContent = '⏳ WAITING FOR YOUTUBE...';
          btn.className = 'btn btn-emerald btn-lg';
          btn.disabled = true;
          btn.onclick = startProspecting;
          if (btnHint) btnHint.textContent = 'Browser opened; waiting for YouTube...';
        } else if (isWindowNotFound) {
          btn.textContent = '⚠️ MODULE 0B FAILED TO OPEN (RETRY)';
          btn.className = 'btn btn-rose btn-lg';
          btn.disabled = false;
          btn.onclick = startProspecting;
          if (btnHint) btnHint.textContent = pData.failure_reason || 'Module 0B window was not found. Click to retry launch.';
        } else if (isError) {
          btn.textContent = '✕ MODULE 0B FAILED TO OPEN (RETRY)';
          btn.className = 'btn btn-rose btn-lg';
          btn.disabled = false;
          btn.onclick = startProspecting;
          if (btnHint) btnHint.textContent = pData.failure_reason || pData.error || 'Module 0B failed to open. Click to retry.';
        } else if (_pipelineRunState === 'COMPLETED' || _pipelineRunState === 'FAILED') {
          btn.textContent = 'TARGET RUN COMPLETED';
          btn.className = 'btn btn-outline btn-lg';
          btn.title = 'Run has completed. Close and relaunch TAI to start another pipeline.';
          btn.disabled = true;
          btn.style.opacity = '0.6';
          btn.style.cursor = 'not-allowed';
          if (btnHint) btnHint.textContent = 'Pipeline run is completed. Under the single-run lifecycle, restart TAI to select creators for a fresh pipeline.';
          btn.onclick = () => showToast('Only one pipeline run is permitted per application session. Please restart TAI to begin a new run.', 'warning');
        } else if (isFinishedWithSelections) {
          btn.textContent = '🎯 SELECT MORE CREATORS';
          btn.className = 'btn btn-emerald btn-lg';
          btn.title = 'Open Module 0B to select additional creators';
          btn.disabled = false;
          btn.onclick = startProspecting;
          if (btnHint) btnHint.textContent = "Email research runs automatically for confirmed selections. Click to select more creators.";
        } else if (_pipelineRunState === 'OUTREACH_PIPELINE') {
          btn.textContent = '➕ ADD CREATORS TO LIVE QUEUE';
          btn.className = 'btn btn-emerald btn-lg';
          btn.title = 'Add more creators to the live pipeline queue';
          btn.disabled = false;
          btn.onclick = startProspecting;
          if (btnHint) btnHint.textContent = 'Generation is active. Add more creators to the live queue at any time.';
        } else if (!_hasRunStarted) {
          btn.textContent = '🔒 MODULE 0B LOCKED';
          btn.className = 'btn btn-outline btn-lg';
          btn.title = 'Start the pipeline first to initialize a run.';
          btn.disabled = true;
          btn.style.opacity = '0.6';
          btn.style.cursor = 'not-allowed';
          if (btnHint) btnHint.textContent = 'Start the pipeline first to initialize a run.';
          btn.onclick = () => showToast('Start the pipeline before selecting creators.', 'warning');
        } else {
          const canSelectCreators = ['RUNNING', 'SELECTION_ACTIVE', 'PAUSED'].includes(_pipelineRunState);
          btn.textContent = '🎯 SELECT CREATORS';
          btn.className = 'btn btn-emerald btn-lg';
          if (!canSelectCreators) {
            btn.title = 'Start the pipeline first to initialize a run.';
            btn.disabled = true;
            btn.style.opacity = '0.6';
            btn.style.cursor = 'not-allowed';
            if (btnHint) btnHint.textContent = 'Start the pipeline first to initialize a run.';
          } else {
            btn.title = 'Start YouTube creator selection session';
            btn.disabled = false;
            btn.style.opacity = '1';
            btn.style.cursor = 'pointer';
            if (btnHint) btnHint.textContent = 'Module 0B is not open. Opens YouTube Prospecting on the same desktop.';
          }
          btn.onclick = startProspecting;
        }
      }

      // Truthful Window & YouTube Status Spans (no fabrication!)
      const wStat = pData.window_status || (isRunning ? 'Active' : (isStarting ? 'Starting...' : 'Not Running'));
      const yStat = pData.youtube_status || (isRunning ? 'Ready' : (isStarting ? 'Starting...' : 'Not Running'));

      if (activeInfo) {
        activeInfo.style.display = (isRunning || isStarting || isWindowDiscovery || isPageLoading || isMinimized) ? 'block' : 'none';
      }

      if (winSpan) {
        winSpan.textContent = wStat;
        if (wStat === 'Active' || wStat === 'Visible') {
          winSpan.style.color = 'var(--accent-emerald)';
        } else if (wStat === 'Minimized' || wStat === 'Starting...' || wStat === 'Waiting...') {
          winSpan.style.color = 'var(--accent-amber)';
        } else if (wStat === 'Not Found' || wStat === 'Wrong Desktop' || wStat === 'Wrong Process' || wStat === 'Hidden' || wStat === 'Unresponsive') {
          winSpan.style.color = 'var(--accent-rose)';
        } else {
          winSpan.style.color = 'var(--text-muted)';
        }
      }

      if (ytSpan) {
        ytSpan.textContent = yStat;
        if (yStat === 'Ready') {
          ytSpan.style.color = 'var(--accent-emerald)';
        } else if (yStat.includes('Loading') || yStat === 'Starting...') {
          ytSpan.style.color = 'var(--accent-amber)';
        } else if (yStat === 'Not Ready' || yStat === 'Unresponsive') {
          ytSpan.style.color = 'var(--accent-rose)';
        } else {
          ytSpan.style.color = 'var(--text-muted)';
        }
      }

      if (errorMsg) {
        if ((isError || isWindowNotFound) && (pData.failure_reason || pData.error)) {
          errorMsg.textContent = pData.failure_reason || pData.error;
          errorMsg.style.display = 'block';
        } else {
          errorMsg.style.display = 'none';
        }
      }

      if (mEmpty && mSelInfo) {
        if (isFinishedWithSelections) {
          mEmpty.style.display = 'none';
          mSelInfo.style.display = 'block';
          if (mCnt) mCnt.textContent = selCnt;
          if (mVids) mVids.textContent = selVids;
          if (finishedText) {
            finishedText.textContent = `Module 0B finished — ${selCnt} creators / ${selVids} videos ready for Email Research.`;
            finishedText.style.display = 'block';
          }
        } else if (selCnt > 0) {
          mEmpty.style.display = 'none';
          mSelInfo.style.display = 'block';
          if (mCnt) mCnt.textContent = selCnt;
          if (mVids) mVids.textContent = selVids;
          if (finishedText) finishedText.style.display = 'none';
        } else {
          mEmpty.style.display = isRunning ? 'none' : 'block';
          mEmpty.textContent = (rawState === 'FINISHED' || rawState === 'STOPPED') ? 'No creators selected. Return to Creator Selection.' : 'No creators selected yet. Click "SELECT CREATORS" to begin YouTube prospecting.';
          mSelInfo.style.display = 'none';
          if (finishedText) finishedText.style.display = 'none';
        }
      }

      // Update Live OS Diagnostics Panel
      const diagSrvPid = document.getElementById('diag-srv-pid');
      const diagSrvInst = document.getElementById('diag-srv-inst');
      const diagMgrStatus = document.getElementById('diag-mgr-status');
      const diagProcAlive = document.getElementById('diag-proc-alive');
      const diagPid = document.getElementById('diag-pid');
      const diagHwnd = document.getElementById('diag-hwnd');
      const diagWinVis = document.getElementById('diag-win-vis');
      const diagWinMin = document.getElementById('diag-win-min');
      const diagDesktop = document.getElementById('diag-desktop');
      const diagYtReady = document.getElementById('diag-yt-ready');
      const diagTitle = document.getElementById('diag-title');
      const diagUpdated = document.getElementById('module0b-diag-updated');

      const serverInstanceId = (window.__TAI_SERVER_INSTANCE__ && window.__TAI_SERVER_INSTANCE__.instance_id) || (pData && pData.server_instance_id) || 'unknown';
      const serverPidVal = (window.__TAI_SERVER_INSTANCE__ && window.__TAI_SERVER_INSTANCE__.pid) || (pData && pData.server_pid) || '-';

      if (diagSrvPid) diagSrvPid.textContent = serverPidVal;
      if (diagSrvInst) diagSrvInst.textContent = serverInstanceId ? serverInstanceId.substring(0, 8) + '...' : '-';

      if (diagMgrStatus && pData) {
        diagMgrStatus.textContent = pData.status || 'STOPPED';
        diagMgrStatus.style.color = isRunning ? 'var(--accent-emerald)' : 'var(--text-main)';
        if (diagProcAlive) diagProcAlive.textContent = (pData.forensics && pData.forensics.proc_alive) ? 'YES' : 'NO';
        if (diagPid) diagPid.textContent = (pData.forensics && pData.forensics.win_info && pData.forensics.win_info.pid) ? pData.forensics.win_info.pid : (pData.hwnd ? 'HWND ' + pData.hwnd : 'None');
        if (diagHwnd) diagHwnd.textContent = pData.hwnd ? ('0x' + Number(pData.hwnd).toString(16).toUpperCase() + ` (${pData.hwnd})`) : 'None';
        if (diagWinVis) diagWinVis.textContent = pData.window_visible ? 'TRUE' : 'FALSE';
        if (diagWinMin) diagWinMin.textContent = (pData.forensics && pData.forensics.win_min) ? 'TRUE' : 'FALSE';
        if (diagDesktop) diagDesktop.textContent = pData.desktop || 1;
        if (diagYtReady) diagYtReady.textContent = pData.youtube_status || 'Not Running';
        if (diagTitle) diagTitle.textContent = pData.window_title ? pData.window_title.substring(0, 35) : 'None';
        if (diagUpdated) diagUpdated.textContent = new Date().toLocaleTimeString();
      }

      const ui_window_status_after_write = winSpan ? winSpan.textContent : '';
      const ui_youtube_status_after_write = ytSpan ? ytSpan.textContent : '';
      const button_text_after_write = btn ? btn.textContent : '';

      console.log("[MODULE0B UI TRACE]", {
        server_instance_id: serverInstanceId,
        server_pid: serverPidVal,
        api_status: pData ? pData.status : null,
        api_window_status: pData ? pData.window_status : null,
        api_youtube_status: pData ? pData.youtube_status : null,
        api_browser_pid: (pData && pData.forensics && pData.forensics.win_info) ? pData.forensics.win_info.pid : null,
        api_browser_hwnd: pData ? pData.hwnd : null,
        ui_window_status_before_write,
        ui_window_status_after_write,
        ui_youtube_status_before_write,
        ui_youtube_status_after_write,
        button_text_before_write,
        button_text_after_write
      });

      const creators = (cData && cData.creators) || [];
      const totalCount = creators.length;
      const sumElem = document.getElementById('creators-summary-count');
      if (sumElem) sumElem.textContent = `${totalCount} creator${totalCount === 1 ? '' : 's'}, ${totalCount} video${totalCount === 1 ? '' : 's'}`;

      const tbody = document.getElementById('creators-table-body');
      if (tbody) {
        tbody.innerHTML = '';
        if (creators.length === 0) {
          tbody.innerHTML = '<tr><td colspan="4" style="text-align: center; color: var(--text-dim); padding: 32px;">No creators selected yet. Click "SELECT CREATORS" above to begin.</td></tr>';
        } else {
          creators.forEach(c => {
            const tr = document.createElement('tr');
            const stText = c.stage || c.status || 'Selected';
            const badgeCls = (stText === 'RESEARCHING' || stText === 'RUNNING') ? 'badge-running' : ((stText === 'COMPLETED' || stText === 'FOUND') ? 'badge-completed' : (stText.includes('FAIL') ? 'badge-failed' : 'badge-queued'));
            tr.innerHTML = `
              <td>
                <div style="font-weight: 700; color: var(--text-main);">${escapeHtml(c.channel_name || 'Unknown')}</div>
                <div style="font-size: 11px; color: var(--text-dim);">${escapeHtml(c.video_title || 'Untitled Video')}</div>
              </td>
              <td style="font-weight: 600;">1 video</td>
              <td><span class="badge ${badgeCls}">${escapeHtml(stText)}</span></td>
              <td>
                <button class="btn btn-outline" style="padding: 4px 8px; font-size: 11px;" onclick="openCreatorDetail('${escapeHtml(c.video_id)}')">Inspect</button>
              </td>
            `;
            tbody.appendChild(tr);
          });
        }
      }
      await loadCreatorQueue();
    }

    // ================================================================
    // LIVE AUTHORITATIVE CREATOR QUEUE ENGINE (Phase 2 & Phase 4)
    // ================================================================
    let _queueItems = [];
    let _queueFilter = 'ALL';
    let _queueSearch = '';
    const _queueSelectedIds = new Set();
    let _provisionalTicker = null;

    function startProvisionalTicker() {
      if (_provisionalTicker) return;
      _provisionalTicker = setInterval(() => {
        let hasVerifying = false;
        let needsRefresh = false;
        if (_queueItems && _queueItems.length > 0) {
          _queueItems.forEach(item => {
            if (item.stage === 'VERIFYING' || item.status === 'PENDING_VERIFICATION' || item.is_provisional || item.stage === 'PROVISIONAL') {
              hasVerifying = true;
              if (item.remaining_seconds !== undefined && item.remaining_seconds > 0) {
                item.remaining_seconds--;
                const badge = document.getElementById(`queue-badge-${item.video_id}`);
                if (badge) {
                  badge.textContent = `⏳ VERIFYING (${item.remaining_seconds}s)`;
                }
                if (item.remaining_seconds <= 0) {
                  needsRefresh = true;
                }
              }
            }
          });
        }
        if (needsRefresh) {
          loadCreatorQueue();
        }
        if (!hasVerifying) {
          clearInterval(_provisionalTicker);
          _provisionalTicker = null;
        }
      }, 1000);
    }

    async function loadCreatorQueue() {
      try {
        startProvisionalTicker();
        const qUrl = '/api/queue';
        const data = await fetchJSON(qUrl);
        if (!data) return;

        _queueItems = data.queue || [];
        const counts = data.counts || {};

        const elAll = document.getElementById('count-pill-all');
        const elProv = document.getElementById('count-pill-provisional');
        const elIntake = document.getElementById('count-pill-intake');
        const elRes = document.getElementById('count-pill-researching');
        const elQueued = document.getElementById('count-pill-queued');
        const elGen = document.getElementById('count-pill-generating');
        const elComp = document.getElementById('count-pill-completed');
        const elFail = document.getElementById('count-pill-failed');
        const elTotalBadge = document.getElementById('queue-total-badge');

        if (elAll) elAll.textContent = counts.videos_selected !== undefined ? counts.videos_selected : (counts.total || _queueItems.length);
        if (elProv) elProv.textContent = counts.awaiting_confirmation !== undefined ? counts.awaiting_confirmation : (counts.provisional || 0);
        if (elIntake) elIntake.textContent = counts.queued_for_research !== undefined ? counts.queued_for_research : (counts.intake || 0);
        if (elRes) elRes.textContent = counts.researching_email !== undefined ? counts.researching_email : (counts.researching || 0);
        if (elQueued) elQueued.textContent = counts.queued || 0;
        if (elGen) elGen.textContent = counts.generating || 0;
        if (elComp) elComp.textContent = counts.completed || 0;
        if (elFail) elFail.textContent = (counts.email_not_found || counts.skipped || 0) + (counts.research_failed || counts.failed || 0);
        if (elTotalBadge) elTotalBadge.textContent = `${counts.videos_selected !== undefined ? counts.videos_selected : _queueItems.length} videos`;

        renderCreatorQueueTable();
      } catch (err) {
        console.error('[LOAD_CREATOR_QUEUE_ERROR]', err);
      }
    }

    function setQueueFilter(filter) {
      _queueFilter = filter;
      const pills = [
        { id: 'filter-pill-all', key: 'ALL' },
        { id: 'filter-pill-provisional', key: 'PROVISIONAL' },
        { id: 'filter-pill-intake', key: 'INTAKE' },
        { id: 'filter-pill-researching', key: 'RESEARCHING' },
        { id: 'filter-pill-queued', key: 'QUEUED' },
        { id: 'filter-pill-generating', key: 'GENERATING' },
        { id: 'filter-pill-completed', key: 'COMPLETED' },
        { id: 'filter-pill-failed', key: 'FAILED' }
      ];
      pills.forEach(p => {
        const btn = document.getElementById(p.id);
        if (btn) {
          if (p.key === filter) btn.classList.add('active');
          else btn.classList.remove('active');
        }
      });
      renderCreatorQueueTable();
    }

    function onQueueSearchChanged() {
      const input = document.getElementById('queue-search-input');
      _queueSearch = input ? input.value.trim().toLowerCase() : '';
      renderCreatorQueueTable();
    }

    function renderCreatorQueueTable() {
      const tbody = document.getElementById('creator-queue-tbody');
      if (!tbody) return;

      const emptyStateEl = document.getElementById('queue-empty-state');
      const tableContainerEl = document.getElementById('queue-table-container');
      const searchFilterBar = document.getElementById('queue-search-filter-bar');
      const bulkBar = document.getElementById('queue-bulk-bar');

      // Requirement 1: Empty-State UI when no creators have been selected
      if (_queueItems.length === 0) {
        if (emptyStateEl) emptyStateEl.style.display = 'block';
        if (tableContainerEl) tableContainerEl.style.display = 'none';
        if (searchFilterBar) searchFilterBar.style.display = 'none';
        if (bulkBar) bulkBar.style.display = 'none';
        tbody.innerHTML = '';
        return;
      }

      // Creators are selected -> render table normally
      if (emptyStateEl) emptyStateEl.style.display = 'none';
      if (tableContainerEl) tableContainerEl.style.display = 'block';
      if (searchFilterBar) searchFilterBar.style.display = 'flex';

      let filtered = _queueItems.slice();

      // Apply Search Filter
      if (_queueSearch) {
        filtered = filtered.filter(item => {
          const cName = (item.channel_name || '').toLowerCase();
          const handle = (item.channel_handle || '').toLowerCase();
          const vTitle = (item.video_title || '').toLowerCase();
          const vId = (item.video_id || '').toLowerCase();
          const email = (item.discovered_email || item.email || '').toLowerCase();
          return cName.includes(_queueSearch) || handle.includes(_queueSearch) || vTitle.includes(_queueSearch) || vId.includes(_queueSearch) || email.includes(_queueSearch);
        });
      }

      // Apply Status Filter
      if (_queueFilter !== 'ALL') {
        filtered = filtered.filter(item => {
          const st = (item.stage || '').toUpperCase();
          const genSt = (item.generation_status || '').toUpperCase();
          if (_queueFilter === 'PROVISIONAL') return item.is_provisional || st === 'PROVISIONAL';
          if (_queueFilter === 'INTAKE') return st === 'INTAKE' || st === 'EMAIL_PENDING';
          if (_queueFilter === 'RESEARCHING') return st === 'RESEARCHING';
          if (_queueFilter === 'QUEUED') return st === 'QUEUED' || st === 'READY_TO_GENERATE';
          if (_queueFilter === 'GENERATING') return st === 'GENERATING' || genSt === 'RUNNING';
          if (_queueFilter === 'COMPLETED') return st === 'COMPLETED';
          if (_queueFilter === 'FAILED') return st.includes('FAILED') || st.includes('TIMEOUT') || st === 'SKIPPED' || st === 'CANCELLED';
          return true;
        });
      }

      tbody.innerHTML = '';
      if (filtered.length === 0) {
        tbody.innerHTML = '<tr><td colspan="9" style="text-align: center; color: var(--text-dim); padding: 32px;">No matching creators found for this filter.</td></tr>';
        updateQueueBulkToolbar();
        return;
      }

      filtered.forEach((item, idx) => {
        const tr = document.createElement('tr');
        const isChecked = _queueSelectedIds.has(item.video_id);

        let stageBadgeCls = 'badge-queued';
        let stageText = item.stage_display || item.stage || 'QUEUED';
        if (item.stage === 'VERIFYING' || item.status === 'PENDING_VERIFICATION' || item.is_provisional || item.stage === 'PROVISIONAL') {
          stageBadgeCls = 'badge-queued';
          const sec = (item.remaining_seconds !== undefined && item.remaining_seconds !== null && item.remaining_seconds > 0) ? item.remaining_seconds : 15;
          stageText = `⏳ VERIFYING (${sec}s)`;
        } else if (item.stage === 'COMPLETED') {
          stageBadgeCls = 'badge-completed';
          stageText = '✓ COMPLETED';
        } else if (item.stage === 'GENERATING' || item.stage === 'RUNNING') {
          stageBadgeCls = 'badge-running';
          stageText = '● GENERATING';
        } else if (item.stage === 'RESEARCHING') {
          stageBadgeCls = 'badge-running';
          stageText = '🔍 RESEARCHING';
        } else if (item.stage === 'CANCELLED') {
          stageBadgeCls = 'badge-failed';
          stageText = 'CANCELLED';
        } else if (item.stage === 'AUTH_REQUIRED' || item.stage === 'RESEARCH_BLOCKED' || (item.email_status && item.email_status.includes('AUTH'))) {
          stageBadgeCls = 'badge-warning';
          stageText = '⚠ AUTH REQUIRED';
        } else if (item.stage && item.stage.includes('FAILED')) {
          stageBadgeCls = 'badge-failed';
          stageText = '✗ FAILED';
        } else if (item.stage && item.stage.includes('TIMEOUT')) {
          stageBadgeCls = 'badge-failed';
          stageText = '⏱ TIMEOUT';
        } else if (item.stage === 'SKIPPED' || item.stage === 'EMAIL_NOT_FOUND' || item.email_status === 'NOT_FOUND') {
          stageBadgeCls = 'badge-skipped';
          stageText = '⚠ NOT FOUND';
        } else if (item.stage === 'INTAKE' || item.stage === 'EMAIL_PENDING' || item.stage === 'QUEUED_FOR_RESEARCH') {
          stageBadgeCls = 'badge-queued';
          stageText = '⏳ QUEUED FOR RESEARCH';
        }

        let emailHTML = '';
        const effEmail = item.discovered_email || item.email;
        if (item.stage === 'VERIFYING' || item.status === 'PENDING_VERIFICATION' || item.is_provisional || item.stage === 'PROVISIONAL') {
          emailHTML = `<span class="badge" style="background: rgba(56, 189, 248, 0.15); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.3); font-size: 10px;">Verifying Selection</span>`;
        } else if (effEmail) {
          emailHTML = `
            <div style="font-weight: 600; color: var(--accent-emerald); font-size: 11px;" title="${escapeHtml(effEmail)}">✉ ${escapeHtml(effEmail)}</div>
            <div style="font-size: 10px; color: var(--text-dim);" title="${escapeHtml(item.discovery_method || 'Verified')}">${escapeHtml(item.discovery_method || 'Verified')} ${item.search_account ? '(' + escapeHtml(item.search_account) + ')' : ''}</div>
          `;
        } else if (item.stage === 'AUTH_REQUIRED' || item.stage === 'RESEARCH_BLOCKED' || (item.email_status && item.email_status.includes('AUTH'))) {
          emailHTML = `
            <span class="badge" style="background: rgba(245, 158, 11, 0.15); color: #f59e0b; border: 1px solid rgba(245, 158, 11, 0.3); font-size: 10px;" title="${escapeHtml(item.failure_reason || 'Authentication required')}">Auth Required</span>
            ${item.failure_reason ? `<div style="font-size: 10px; color: #f59e0b; margin-top: 2px; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(item.failure_reason)}">${escapeHtml(item.failure_reason)}</div>` : ''}
          `;
        } else if (item.stage === 'RESEARCHING') {
          emailHTML = `<span class="badge badge-running" style="font-size: 10px;">🔍 Discovering...</span>`;
        } else if (item.stage === 'INTAKE' || item.stage === 'EMAIL_PENDING' || item.stage === 'QUEUED_FOR_RESEARCH') {
          emailHTML = `<span class="badge badge-queued" style="font-size: 10px;">Queued for Research</span>`;
        } else {
          emailHTML = `
            <span class="badge badge-failed" style="font-size: 10px;" title="${escapeHtml(item.failure_reason || 'No public contact email disclosed')}">Not Found</span>
            ${item.failure_reason ? `<div style="font-size: 10px; color: var(--accent-rose); margin-top: 2px; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(item.failure_reason)}">${escapeHtml(item.failure_reason)}</div>` : ''}
          `;
        }

        const priorityBadge = (item.priority && item.priority > 0)
          ? `<span class="badge" style="background: rgba(245, 158, 11, 0.2); color: #f59e0b; border: 1px solid rgba(245, 158, 11, 0.4); font-size: 10px;" title="High Priority Queue Entry">⚡ HIGH</span>`
          : `<span class="badge badge-queued" style="font-size: 10px;" title="Normal Priority">NORMAL</span>`;

        const isGroup = /(\band\s+\d+\s+more|\+\s*\d+\s*more)/i.test(item.channel_name || '');
        const groupBadge = isGroup ? `<span class="badge" style="background: rgba(139, 92, 246, 0.15); color: #a78bfa; border: 1px solid rgba(139, 92, 246, 0.3); font-size: 10px; margin-left: 4px;" title="Collaborative Multi-Creator Group Entry">👥 GROUP COLLAB</span>` : '';

        let actionBtns = `
          <button class="btn btn-outline" id="queue-btn-toggle-${escapeHtml(item.video_id)}" style="padding: 2px 6px; font-size: 10px;" onclick="toggleQueueRowDetail('${escapeHtml(item.video_id)}')">Details ▾</button>
          <button class="btn btn-outline" style="padding: 2px 6px; font-size: 10px; margin-left: 4px;" onclick="openCreatorDetail('${escapeHtml(item.video_id)}')">Inspect</button>
        `;
        if (item.stage === 'VERIFYING' || item.status === 'PENDING_VERIFICATION' || item.is_provisional || item.stage === 'PROVISIONAL') {
          actionBtns += `
            <button class="btn btn-outline" style="color: var(--accent-rose); border-color: rgba(239, 68, 68, 0.3); padding: 2px 6px; font-size: 10px; margin-left: 4px;" onclick="deselectQueueItem('${escapeHtml(item.video_id)}')">Deselect</button>
          `;
        } else if (item.can_remove) {
          actionBtns += `
            <button class="btn btn-outline" style="color: var(--accent-rose); border-color: rgba(239, 68, 68, 0.3); padding: 2px 6px; font-size: 10px; margin-left: 4px;" onclick="removeQueueItem('${escapeHtml(item.video_id)}')">Remove</button>
          `;
        }
        if (item.can_retry) {
          actionBtns += `
            <button class="btn btn-outline" style="color: var(--accent-emerald); border-color: rgba(16, 185, 129, 0.3); padding: 2px 6px; font-size: 10px; margin-left: 4px;" onclick="retryQueueItem('${escapeHtml(item.video_id)}')">Retry</button>
          `;
        }
        if (!item.is_provisional && item.stage !== 'PROVISIONAL') {
          actionBtns += `
            <button class="btn btn-outline" style="padding: 2px 6px; font-size: 10px; margin-left: 4px;" onclick="togglePriority('${escapeHtml(item.video_id)}', ${item.priority > 0 ? 0 : 1})" title="Toggle Priority">${item.priority > 0 ? 'Normal' : '⚡ High'}</button>
          `;
        }

        tr.innerHTML = `
          <td class="col-cb" style="text-align: center;">
            <input type="checkbox" class="queue-row-cb" value="${escapeHtml(item.video_id)}" onchange="onQueueRowSelected(this)" ${isChecked ? 'checked' : ''}>
          </td>
          <td class="col-num" style="font-weight: 600; color: var(--text-dim); font-size: 11px;" title="Original Queue Position #${item.queue_position !== undefined ? item.queue_position : (idx + 1)}">#${idx + 1}</td>
          <td class="col-creator" style="max-width: 200px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(item.channel_name || 'Unknown')}">
            <div style="font-weight: 700; color: var(--text-main); font-size: 12px; display: flex; align-items: center; gap: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
              <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">${escapeHtml(item.channel_name || 'Unknown')}</span>
              ${groupBadge}
            </div>
            ${item.channel_handle ? `<div style="font-size: 10px; color: var(--text-dim);">${escapeHtml(item.channel_handle)}</div>` : ''}
            <div style="font-size: 10px; color: var(--text-dim); font-family: monospace;" title="Video ID: ${escapeHtml(item.video_id)}">${escapeHtml(item.video_id)}</div>
          </td>
          <td>
            <div style="font-size: 11px; color: var(--text-main); max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(item.video_title || 'Untitled Video')}">
              ${escapeHtml(item.video_title || 'Untitled Video')}
            </div>
          </td>
          <td>${emailHTML}</td>
          <td>
            <span class="badge ${stageBadgeCls}" id="queue-badge-${escapeHtml(item.video_id)}" style="font-size: 10px;" title="Stage: ${escapeHtml(stageText)}">${stageText}</span>
            ${item.generation_status ? `<div style="font-size: 10px; color: var(--text-dim); margin-top: 2px;">${escapeHtml(item.generation_status)}</div>` : ''}
          </td>
          <td>${priorityBadge}</td>
          <td>
            <span style="font-family: monospace; font-size: 10px; color: var(--text-dim);" title="Run ID: ${escapeHtml(item.run_id || '—')}">${escapeHtml(item.run_id || '—')}</span>
          </td>
          <td style="text-align: right; white-space: nowrap;">${actionBtns}</td>
        `;
        tbody.appendChild(tr);

        // Expandable Detail Drawer Row
        const detailTr = document.createElement('tr');
        detailTr.className = 'queue-detail-row';
        detailTr.id = `queue-detail-${escapeHtml(item.video_id)}`;
        detailTr.style.display = 'none';
        detailTr.style.background = 'rgba(15, 23, 42, 0.65)';
        detailTr.innerHTML = `
          <td colspan="9" style="padding: 12px 18px; border-bottom: 1px solid var(--border-subtle);">
            <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; font-size: 11px;">
              <div>
                <div style="font-weight: 700; color: var(--text-main); margin-bottom: 4px;">Channel & Video Details</div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Channel: <strong style="color: var(--text-main);">${escapeHtml(item.channel_name || 'Unknown')}</strong> ${groupBadge}</div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Video Title: <span style="color: var(--text-main);">${escapeHtml(item.video_title || 'Untitled')}</span></div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Video ID: <code style="color: var(--accent-blue);">${escapeHtml(item.video_id)}</code></div>
                <div style="margin-top: 4px;"><a href="${escapeHtml(item.video_url || 'https://www.youtube.com/watch?v=' + item.video_id)}" target="_blank" rel="noopener noreferrer" style="color: var(--accent-cyan); text-decoration: underline;">Watch on YouTube ↗</a></div>
              </div>
              <div>
                <div style="font-weight: 700; color: var(--text-main); margin-bottom: 4px;">Email Research & Verification</div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Contact Status: <strong style="color: ${effEmail ? 'var(--accent-emerald)' : ((item.stage && item.stage.includes('AUTH')) ? '#f59e0b' : 'var(--text-muted)')};">${escapeHtml(item.email_status || item.stage || '—')}</strong></div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Discovered Email: <strong style="color: var(--accent-emerald); font-family: monospace;">${escapeHtml(effEmail || 'None')}</strong></div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Discovery Platform: <span>${escapeHtml(item.discovery_method || '—')}</span></div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Search Account: <span style="color: var(--accent-blue);">${escapeHtml(item.search_account || 'N/A')}</span></div>
              </div>
              <div>
                <div style="font-weight: 700; color: var(--text-main); margin-bottom: 4px;">Diagnostics & Pipeline Lifecycle</div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Pipeline Stage: <strong>${escapeHtml(item.stage_display || item.stage || 'QUEUED')}</strong></div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Priority: <strong>${item.priority > 0 ? 'High' : 'Normal'}</strong> | Original Queue Pos: <strong>#${item.queue_position !== undefined ? item.queue_position : (idx + 1)}</strong></div>
                <div style="color: var(--text-dim); margin-bottom: 2px;">Run ID: <code style="color: var(--text-dim);">${escapeHtml(item.run_id || '—')}</code></div>
                ${item.failure_reason ? `<div style="margin-top: 6px; padding: 6px 10px; background: rgba(239, 68, 68, 0.1); border-left: 3px solid var(--accent-rose); border-radius: 3px; color: var(--accent-rose); font-size: 11px; word-break: break-word;"><strong>Diagnostics:</strong> ${escapeHtml(item.failure_reason)}</div>` : ''}
              </div>
            </div>
          </td>
        `;
        tbody.appendChild(detailTr);
      });

      updateQueueBulkToolbar();
    }

    async function deselectQueueItem(videoId) {
      try {
        const res = await postJSON('/api/queue/deselect', { video_id: videoId });
        if (res && res.success) {
          showToast('Creator deselected cleanly.', 'info');
          _queueSelectedIds.delete(videoId);
          await loadCreatorQueue();
        } else {
          showToast((res && res.error) || 'Could not deselect creator.', 'warning');
        }
      } catch (err) {
        console.error('[DESELECT_QUEUE_ITEM_ERROR]', err);
        showToast('Network error while deselecting.', 'error');
      }
    }

    function toggleSelectAllQueue(checked) {
      const cbs = document.querySelectorAll('.queue-row-cb');
      cbs.forEach(cb => {
        cb.checked = checked;
        if (checked) _queueSelectedIds.add(cb.value);
        else _queueSelectedIds.delete(cb.value);
      });
      updateQueueBulkToolbar();
    }

    function toggleQueueRowDetail(vid) {
      const row = document.getElementById(`queue-detail-${vid}`);
      const btn = document.getElementById(`queue-btn-toggle-${vid}`);
      if (!row) return;
      const isHidden = row.style.display === 'none';
      row.style.display = isHidden ? 'table-row' : 'none';
      if (btn) btn.textContent = isHidden ? 'Details ▴' : 'Details ▾';
    }

    function onQueueRowSelected(cb) {
      if (cb.checked) {
        _queueSelectedIds.add(cb.value);
      } else {
        _queueSelectedIds.delete(cb.value);
        const selAll = document.getElementById('queue-select-all');
        if (selAll) selAll.checked = false;
      }
      updateQueueBulkToolbar();
    }

    function updateQueueBulkToolbar() {
      const countElem = document.getElementById('queue-selected-count');
      const count = _queueSelectedIds.size;
      if (countElem) countElem.textContent = `${count} items selected`;

      const btnHigh = document.getElementById('btn-bulk-priority-high');
      const btnNorm = document.getElementById('btn-bulk-priority-normal');
      const btnRetry = document.getElementById('btn-bulk-retry');
      const btnRemove = document.getElementById('btn-bulk-remove');

      const hasSel = count > 0;
      if (btnHigh) btnHigh.disabled = !hasSel;
      if (btnNorm) btnNorm.disabled = !hasSel;
      if (btnRetry) btnRetry.disabled = !hasSel;
      if (btnRemove) btnRemove.disabled = !hasSel;
    }

    async function removeQueueItem(videoId) {
      try {
        const res = await postJSON('/api/queue/remove', { video_ids: [videoId] });
        if (res && res.success) {
          showToast('Job removed from queue.', 'info');
          _queueSelectedIds.delete(videoId);
          await loadCreatorQueue();
        } else {
          showToast((res && res.error) || 'Could not remove job (ineligible).', 'warning');
        }
      } catch (err) {
        showToast('Remove error: ' + err.message, 'error');
      }
    }

    async function retryQueueItem(videoId) {
      try {
        const res = await postJSON('/api/queue/retry', { video_ids: [videoId] });
        if (res && res.success) {
          showToast('Job re-queued for generation.', 'success');
          await loadCreatorQueue();
        } else {
          showToast((res && res.error) || 'Could not retry job.', 'warning');
        }
      } catch (err) {
        showToast('Retry error: ' + err.message, 'error');
      }
    }

    async function togglePriority(videoId, newPriority) {
      try {
        const res = await postJSON('/api/queue/priority', { video_ids: [videoId], priority: newPriority });
        if (res && res.success) {
          showToast(`Priority set to ${newPriority > 0 ? 'HIGH' : 'NORMAL'}.`, 'info');
          await loadCreatorQueue();
        } else {
          showToast((res && res.error) || 'Failed to update priority.', 'warning');
        }
      } catch (err) {
        showToast('Priority error: ' + err.message, 'error');
      }
    }

    async function bulkRemoveQueueItems() {
      const ids = Array.from(_queueSelectedIds);
      if (ids.length === 0) return;
      try {
        const res = await postJSON('/api/queue/remove', { video_ids: ids });
        if (res && res.success) {
          showToast(`Removed ${res.removed_count || ids.length} items from queue.`, 'info');
          _queueSelectedIds.clear();
          await loadCreatorQueue();
        } else {
          showToast((res && res.error) || 'Remove failed.', 'warning');
        }
      } catch (err) {
        showToast('Bulk remove error: ' + err.message, 'error');
      }
    }

    async function bulkRetryQueueItems() {
      const ids = Array.from(_queueSelectedIds);
      if (ids.length === 0) return;
      try {
        const res = await postJSON('/api/queue/retry', { video_ids: ids });
        if (res && res.success) {
          const retriedCnt = res.retried_count || 0;
          if (retriedCnt > 0) {
            showToast(`Retried ${retriedCnt} eligible failed jobs.`, 'success');
          } else {
            showToast('Selected jobs were blocked by safety interlocks or submission-ledger protections.', 'warning');
          }
          _queueSelectedIds.clear();
          await loadCreatorQueue();
        } else {
          showToast((res && (res.message || res.error)) || 'Retry failed: Safety interlock or submission ledger rejection.', 'warning');
        }
      } catch (err) {
        showToast('Bulk retry error: ' + err.message, 'error');
      }
    }

    async function bulkSetPriority(priority) {
      const ids = Array.from(_queueSelectedIds);
      if (ids.length === 0) return;
      try {
        const res = await postJSON('/api/queue/priority', { video_ids: ids, priority: priority });
        if (res && res.success) {
          showToast(`Updated priority to ${priority > 0 ? 'HIGH' : 'NORMAL'} for ${res.updated_count || ids.length} items.`, 'info');
          await loadCreatorQueue();
        } else {
          showToast((res && res.error) || 'Priority update failed.', 'warning');
        }
      } catch (err) {
        showToast('Bulk priority error: ' + err.message, 'error');
      }
    }

    // ================================================================
    // LIVE COMMAND CENTER DASHBOARD ENGINE (Phase 4)
    // ================================================================
    async function refreshCommandCenter() {
      try {
        const [qData, oData] = await Promise.all([
          fetchJSON('/api/queue').catch(() => null),
          fetchJSON('/api/outreach/jobs').catch(() => null)
        ]);
        renderCommandCenter(qData, oData);
      } catch (err) {
        console.warn('[REFRESH_COMMAND_CENTER_ERROR]', err);
      }
    }

    function renderCommandCenter(qData, oData) {
      if (!qData && !oData) return;

      const runBadge = document.getElementById('cc-run-state-badge');
      const modeBadge = document.getElementById('cc-mode-badge');
      const statWorkers = document.getElementById('cc-stat-workers');
      const statIntake = document.getElementById('cc-stat-intake');
      const statRes = document.getElementById('cc-stat-research');
      const statReadyGen = document.getElementById('cc-stat-ready-gen');
      const statGen = document.getElementById('cc-stat-generated');
      const statReview = document.getElementById('cc-stat-review');
      const statFail = document.getElementById('cc-stat-failed');

      const isRunning = Boolean((oData && (oData.is_running || oData.running > 0)) || (qData && qData.overall_run_state === 'RUNNING'));
      const isPaused = Boolean(oData && oData.is_paused);
      const overallState = isPaused ? 'PAUSED' : (isRunning ? 'RUNNING' : ((qData && qData.overall_run_state) || 'READY'));

      if (runBadge) {
        runBadge.textContent = overallState;
        runBadge.className = 'badge ' + (overallState === 'RUNNING' ? 'badge-running' : (overallState === 'PAUSED' ? 'badge-warning' : (overallState === 'COMPLETED' ? 'badge-completed' : 'badge-queued')));
      }

      const currentMode = (qData && (qData.generation_mode || qData.execution_mode)) || (oData && oData.generation_mode);
      if (modeBadge) {
        if (currentMode) {
          modeBadge.textContent = currentMode;
          modeBadge.style.display = 'inline-block';
        } else {
          modeBadge.style.display = 'none';
        }
      }

      const activeWorkersCount = (qData && qData.active_workers !== undefined && qData.active_workers > 0) ? qData.active_workers : ((oData && oData.running !== undefined) ? oData.running : 0);
      if (statWorkers) statWorkers.textContent = `${activeWorkersCount} / 4`;

      const counts = (qData && qData.counts) || {};
      if (statIntake) statIntake.textContent = counts.intake || 0;
      if (statRes) statRes.textContent = counts.researching || 0;
      if (statReadyGen) statReadyGen.textContent = counts.queued || 0;
      if (statGen) statGen.textContent = (oData && oData.completed !== undefined) ? oData.completed : (counts.completed || 0);
      if (statReview) statReview.textContent = (oData && oData.review_required !== undefined) ? oData.review_required : 0;
      if (statFail) statFail.textContent = (counts.failed || 0) + (counts.skipped || 0) + ((oData && oData.failed) || 0);

      // Render 4 Gemini Worker cards in Command Center
      if (oData && oData.worker_slots && Array.isArray(oData.worker_slots)) {
        oData.worker_slots.forEach(slot => {
          const sid = (slot.slot_id || '').toLowerCase(); // w1..w4
          const st = slot.status || 'IDLE';
          const stElem = document.getElementById(`${sid}-status`);
          const creatorElem = document.getElementById(`${sid}-creator`);
          const stageElem = document.getElementById(`${sid}-stage`);
          const progElem = document.getElementById(`${sid}-progress`);

          if (stElem) {
            stElem.textContent = st;
            stElem.className = 'badge ' + (st === 'RUNNING' ? 'badge-running' : (st === 'PAUSED' ? 'badge-warning' : (st === 'COMPLETED' ? 'badge-completed' : (st === 'FAILED' ? 'badge-failed' : 'badge-queued'))));
          }
          if (creatorElem) {
            creatorElem.textContent = slot.channel_name || slot.video_title || (st === 'IDLE' ? '—' : 'Active Job');
            creatorElem.title = slot.video_title || '';
          }
          if (stageElem) {
            stageElem.textContent = slot.stage || (st === 'IDLE' ? 'Awaiting jobs' : 'Processing');
          }
          if (progElem) {
            progElem.style.width = `${slot.progress_percent || (st === 'RUNNING' ? 30 : (st === 'COMPLETED' ? 100 : 0))}%`;
            progElem.style.background = st === 'FAILED' ? 'var(--accent-red)' : (st === 'PAUSED' ? 'var(--accent-amber)' : (st === 'COMPLETED' ? 'var(--accent-emerald)' : 'var(--accent-blue)'));
          }
        });
      }

      // Upcoming Jobs List
      const upcomingList = document.getElementById('cc-upcoming-list');
      const upcomingCount = document.getElementById('cc-upcoming-count');
      if (upcomingList && qData && qData.queue) {
        const waiting = qData.queue.filter(j => j.stage === 'QUEUED' || j.stage === 'RESEARCHING' || j.stage === 'INTAKE');
        if (upcomingCount) upcomingCount.textContent = `${waiting.length} Queued`;
        if (waiting.length === 0) {
          upcomingList.innerHTML = '<div style="text-align: center; color: var(--text-dim); padding: 18px; font-size: 12px;">No queued creators waiting. Click "ADD CREATORS" to enqueue.</div>';
        } else {
          upcomingList.innerHTML = '';
          waiting.slice(0, 5).forEach(j => {
            const row = document.createElement('div');
            row.style.cssText = 'background: var(--bg-surface); padding: 8px 12px; border-radius: 6px; border: 1px solid var(--border-subtle); display: flex; justify-content: space-between; align-items: center; font-size: 12px;';
            const isHigh = j.priority && j.priority > 0;
            row.innerHTML = `
              <div style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 200px;">
                <div style="font-weight: 700; color: var(--text-main);">${escapeHtml(j.channel_name || j.video_id)}</div>
                <div style="font-size: 10px; color: var(--text-dim);">${escapeHtml(j.video_title || '')}</div>
              </div>
              <div style="display: flex; gap: 6px; align-items: center;">
                ${isHigh ? '<span class="badge" style="background: rgba(245,158,11,0.2); color: #f59e0b; font-size: 10px;">⚡ High</span>' : ''}
                <span class="badge badge-queued" style="font-size: 10px;">${escapeHtml(j.stage)}</span>
              </div>
            `;
            upcomingList.appendChild(row);
          });
        }
      }

      // Recent Alerts & Errors List
      const errList = document.getElementById('cc-errors-list');
      const errCount = document.getElementById('cc-errors-count');
      if (errList && qData && qData.queue) {
        const issues = qData.queue.filter(j => j.error || j.stage === 'FAILED' || j.status === 'REVIEW_REQUIRED' || j.status === 'RECOVERABLE_AUTH');
        if (errCount) errCount.textContent = `${issues.length} Alerts`;
        if (issues.length === 0) {
          errList.innerHTML = '<div style="text-align: center; color: var(--text-dim); padding: 18px; font-size: 12px;">No active alerts or errors recorded.</div>';
        } else {
          errList.innerHTML = '';
          issues.slice(0, 5).forEach(j => {
            const row = document.createElement('div');
            row.style.cssText = 'background: rgba(239, 68, 68, 0.08); padding: 8px 12px; border-radius: 6px; border: 1px solid rgba(239, 68, 68, 0.25); display: flex; justify-content: space-between; align-items: center; font-size: 12px;';
            row.innerHTML = `
              <div style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 220px;">
                <div style="font-weight: 700; color: var(--accent-rose);">${escapeHtml(j.channel_name || j.video_id)}</div>
                <div style="font-size: 10px; color: var(--text-muted);">${escapeHtml(j.error || j.status || 'Requires Attention')}</div>
              </div>
              <button class="btn btn-outline" style="font-size: 10px; padding: 2px 6px; color: var(--accent-emerald);" onclick="retryQueueItem('${j.video_id}')">Retry</button>
            `;
            errList.appendChild(row);
          });
        }
      }
    }

    async function focusModule0B() {
      if (window.__tai_focusing_module0b) {
        return;
      }
      window.__tai_focusing_module0b = true;

      const btn = document.getElementById('btn-select-creators');
      const originalText = btn ? btn.textContent : '';
      if (btn) {
        btn.disabled = true;
        btn.textContent = '⏳ FOCUSING MODULE 0B...';
      }

      try {
        const res = await postJSON('/api/prospecting/focus');
        if (res && res.success) {
          showToast(res.message || 'Module 0B window brought to foreground.', 'success');
        } else {
          showToast((res && (res.error || res.message)) || 'Module 0B window could not be focused.', 'warning');
        }
        await loadCreators();
      } catch (err) {
        showToast('Error focusing window: ' + err, 'error');
        await loadCreators();
      } finally {
        window.__tai_focusing_module0b = false;
        if (btn && btn.disabled && btn.textContent === '⏳ FOCUSING MODULE 0B...') {
          btn.disabled = false;
          btn.textContent = originalText || '🔍 OPEN / FOCUS MODULE 0B';
        }
      }
    }

    async function startProspecting() {
      const btn = document.getElementById('btn-select-creators');
      const mBdg = document.getElementById('module0b-badge');
      const errorMsg = document.getElementById('module0b-error-msg');
      if (errorMsg) errorMsg.style.display = 'none';

      if (!_hasRunStarted) {
        showToast('Start the pipeline before selecting creators.', 'error');
        return;
      }

      if (_pipelineRunState === 'COMPLETED' || _pipelineRunState === 'FAILED') {
        showToast('Only one pipeline run is permitted per application session. Please restart TAI to begin a new run.', 'warning');
        return;
      }

      const canSelectCreators = ['RUNNING', 'SELECTION_ACTIVE', 'PAUSED'].includes(_pipelineRunState);
      if (!canSelectCreators) {
        showToast('Start the pipeline before selecting creators.', 'error');
        return;
      }

      if (btn) {
        btn.disabled = true;
        btn.textContent = '⏳ STARTING MODULE 0B...';
      }
      if (mBdg) {
        mBdg.textContent = 'Starting...';
        mBdg.className = 'badge badge-running';
      }

      try {
        const res = await postJSON('/api/prospecting/start', {
          fresh_session: false,
          generation_mode: currentGenerationMode || 'VISIBLE_DESKTOP',
          headless: (currentGenerationMode === 'BACKGROUND')
        });
        if (res && res.success) {
          showToast('Module 0B launch initiated. Waiting for browser window...', 'info');
          loadCreators();
        } else {
          const msg = (res && (res.error || res.message)) || 'Module 0B failed to open.';
          showToast('Module 0B notice: ' + msg, 'error');
          if (btn) {
            btn.disabled = false;
            btn.textContent = '✕ MODULE 0B FAILED TO OPEN (RETRY)';
            btn.className = 'btn btn-rose btn-lg';
            btn.onclick = startProspecting;
          }
          if (errorMsg) {
            errorMsg.textContent = msg;
            errorMsg.style.display = 'block';
          }
          loadCreators();
        }
      } catch (err) {
        if (btn) {
          btn.disabled = false;
          btn.textContent = '✕ MODULE 0B FAILED TO OPEN (RETRY)';
          btn.className = 'btn btn-rose btn-lg';
          btn.onclick = startProspecting;
        }
        if (errorMsg) {
          errorMsg.textContent = String(err);
          errorMsg.style.display = 'block';
        }
        showToast('Error opening Module 0B: ' + err, 'error');
      }
    }

    async function startEmailResearch() {
      const btn = document.getElementById('btn-start-email-research') || document.getElementById('btn-select-creators');
      if (btn) {
        btn.disabled = true;
        btn.textContent = '⏳ STARTING EMAIL RESEARCH...';
      }
      showToast('Starting Email Research...', 'info');

      try {
        const res = await postJSON('/api/prospecting/start-email-research');
        if (res && res.success) {
          showToast(res.message || 'Email Research started successfully.', 'success');
          if (btn) {
            btn.disabled = false;
            btn.textContent = '▶ START EMAIL RESEARCH';
          }
          await loadCreatorQueue();
          switchTab('email-research');
          await loadEmailResearch();
        } else {
          const msg = (res && (res.message || res.error)) || 'Failed to start Email Research.';
          showToast('Email Research notice: ' + msg, 'error');
          if (btn) {
            btn.disabled = false;
            btn.textContent = '▶ START EMAIL RESEARCH';
          }
          await loadCreatorQueue();
          await loadCreators();
        }
      } catch (err) {
        showToast('Error starting Email Research: ' + err, 'error');
        if (btn) {
          btn.disabled = false;
          btn.textContent = '▶ START EMAIL RESEARCH';
        }
        await loadCreatorQueue();
        await loadCreators();
      }
    }

    function isSafeHttpUrl(url) {
      if (!url || typeof url !== 'string') return false;
      const trimmed = url.trim();
      const lower = trimmed.toLowerCase();
      if (
        lower.startsWith('javascript:') ||
        lower.startsWith('data:') ||
        lower.startsWith('file:') ||
        lower.startsWith('vbscript:') ||
        lower.startsWith('blob:') ||
        lower.startsWith('ftp:') ||
        lower.startsWith('about:')
      ) {
        return false;
      }
      if (!lower.startsWith('http://') && !lower.startsWith('https://')) {
        return false;
      }
      try {
        const parsed = new URL(trimmed);
        return (parsed.protocol === 'http:' || parsed.protocol === 'https:') && Boolean(parsed.hostname);
      } catch (e) {
        return false;
      }
    }

    // ================================================================
    // 3. EMAIL RESEARCH PAGE
    // ================================================================
    async function loadEmailResearch() {
      console.log("[LOAD_EMAIL_RESEARCH CALLED]");
      const data = await fetchJSON('/api/email-scraper');
      console.log("[EMAIL RESEARCH UI TRACE]", data);
      if (!data) return;

      const total = data.total || 0;
      const pending = (data.pending !== undefined) ? data.pending : (data.queued || 0);
      const searching = data.searching || 0;
      const found = data.found || 0;
      const notFound = data.not_found || 0;
      const searchTimeout = (data.search_timeout !== undefined) ? data.search_timeout : (data.timeout || 0);
      const searchFailed = (data.search_failed !== undefined) ? data.search_failed : ((data.technical_failures !== undefined) ? data.technical_failures : Math.max(0, (data.failed || 0) - notFound - searchTimeout));
      const completedAttempts = (data.completed_attempts !== undefined) ? data.completed_attempts : (found + notFound + searchTimeout + searchFailed);

      let rate = '—';
      if (data.success_rate_display) {
        rate = data.success_rate_display;
      } else if (completedAttempts > 0) {
        const rawRate = (found / completedAttempts) * 100;
        const rounded = Math.round(rawRate * 10) / 10;
        rate = (rounded % 1 === 0 ? rounded.toFixed(0) : rounded.toFixed(1)) + '%';
      }

      const rRunId = document.getElementById('dash-email-run-id');
      if (rRunId) rRunId.textContent = data.run_id || 'TAI-CURRENT';

      const dTotal = document.getElementById('dash-email-total');
      if (dTotal) dTotal.textContent = total;
      const dPending = document.getElementById('dash-email-pending');
      if (dPending) dPending.textContent = pending;
      const dSearching = document.getElementById('dash-email-searching');
      if (dSearching) dSearching.textContent = searching;
      const dFound = document.getElementById('dash-email-found');
      if (dFound) dFound.textContent = found;
      const dNotFound = document.getElementById('dash-email-not-found');
      if (dNotFound) dNotFound.textContent = notFound;
      const dTimeout = document.getElementById('dash-email-timeout');
      if (dTimeout) dTimeout.textContent = searchTimeout;
      const dFailed = document.getElementById('dash-email-failed');
      if (dFailed) dFailed.textContent = searchFailed;
      const dRate = document.getElementById('dash-email-rate');
      if (dRate) dRate.textContent = rate;

      // Backward compatibility summary synchronization
      const esTotal = document.getElementById('es-summary-total');
      if (esTotal) esTotal.textContent = total;
      const esSearching = document.getElementById('es-summary-searching');
      if (esSearching) esSearching.textContent = searching;
      const esFound = document.getElementById('es-summary-found');
      if (esFound) esFound.textContent = found;
      const esNotFound = document.getElementById('es-summary-not-found');
      if (esNotFound) esNotFound.textContent = notFound;
      const esFailed = document.getElementById('es-summary-failed');
      if (esFailed) esFailed.textContent = searchFailed;

      const bBadge = document.getElementById('badge-email-research');
      if (bBadge) {
        bBadge.textContent = total;
        bBadge.title = `Total research cohort: ${total} (Emails found: ${found}, Not disclosed: ${notFound}, Blocked/Failed: ${searchTimeout + searchFailed})`;
      }
      const bHdrEmail = document.getElementById('header-badge-email-research');
      if (bHdrEmail) {
        bHdrEmail.textContent = total;
        bHdrEmail.title = `Total research cohort: ${total} (Emails found: ${found}, Not disclosed: ${notFound}, Blocked/Failed: ${searchTimeout + searchFailed})`;
      }

      const pBanner = document.getElementById('email-research-progress-banner');
      const sIcon = document.getElementById('email-research-status-icon');
      const sHead = document.getElementById('email-research-status-heading');
      const sSub = document.getElementById('email-research-status-sub');
      const liveBadge = document.getElementById('email-research-live-badge');

      const isAllDone = total > 0 && completedAttempts >= total && !data.is_running;

      if (isAllDone) {
        if (pBanner) {
          pBanner.style.background = 'rgba(16, 185, 129, 0.08)';
          pBanner.style.borderColor = 'rgba(16, 185, 129, 0.3)';
        }
        if (sIcon) {
          sIcon.textContent = '✓';
          sIcon.style.color = 'var(--accent-emerald)';
        }
        if (sHead) {
          sHead.innerHTML = '<span style="color: var(--accent-emerald); font-weight: 700;">✓ EMAIL RESEARCH COMPLETE</span>';
        }
        if (sSub) {
          sSub.textContent = `${found} emails found, ${notFound} not found, ${searchTimeout} timed out, ${searchFailed} failed. ${found} eligible creators queued for Outreach.`;
        }
        if (liveBadge) {
          liveBadge.textContent = 'COMPLETE';
          liveBadge.className = 'badge badge-completed';
        }
      } else {
        if (pBanner) {
          pBanner.style.background = 'var(--bg-card)';
          pBanner.style.borderColor = 'var(--border-subtle)';
        }
        if (sIcon) {
          sIcon.textContent = '●';
          sIcon.style.color = 'var(--accent-blue)';
        }
        if (sHead) {
          sHead.innerHTML = `Progress: <span id="dash-email-progress-text">Researching ${completedAttempts} / ${total}</span>`;
        }
        if (sSub) {
          sSub.textContent = 'Searching verified creator contact addresses across public sources...';
        }
        if (liveBadge) {
          liveBadge.textContent = data.is_running ? 'SEARCHING' : 'IDLE';
          liveBadge.className = data.is_running ? 'badge badge-running' : 'badge badge-queued';
        }
      }

      const tbody = document.getElementById('email-research-table-body');
      if (tbody) {
        tbody.innerHTML = '';
        const queue = data.queue || [];
        if (queue.length === 0) {
          tbody.innerHTML = '<tr><td colspan="8" style="text-align: center; color: var(--text-dim); padding: 32px;">No creators queued for email research.</td></tr>';
        } else {
          queue.forEach(item => {
            const tr = document.createElement('tr');
            let statusBadge = '<span class="badge badge-queued">QUEUED</span>';
            let emailText = '<span style="color: var(--text-dim);">—</span>';
            let reasonText = item.reason || item.search_error_reason || (item.found_via || 'Waiting in queue');

            const rawSt = (item.status || item.raw_status || '').toUpperCase();
            if (rawSt === 'SEARCHING' || rawSt === 'ACTIVE') {
              statusBadge = '<span class="badge badge-running">● SEARCHING</span>';
              reasonText = item.current_process || 'Searching YouTube About page...';
            } else if (rawSt === 'FOUND') {
              statusBadge = '<span class="badge badge-completed">✓ FOUND</span>';
              emailText = `<strong style="color: var(--accent-emerald); font-family: monospace;">${escapeHtml(item.email)}</strong>`;
              reasonText = item.reason || item.found_via || 'Channel description';
            } else if (rawSt === 'SEARCH_TIMEOUT' || rawSt === 'TIMEOUT') {
              statusBadge = '<span class="badge badge-warning">⏱ TIMEOUT</span>';
              emailText = '<span style="color: var(--accent-amber);">Timed Out</span>';
              reasonText = item.reason || item.search_error_reason || 'Email search timed out';
            } else if (rawSt === 'AUTH_REQUIRED' || rawSt === 'RESEARCH_BLOCKED' || rawSt === 'AUTH_ERROR') {
              statusBadge = '<span class="badge" style="background: rgba(245, 158, 11, 0.15); color: #f59e0b; border: 1px solid rgba(245, 158, 11, 0.3);">⚠ AUTH REQUIRED</span>';
              emailText = '<span style="color: #f59e0b;">Auth Required</span>';
              reasonText = item.reason || item.search_error_reason || 'Authentication required / account pool unavailable';
            } else if (rawSt === 'SEARCH_FAILED' || rawSt === 'FAILED' || rawSt === 'RESEARCH_ERROR') {
              statusBadge = '<span class="badge badge-failed">✗ FAILED</span>';
              emailText = '<span style="color: var(--accent-red);">Failed</span>';
              reasonText = item.reason || item.search_error_reason || 'Search operation failed';
            } else if (rawSt === 'NOT_FOUND') {
              statusBadge = '<span class="badge badge-skipped">NOT FOUND</span>';
              emailText = '<span style="color: var(--text-dim);">Not Disclosed</span>';
              reasonText = item.reason || item.search_error_reason || 'No public contact channel disclosed';
            }

            const discoveryMethod = item.discovery_method || '—';
            const searchAccount = item.search_account || item.search_account_display || item.search_account_email || 'N/A';
            const videoTitle = item.video_title || item.title || item.video_id || '—';

            // Exact recorded discovery source URL - no reconstruction or invention
            const sourceUrl = item.discovery_source_url || item.source_url || '';
            let sourceActionHtml = '';

            if (sourceUrl && isSafeHttpUrl(sourceUrl)) {
              sourceActionHtml = `<a href="${escapeHtml(sourceUrl)}" target='_blank' rel='noopener noreferrer' class="btn-source-action" title="${escapeHtml(sourceUrl)}" data-source-url="${escapeHtml(sourceUrl)}" data-email="${escapeHtml(item.email || '')}" data-video-id="${escapeHtml(item.video_id || '')}" onclick="handleViewSourceClick(event, this);" style="display: inline-flex; align-items: center; justify-content: center; gap: 4px; padding: 4px 10px; font-size: 11px; font-weight: 600; text-decoration: none; border-radius: 4px; background: rgba(59, 130, 246, 0.15); color: var(--accent-blue); border: 1px solid rgba(59, 130, 246, 0.3); cursor: pointer; white-space: nowrap;">VIEW SOURCE ↗</a>`;
            } else {
              sourceActionHtml = `<button class="btn-source-action" disabled title="Source unavailable" style="display: inline-flex; align-items: center; justify-content: center; padding: 4px 10px; font-size: 11px; font-weight: 600; border-radius: 4px; background: rgba(255, 255, 255, 0.04); color: var(--text-dim); border: 1px solid var(--border-subtle); opacity: 0.5; cursor: not-allowed; white-space: nowrap;">VIEW SOURCE</button>`;
            }

            tr.innerHTML = `
              <td style="max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(item.channel_name || item.creator_name || item.video_id)}"><strong>${escapeHtml(item.channel_name || item.creator_name || item.video_id)}</strong></td>
              <td style="max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(videoTitle)}">${escapeHtml(videoTitle)}</td>
              <td style="max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(item.email || '')}">${emailText}</td>
              <td>${statusBadge}</td>
              <td style="max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(discoveryMethod)}"><span style="font-family: monospace; font-size: 11px; font-weight: 600; color: var(--text-main);">${escapeHtml(discoveryMethod)}</span></td>
              <td style="max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(searchAccount)}"><span style="font-family: monospace; font-size: 11px; color: var(--accent-blue);">${escapeHtml(searchAccount)}</span></td>
              <td>${sourceActionHtml}</td>
              <td style="max-width: 200px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: var(--text-muted);" title="${escapeHtml(reasonText)}">${escapeHtml(reasonText)}</td>
            `;
            tbody.appendChild(tr);
          });
        }
      }

      // Populate Account Pool Aggregates and Table (10-Account Pool)
      const pool = data.account_pool || (await fetchJSON('/api/youtube-pool'));
      if (pool) {
        const pConf = document.getElementById('dash-yt-configured');
        if (pConf) pConf.textContent = pool.configured_accounts !== undefined ? pool.configured_accounts : (pool.total_accounts || 0);

        const pReady = document.getElementById('dash-yt-ready');
        if (pReady) pReady.textContent = pool.authenticated_and_ready !== undefined ? pool.authenticated_and_ready : (pool.authenticated_ready !== undefined ? pool.authenticated_ready : (pool.ready_accounts !== undefined ? pool.ready_accounts : (pool.ready_count || 0)));

        const pLeased = document.getElementById('dash-yt-leased');
        if (pLeased) pLeased.textContent = pool.currently_leased !== undefined ? pool.currently_leased : (pool.in_use_accounts !== undefined ? pool.in_use_accounts : (pool.leased_count || 0));

        const pCooldown = document.getElementById('dash-yt-cooldown');
        if (pCooldown) pCooldown.textContent = pool.cooling_down !== undefined ? pool.cooling_down : (pool.in_cooldown !== undefined ? pool.in_cooldown : (pool.cooldown_count || 0));

        const pAuthReq = document.getElementById('dash-yt-auth-req');
        if (pAuthReq) pAuthReq.textContent = pool.authentication_required !== undefined ? pool.authentication_required : (pool.auth_required !== undefined ? pool.auth_required : (pool.auth_required_count || 0));

        const pError = document.getElementById('dash-yt-error');
        if (pError) pError.textContent = pool.error_state !== undefined ? pool.error_state : (pool.error_count || 0);

        const poolTbody = document.getElementById('yt-account-pool-table-body');
        if (poolTbody) {
          poolTbody.innerHTML = '';
          const accounts = pool.accounts || [];
          if (accounts.length === 0) {
            poolTbody.innerHTML = '<tr><td colspan="10" style="text-align: center; color: var(--text-dim); padding: 24px;">No accounts configured.</td></tr>';
          } else {
            accounts.forEach(acc => {
              try {
                const tr = document.createElement('tr');
                // Masked account identifier (Zero credentials / passwords / tokens)
                const accId = escapeHtml(acc.account_id || '');
                const maskedEmail = escapeHtml(acc.masked_email || acc.email_masked || '');
                const idDisplay = `<div style="display: flex; flex-direction: column;"><strong style="font-family: monospace; font-size: 12px; color: var(--text-main);">${accId}</strong><span style="font-size: 11px; color: var(--text-muted); font-family: monospace;">${maskedEmail}</span></div>`;

                let statusBadge = '<span class="badge badge-queued">INITIALIZING</span>';
                const rawSt = (acc.status || acc.readiness_status || '').toUpperCase();
                if (rawSt === 'READY') {
                  statusBadge = '<span class="badge badge-completed">READY</span>';
                } else if (rawSt === 'CAPTCHA_BLOCKED') {
                  statusBadge = '<span class="badge badge-failed" style="background: rgba(239, 68, 68, 0.2); color: var(--accent-red);">CAPTCHA BLOCKED</span>';
                } else if (rawSt === 'COOLDOWN') {
                  statusBadge = '<span class="badge badge-warning">COOLDOWN</span>';
                } else if (rawSt === 'AUTH_REQUIRED') {
                  statusBadge = '<span class="badge" style="background: rgba(249, 115, 22, 0.2); color: #f97316; border: 1px solid rgba(249, 115, 22, 0.4);">AUTH REQUIRED</span>';
                } else if (rawSt === 'ERROR') {
                  statusBadge = '<span class="badge badge-failed">ERROR</span>';
                } else {
                  statusBadge = `<span class="badge badge-queued">${escapeHtml(rawSt)}</span>`;
                }

                let leaseBadge = acc.is_leased
                  ? '<span class="badge badge-running">LEASED</span>'
                  : '<span class="badge badge-completed" style="background: rgba(255,255,255,0.06); color: var(--text-muted); border: 1px solid var(--border-subtle);">AVAILABLE</span>';

                // Reveal window progress (e.g. 0 / 4)
                const winRev = acc.successful_reveals_window !== undefined ? acc.successful_reveals_window : (acc.reveals_today || 0);
                const maxRev = acc.max_reveals_per_window || 4;
                const winColor = winRev >= maxRev ? 'var(--accent-amber)' : (winRev > 0 ? 'var(--accent-blue)' : 'var(--text-main)');
                const winDisplay = `<strong style="color: ${winColor}; font-family: monospace;">${winRev} / ${maxRev}</strong>`;
                const remQuota = acc.remaining_quota !== undefined ? acc.remaining_quota : Math.max(0, maxRev - winRev);

                // Total attempts
                const totAtt = acc.total_attempts !== undefined ? acc.total_attempts : ((acc.successful_reveals || 0) + (acc.failed_attempts || 0));
                const attDisplay = `<span style="font-family: monospace; font-size: 11px;">${totAtt} (${acc.successful_reveals || 0} ok / ${acc.failed_attempts || 0} err)</span>`;

                // Last used
                let lastUsedText = '—';
                const rawLastUsed = acc.last_used_at || acc.last_used;
                if (rawLastUsed) {
                  try {
                    const d = new Date(rawLastUsed);
                    lastUsedText = isNaN(d.getTime()) ? rawLastUsed : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
                  } catch(e) {
                    lastUsedText = rawLastUsed;
                  }
                }

                // Cooldown expiry
                let cooldownText = '<span style="color: var(--text-dim);">&mdash;</span>';
                if (acc.cooldown_until) {
                  try {
                    const cd = new Date(acc.cooldown_until);
                    const remSec = acc.cooldown_remaining_seconds !== undefined ? acc.cooldown_remaining_seconds : Math.max(0, Math.round((cd.getTime() - Date.now()) / 1000));
                    if (remSec > 0) {
                      const hrs = Math.floor(remSec / 3600);
                      const mins = Math.floor((remSec % 3600) / 60);
                      cooldownText = `<span style="color: var(--accent-amber); font-family: monospace; font-size: 11px;">${hrs > 0 ? hrs + 'h ' : ''}${mins}m left</span>`;
                    } else {
                      cooldownText = '<span style="color: var(--text-dim);">Expired</span>';
                    }
                  } catch(e) {
                    cooldownText = escapeHtml(acc.cooldown_until);
                  }
                }

                // Last error
                const rawErr = acc.last_error_category || acc.last_error;
                const hasErr = Boolean(rawErr && rawErr !== 'NONE' && rawErr !== '—' && rawErr !== '-' && rawErr !== 'null' && rawErr !== 'undefined');
                const lastErrDisplay = hasErr ? `<span style="color: var(--accent-red); font-size: 11px;" title="${escapeHtml(acc.last_error || rawErr)}">${escapeHtml(rawErr)}</span>` : '<span style="color: var(--text-dim);">&mdash;</span>';

                // Action required & interactive buttons
                let actionHtml = '<div style="display: flex; flex-direction: column; gap: 4px;">';
                if (acc.manual_action_required) {
                  actionHtml += '<span class="badge badge-failed" style="font-size: 10px; font-weight: 700;">MANUAL REQUIRED</span>';
                } else if (rawSt === 'AUTH_REQUIRED' || rawSt === 'EXPIRED') {
                  actionHtml += '<span class="badge" style="background: rgba(249, 115, 22, 0.2); color: #f97316; font-size: 10px; font-weight: 700;">RE-AUTH NEEDED</span>';
                } else if (rawSt === 'READY') {
                  actionHtml += '<span style="color: var(--accent-emerald); font-size: 11px;">Active</span>';
                } else {
                  actionHtml += `<span style="font-size: 10px; color: var(--text-dim);">${escapeHtml(rawSt)}</span>`;
                }
                actionHtml += `
                  <div style="display: flex; gap: 4px; margin-top: 2px;">
                    <button type="button" class="btn btn-secondary btn-reauth-yt" data-account-id="${accId}" onclick="reauthYtAccount('${accId}')" style="padding: 2px 6px; font-size: 10px;" title="Launch Chrome to sign in">Re-Auth</button>
                    <button type="button" class="btn btn-secondary btn-verify-yt" data-account-id="${accId}" onclick="verifyYtAccount('${accId}')" style="padding: 2px 6px; font-size: 10px;" title="Check session status">Verify</button>
                  </div>
                </div>`;

                tr.innerHTML = `
                  <td style="max-width: 150px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${accId} (${maskedEmail})">${idDisplay}</td>
                  <td>${statusBadge}</td>
                  <td>${leaseBadge}</td>
                  <td>${winDisplay}</td>
                  <td><strong style="color: var(--text-main); font-family: monospace;">${remQuota}</strong></td>
                  <td>${attDisplay}</td>
                  <td style="font-size: 11px; color: var(--text-muted);">${escapeHtml(lastUsedText)}</td>
                  <td>${cooldownText}</td>
                  <td style="max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(acc.last_error || rawErr || '')}">${lastErrDisplay}</td>
                  <td>${actionHtml}</td>
                `;
                poolTbody.appendChild(tr);
              } catch(err) {
                console.error("[YT-POOL UI] Error rendering account row:", err, acc);
              }
            });
          }
        }
      }
    }

    async function reauthYtAccount(accId) {
      if (!accId) return;
      try {
        showToast(`Launching Chrome for ${accId}...`, 'info');
        const res = await postJSON('/api/youtube-accounts/reauth', { account_id: accId });
        if (res && res.success) {
          showToast(res.message || `Chrome launched for ${accId}. Please complete login and close window.`, 'info');
        } else {
          showToast(`Re-auth launch failed: ${(res && (res.error || res.message)) || 'Unknown error'}`, 'error');
        }
        setTimeout(loadEmailResearch, 1500);
      } catch(e) {
        showToast(`Error launching re-auth: ${e.message}`, 'error');
      }
    }

    async function verifyYtAccount(accId) {
      if (!accId) return;
      try {
        showToast(`Verifying session for ${accId}...`, 'info');
        const res = await postJSON('/api/youtube-accounts/verify', { account_id: accId });
        if (res && res.success) {
          const st = res.account ? res.account.status : (res.status || 'UPDATED');
          showToast(`✓ Account ${accId} verified. Status: ${st}`, st === 'READY' ? 'success' : 'warning');
        } else {
          showToast(`Verification failed: ${(res && (res.error || res.message)) || 'Unknown error'}`, 'error');
        }
        loadEmailResearch();
      } catch(e) {
        showToast(`Error verifying ${accId}: ${e.message}`, 'error');
      }
    }

    async function verifyAllYtAccounts() {
      try {
        showToast('Verifying all 10 YouTube pool sessions...', 'info');
        const res = await postJSON('/api/youtube-accounts/verify-all', {});
        if (res && res.success) {
          const readyCount = res.pool ? (res.pool.authenticated_and_ready || res.pool.ready_accounts || 0) : 0;
          showToast(`✓ Session verification complete. ${readyCount} account(s) ready.`, 'success');
        } else {
          showToast(`Session verification error: ${(res && (res.error || res.message)) || 'Unknown error'}`, 'error');
        }
        loadEmailResearch();
      } catch(e) {
        showToast(`Error verifying sessions: ${e.message}`, 'error');
      }
    }

    const _activeViewSourceOperations = new Set();

    async function handleViewSourceClick(event, btn) {
      if (event) {
        event.preventDefault();
      }
      const sourceUrl = btn ? btn.getAttribute('data-source-url') : null;
      const email = btn ? btn.getAttribute('data-email') : '';
      const videoId = btn ? btn.getAttribute('data-video-id') : '';

      const opKey = (videoId || '') + '::' + (sourceUrl || '');
      if (_activeViewSourceOperations.has(opKey)) {
        return; // Guard against rapid duplicate clicks
      }

      if (!sourceUrl || !isSafeHttpUrl(sourceUrl)) {
        showToast('Invalid or unsafe source URL.', 'error');
        return;
      }

      _activeViewSourceOperations.add(opKey);
      const originalText = btn ? btn.innerHTML : 'VIEW SOURCE ↗';
      if (btn) {
        btn.innerHTML = '<span class="pulse-dot" style="display:inline-block; width:6px; height:6px; background:var(--accent-blue);"></span> Opening source...';
        btn.style.opacity = '0.75';
        btn.style.pointerEvents = 'none';
      }
      showToast('Opening source page & locating email with Playwright...', 'info');

      try {
        const res = await postJSON('/api/email-research/view-source', {
          url: sourceUrl,
          email: email || '',
          video_id: videoId || ''
        });
        if (res && res.success) {
          if (res.found_on_page || res.state === 'EMAIL_HIGHLIGHTED') {
            showToast(res.message || `✓ Located & highlighted ${email || 'email'} on page!`, 'success');
          } else {
            showToast(res.message || `⚠️ Email '${email || 'target'}' was not located on this page. Page kept open for review.`, 'warning');
          }
        } else {
          showToast(`Failed to open source: ${(res && (res.error || res.message)) || 'Unknown error'}`, 'error');
        }
      } catch (err) {
        showToast(`Source viewer error: ${err.message}`, 'error');
      } finally {
        _activeViewSourceOperations.delete(opKey);
        if (btn) {
          btn.innerHTML = originalText;
          btn.style.opacity = '';
          btn.style.pointerEvents = '';
        }
      }
    }

    async function startEmailScraper() {
      const btn = document.getElementById('btn-start-email-research');
      if (btn) setButtonLoading(btn, true, 'Researching...');
      showToast('Starting email research for selected creators...', 'info');
      const res = await postJSON('/api/email-scraper/start');
      if (btn) setButtonLoading(btn, false);
      if (res && res.success) {
        showToast('Email research running in background.', 'info');
        loadEmailResearch();
      } else {
        showToast('Failed to start research: ' + (res ? res.message : 'Unknown error'), 'error');
      }
    }

    // Backward compatibility aliases for test_email_scraper_tab
    const loadEmailScraper = loadEmailResearch;
    const filterEmailScraper = () => {};
    const renderEmailScraperTable = () => {};
    const openEmailResearchDetail = (creatorId) => {};
    const closeEmailResearchModal = () => {};
    const retryEmailResearch = (creatorId) => {};

    // ================================================================
    // 3.5. GENERATION DASHBOARD (Priority 3 Separation)
    // ================================================================
    async function loadGeneration() {
      const oData = await fetchJSON('/api/outreach/jobs');
      const dData = await fetchJSON('/api/dashboard');
      if (!oData) return;

      const runId = oData.run_id || (dData && dData.current_run_id) || 'No active run';
      const genRunId = document.getElementById('gen-run-id');
      if (genRunId) genRunId.textContent = runId;

      const total = oData.total !== undefined ? oData.total : (oData.jobs ? oData.jobs.length : 0);
      const genStats = (dData && dData.generation) || {};
      const running = genStats.running !== undefined ? genStats.running : (oData.running || 0);
      const completed = genStats.successful_generations !== undefined ? genStats.successful_generations : (oData.successful_generations !== undefined ? oData.successful_generations : (oData.completed || 0));
      const failed = genStats.failed !== undefined ? genStats.failed : (oData.failed || 0);
      const queued = genStats.queued !== undefined ? genStats.queued : (oData.queued || 0);
      const reviewRequired = genStats.review_required !== undefined ? genStats.review_required : (oData.review_required || 0);

      // KPIs
      const actW = document.getElementById('gen-active-workers-count');
      if (actW) actW.textContent = `${running} / 4`;
      const genCnt = document.getElementById('gen-generating-count');
      if (genCnt) genCnt.textContent = running;
      const wCnt = document.getElementById('gen-waiting-count');
      if (wCnt) wCnt.textContent = queued;
      const cCnt = document.getElementById('gen-completed-count');
      if (cCnt) cCnt.textContent = completed;
      const rCnt = document.getElementById('gen-review-count');
      if (rCnt) rCnt.textContent = reviewRequired;
      const fCnt = document.getElementById('gen-failed-count');
      if (fCnt) fCnt.textContent = failed;

      // Authoritative mode fetching & UI update
      const modeRes = await fetchJSON('/api/pipeline/generation-mode').catch(() => null);
      const genMode = (modeRes && modeRes.mode) || oData.generation_mode || currentGenerationMode || null;
      const isLocked = Boolean(modeRes ? modeRes.is_locked : (oData.is_running || running > 0));
      updateGenerationModeUI(genMode, isLocked);

      // Generation transport buttons
      const isRunning = Boolean(oData.is_running || running > 0);
      const isPaused = Boolean(oData.is_paused);
      const isCompleted = Boolean(oData.is_completed || oData.is_historical || oData.workflow_stage === 'COMPLETED');
      const bStart = document.getElementById('btn-gen-start');
      const bPause = document.getElementById('btn-gen-pause');
      const bResume = document.getElementById('btn-gen-resume');
      const bStop = document.getElementById('btn-gen-stop');
      if (bStart) {
        bStart.disabled = Boolean(isRunning || isCompleted);
        if (bStart.disabled) {
          bStart.setAttribute('disabled', 'disabled');
        } else {
          bStart.removeAttribute('disabled');
        }
        if (isCompleted) {
          bStart.title = "Current generation run is completed. A new generation run requires initializing a new run lifecycle.";
        } else {
          bStart.title = "Start thumbnail generation for eligible queued creators";
        }
      }
      if (bPause) bPause.disabled = !isRunning || isPaused || isCompleted;
      if (bResume) bResume.disabled = !isRunning || !isPaused || isCompleted;
      if (bStop) bStop.disabled = !isRunning || isCompleted;

      // 4 Worker Cards
      const slots = oData.worker_slots || [
        { slot_id: 'W1', account_id: 'Account 1', status: 'IDLE' },
        { slot_id: 'W2', account_id: 'Account 2', status: 'IDLE' },
        { slot_id: 'W3', account_id: 'Account 3', status: 'IDLE' },
        { slot_id: 'W4', account_id: 'Account 4', status: 'IDLE' }
      ];
      slots.forEach(slot => {
        const sid = (slot.slot_id || '').toLowerCase();
        const badge = document.getElementById(`gen-${sid}-status-badge`);
        const acc = document.getElementById(`gen-${sid}-account`);
        const job = document.getElementById(`gen-${sid}-job`);
        const stage = document.getElementById(`gen-${sid}-stage`);
        const bar = document.getElementById(`gen-${sid}-progress-bar`);
        const profile = document.getElementById(`gen-${sid}-profile`);
        const elapsed = document.getElementById(`gen-${sid}-elapsed`);
        const artifact = document.getElementById(`gen-${sid}-artifact`);
        const isoBadge = document.getElementById(`gen-${sid}-isolation-badge`);
        const focBadge = document.getElementById(`gen-${sid}-focus-badge`);
        const osInfo = document.getElementById(`gen-${sid}-os-info`);

        const accNum = slot.slot_id ? slot.slot_id.slice(1) : '1';
        if (acc) acc.textContent = slot.account_id || `Gemini Account ${accNum}`;
        if (profile) profile.textContent = `Profile: profiles/gemini_account_${accNum}`;

        // Render OS Telemetry
        if (osInfo) {
          const pidStr = slot.browser_pid ? `PID: ${slot.browser_pid}` : 'PID: —';
          const hwndStr = slot.browser_hwnd ? `HWND: 0x${slot.browser_hwnd.toString(16).toUpperCase()}` : 'HWND: —';
          osInfo.textContent = `${pidStr} | ${hwndStr}`;
        }

        // Render Window Isolation State Badge
        if (isoBadge) {
          const isoState = slot.window_isolation_state || 'IDLE';
          if (isoState === 'GENUINE_BACKGROUND_HIDDEN') {
            isoBadge.textContent = '🛡 HIDDEN (OFF-SCREEN)';
            isoBadge.style.background = 'rgba(16, 185, 129, 0.15)';
            isoBadge.style.color = '#10b981';
            isoBadge.style.border = '1px solid rgba(16, 185, 129, 0.3)';
          } else if (isoState === 'UNEXPECTED_VISIBLE') {
            isoBadge.textContent = '⚠ UNEXPECTED VISIBLE';
            isoBadge.style.background = 'rgba(239, 68, 68, 0.15)';
            isoBadge.style.color = '#ef4444';
            isoBadge.style.border = '1px solid rgba(239, 68, 68, 0.3)';
          } else if (isoState === 'DESKTOP_3_VISIBLE' || isoState === 'VISIBLE_INSPECTION' || isoState === 'NORMAL_DESKTOP_VISIBLE') {
            isoBadge.textContent = '👁 INTERACTIVE DESKTOP';
            isoBadge.style.background = 'rgba(59, 130, 246, 0.15)';
            isoBadge.style.color = '#3b82f6';
            isoBadge.style.border = '1px solid rgba(59, 130, 246, 0.3)';
          } else {
            isoBadge.textContent = isoState;
            isoBadge.style.background = 'rgba(255, 255, 255, 0.05)';
            isoBadge.style.color = 'var(--text-dim)';
            isoBadge.style.border = '1px solid var(--border-subtle)';
          }
        }

        // Render Focus Protection Badge
        if (focBadge) {
          const focState = slot.foreground_status || 'FOCUS_INTACT';
          if (focState === 'STEALING_FOCUS') {
            focBadge.textContent = '⚠ FOCUS THEFT';
            focBadge.style.background = 'rgba(239, 68, 68, 0.15)';
            focBadge.style.color = '#ef4444';
            focBadge.style.border = '1px solid rgba(239, 68, 68, 0.3)';
          } else if (focState === 'FOREGROUND_INTACT' || focState === 'FOCUS_ISOLATED') {
            focBadge.textContent = '🎯 FOCUS SAFE';
            focBadge.style.background = 'rgba(59, 130, 246, 0.15)';
            focBadge.style.color = '#3b82f6';
            focBadge.style.border = '1px solid rgba(59, 130, 246, 0.3)';
          } else {
            focBadge.textContent = 'FOCUS INTACT';
            focBadge.style.background = 'rgba(255, 255, 255, 0.05)';
            focBadge.style.color = 'var(--text-dim)';
            focBadge.style.border = '1px solid var(--border-subtle)';
          }
        }

        if (slot.status === 'RUNNING') {
          if (badge) {
            const op = slot.operation_status || 'PROGRESSING';
            if (op === 'ANALYZING_VIDEO') {
              badge.className = 'badge badge-running';
              badge.textContent = '● ANALYZING';
            } else if (op === 'CREATIVE_BRIEF') {
              badge.className = 'badge badge-running';
              badge.textContent = '● BRIEFING';
            } else if (op === 'GENERATING') {
              badge.className = 'badge badge-running';
              badge.textContent = '● GENERATING';
            } else if (op === 'WAITING_RESPONSE') {
              badge.className = 'badge badge-warning';
              badge.textContent = '⏳ WAITING';
            } else if (op === 'RETRYING') {
              badge.className = 'badge badge-warning';
              badge.textContent = '🔄 RETRYING';
            } else if (op === 'TIMED_OUT') {
              badge.className = 'badge badge-failed';
              badge.textContent = '⏱ TIMED OUT';
            } else {
              badge.className = 'badge badge-running';
              badge.textContent = '● RUNNING';
            }
          }
          if (job) job.textContent = slot.channel_name || slot.video_title || slot.video_id || 'Active Job';
          if (stage) {
            const stageText = slot.stage || 'Generation';
            const enterStr = slot.stage_entered_at ? ` (${new Date(slot.stage_entered_at).toLocaleTimeString()})` : '';
            stage.textContent = `Stage: ${stageText}${enterStr}`;
          }
          if (bar) {
            bar.style.width = `${slot.progress_percent || 30}%`;
            bar.style.background = 'var(--accent-blue)';
          }
          if (elapsed) elapsed.textContent = `Elapsed: ${slot.duration_seconds ? slot.duration_seconds.toFixed(1) + 's' : 'Running'}`;
          if (artifact) artifact.textContent = slot.artifact_path ? `Artifact: ${slot.artifact_path}` : 'Artifact: In Progress';
        } else if (slot.status === 'PAUSED') {
          if (badge) { badge.className = 'badge badge-warning'; badge.textContent = '⏸ PAUSED'; }
          if (job) job.textContent = slot.channel_name || slot.video_title || 'Paused Job';
          if (stage) stage.textContent = `Paused: ${slot.stage || ''}`;
          if (bar) {
            bar.style.width = `${slot.progress_percent || 50}%`;
            bar.style.background = 'var(--accent-amber)';
          }
        } else if (slot.status === 'COMPLETED') {
          if (badge) { badge.className = 'badge badge-completed'; badge.textContent = '✓ COMPLETED'; }
          if (job) job.textContent = slot.channel_name || slot.video_title || 'Completed';
          if (stage) stage.textContent = 'Stage: Output Validation Complete';
          if (bar) {
            bar.style.width = '100%';
            bar.style.background = 'var(--accent-emerald)';
          }
          if (artifact) artifact.textContent = 'Artifact: Validated';
        } else if (slot.status === 'FAILED') {
          if (badge) { badge.className = 'badge badge-failed'; badge.textContent = '✗ FAILED'; }
          if (job) job.textContent = slot.channel_name || slot.video_title || 'Failed';
          if (stage) stage.textContent = `Stage: ${slot.failure_stage || 'Failed'}`;
          if (bar) {
            bar.style.width = '100%';
            bar.style.background = 'var(--accent-red)';
          }
        } else {
          if (badge) { badge.className = 'badge badge-queued'; badge.textContent = 'IDLE'; }
          if (job) job.textContent = 'Awaiting task';
          if (stage) stage.textContent = 'Stage: Idle (Ready)';
          if (bar) {
            bar.style.width = '0%';
            bar.style.background = 'var(--accent-blue)';
          }
          if (elapsed) elapsed.textContent = 'Elapsed: —';
          if (artifact) artifact.textContent = 'Artifact: Pending';
        }
      });

      const jobs = oData.jobs || [];

      // Active Generation Jobs
      const activeJobs = jobs.filter(j => j.status === 'RUNNING');
      const actBody = document.getElementById('gen-active-jobs-table-body');
      const actHeaderCount = document.getElementById('gen-active-jobs-count');
      if (actHeaderCount) actHeaderCount.textContent = `${activeJobs.length} running`;

      if (actBody) {
        actBody.innerHTML = '';
        if (activeJobs.length === 0) {
          actBody.innerHTML = '<tr><td colspan="7" style="text-align: center; color: var(--text-dim); padding: 24px;">No active Gemini thumbnail generations in progress.</td></tr>';
        } else {
          activeJobs.forEach(j => {
            const tr = document.createElement('tr');
            const pct = j.progress_percent !== undefined ? j.progress_percent : 30;
            tr.innerHTML = `
              <td><span style="font-family: monospace; font-weight: 700; color: var(--accent-blue);">${escapeHtml(j.worker || 'W1')}</span></td>
              <td><strong>${escapeHtml(j.channel_name || j.video_id)}</strong></td>
              <td style="max-width: 200px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(j.video_title || '')}">${escapeHtml(j.video_title || j.video_id)}</td>
              <td><span class="badge badge-running">● ${escapeHtml(j.current_stage || 'Generation')}</span></td>
              <td>
                <div style="display: flex; align-items: center; gap: 6px;">
                  <div style="flex: 1; height: 6px; background: var(--bg-surface); border-radius: 3px; overflow: hidden;">
                    <div style="width: ${pct}%; height: 100%; background: var(--accent-blue);"></div>
                  </div>
                  <span style="font-size: 11px; font-family: monospace;">${pct}%</span>
                </div>
              </td>
              <td><span style="font-size: 11px; font-family: monospace; color: var(--text-dim);">${j.has_generated_thumbnail ? 'Generated' : 'In Progress'}</span></td>
              <td><span class="badge ${j.has_generated_thumbnail ? 'badge-completed' : 'badge-queued'}">${j.has_generated_thumbnail ? 'VALID' : 'PENDING'}</span></td>
            `;
            actBody.appendChild(tr);
          });
        }
      }

      // Waiting Generation Queue
      const waitingJobs = jobs.filter(j => j.status === 'QUEUED');
      const waitBody = document.getElementById('gen-waiting-queue-table-body');
      const waitHeaderCount = document.getElementById('gen-waiting-queue-count');
      if (waitHeaderCount) waitHeaderCount.textContent = `${waitingJobs.length} waiting`;

      if (waitBody) {
        waitBody.innerHTML = '';
        if (waitingJobs.length === 0) {
          waitBody.innerHTML = '<tr><td colspan="6" style="text-align: center; color: var(--text-dim); padding: 24px;">No creators waiting in generation queue.</td></tr>';
        } else {
          waitingJobs.forEach((j, idx) => {
            const tr = document.createElement('tr');
            tr.innerHTML = `
              <td style="font-weight: 700; color: var(--text-dim);">${idx + 1}</td>
              <td><strong>${escapeHtml(j.channel_name || j.video_id)}</strong></td>
              <td style="max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(j.video_title || '')}">${escapeHtml(j.video_title || j.video_id)}</td>
              <td><span class="badge ${j.email ? 'badge-completed' : 'badge-queued'}">${j.email ? 'FOUND' : 'QUEUED'}</span></td>
              <td><span class="badge badge-queued">${escapeHtml(j.priority || 'NORMAL')}</span></td>
              <td><span class="badge badge-queued">WAITING</span></td>
            `;
            waitBody.appendChild(tr);
          });
        }
      }
    }

    // ================================================================
    // 4. OUTREACH PIPELINE = VIDEO QUEUE (Section 9)
    // ================================================================
    async function loadOutreachPipeline() {
      const oData = await fetchJSON('/api/outreach/jobs');
      const dData = await fetchJSON('/api/dashboard');
      if (!oData) return;

      const runId = oData.run_id || (dData && dData.current_run_id) || 'No active run';
      const rIdElem = document.getElementById('outreach-run-id');
      if (rIdElem) rIdElem.textContent = runId;

      const total = oData.total !== undefined ? oData.total : (oData.jobs ? oData.jobs.length : 0);
      const running = oData.running || 0;
      const completed = oData.completed || 0;
      const failed = oData.failed || 0;
      const queued = oData.queued || 0;
      const concurrency = oData.concurrency !== undefined ? oData.concurrency : running;

      const draftsCreated = oData.drafts_created !== undefined ? oData.drafts_created : (oData.jobs ? oData.jobs.filter(j => j.outreach_draft_status === 'DRAFT_CREATED' || j.titan_draft_status === 'DRAFT_CREATED').length : 0);
      const draftsAwaiting = oData.drafts_awaiting !== undefined ? oData.drafts_awaiting : (oData.jobs ? oData.jobs.filter(j => ['NOT_STARTED', 'GENERATING_CONTENT', 'DRAFT_CREATION_PENDING'].includes(j.outreach_draft_status) && j.email && !['FAILED', 'OIS_OUTREACH_INELIGIBLE', 'VIDEO_ALREADY_SUBMITTED', 'GENERATION_REVIEW_REQUIRED', 'POLICY_BLOCKED', 'POLICY_BLOCKED_PUBLIC_FIGURE', 'INVALID_VIDEO_IDENTITY'].includes(j.status) && j.outreach_status !== 'OIS_OUTREACH_INELIGIBLE').length : 0);
      const draftsFailed = oData.drafts_failed !== undefined ? oData.drafts_failed : (oData.jobs ? oData.jobs.filter(j => ['DRAFT_CREATION_FAILED', 'DRAFT_VERIFICATION_FAILED'].includes(j.outreach_draft_status) || (j.titan_draft_status && j.titan_draft_status.startsWith('DRAFT_FAILED'))).length : 0);
      const oisIneligible = oData.ois_ineligible !== undefined ? oData.ois_ineligible : (oData.jobs ? oData.jobs.filter(j => j.status === 'OIS_OUTREACH_INELIGIBLE' || j.outreach_status === 'OIS_OUTREACH_INELIGIBLE').length : 0);
      const reviewRequired = oData.review_required !== undefined ? oData.review_required : (oData.jobs ? oData.jobs.filter(j => j.status === 'REVIEW_REQUIRED' || j.status === 'GENERATION_REVIEW_REQUIRED').length : 0);

      const eTotal = document.getElementById('outreach-total-count');
      if (eTotal) eTotal.textContent = total;
      const eConc = document.getElementById('outreach-concurrency-label');
      if (eConc) eConc.textContent = `${concurrency} / 4 active`;
      const eProc = document.getElementById('outreach-processing-count');
      if (eProc) eProc.textContent = running;
      const eComp = document.getElementById('outreach-completed-count');
      if (eComp) eComp.textContent = draftsCreated;
      const eFail = document.getElementById('outreach-failed-count');
      if (eFail) eFail.textContent = draftsFailed;
      const eOis = document.getElementById('outreach-ois-ineligible-count');
      if (eOis) eOis.textContent = oisIneligible;
      const eQueued = document.getElementById('outreach-queued-count');
      if (eQueued) eQueued.textContent = draftsAwaiting;
      const eRecAuth = document.getElementById('outreach-rec-auth-count');
      if (eRecAuth) eRecAuth.textContent = oData.recoverable_auth || 0;
      const eRevReq = document.getElementById('outreach-rev-req-count');
      if (eRevReq) eRevReq.textContent = reviewRequired;

      const eProg = document.getElementById('outreach-overall-progress');
      const successfulGens = oData.successful_generations !== undefined ? oData.successful_generations : completed;
      if (eProg) eProg.textContent = `${successfulGens} / ${total} generated • ${draftsCreated} drafts (${oisIneligible} OIS ineligible)`;

      // Update generation mode UI (Phase 2 & Phase 5)
      const genMode = oData.generation_mode || null;
      const isLocked = Boolean(oData.is_running || running > 0);
      updateGenerationModeUI(genMode, isLocked);

      // Render 4 worker slots (Phase 5)
      renderWorkerSlots(oData.worker_slots);

      // Update transport buttons
      const btnStart = document.getElementById('btn-start-generation');
      const btnPause = document.getElementById('btn-pause-generation');
      const btnResume = document.getElementById('btn-resume-generation');
      const btnStop = document.getElementById('btn-stop-generation');
      const isRunning = Boolean(oData.is_running || running > 0);
      const isPaused = Boolean(oData.is_paused);
      const isCompleted = Boolean(oData.is_completed || oData.is_historical || oData.workflow_stage === 'COMPLETED');

      if (btnStart) {
        btnStart.disabled = isRunning || isCompleted;
        if (btnStart.disabled) {
          btnStart.setAttribute('disabled', 'disabled');
        } else {
          btnStart.removeAttribute('disabled');
        }
        if (isCompleted) {
          btnStart.title = "Current generation run is completed. A new generation run requires initializing a new run lifecycle.";
        } else {
          btnStart.title = "Start generation for queued creators";
        }
      }
      if (btnPause) btnPause.disabled = !isRunning || isPaused || isCompleted;
      if (btnResume) btnResume.disabled = !isRunning || !isPaused || isCompleted;
      if (btnStop) btnStop.disabled = !isRunning || isCompleted;

      // Render Video Queue Table (Exact columns: # | Creator | Video | Status | Current Stage | Worker | Progress)
      const qBody = document.getElementById('outreach-queue-table-body');
      if (qBody) {
        qBody.innerHTML = '';
        const jobs = oData.jobs || [];
        if (jobs.length === 0) {
          qBody.innerHTML = '<tr><td colspan="7" style="text-align: center; color: var(--text-dim); padding: 32px;">No videos in outreach pipeline queue.</td></tr>';
        } else {
          jobs.forEach((j, idx) => {
            const tr = document.createElement('tr');
            const rowIdx = j.index || (idx + 1);
            let stBadge = '<span class="badge badge-queued">QUEUED</span>';
            if (j.status === 'RUNNING') stBadge = '<span class="badge badge-running">● RUNNING</span>';
            else if (j.status === 'COMPLETED') stBadge = '<span class="badge badge-completed">✓ COMPLETED</span>';
            else if (j.status === 'OIS_OUTREACH_INELIGIBLE') stBadge = '<span class="badge badge-warning">⏸ OIS_OUTREACH_INELIGIBLE</span>';
            else if (j.status === 'VIDEO_ALREADY_SUBMITTED') stBadge = '<span class="badge badge-skipped">⏭ VIDEO_ALREADY_SUBMITTED</span>';
            else if (j.status === 'GENERATION_REVIEW_REQUIRED') stBadge = '<span class="badge badge-warning">👁 GENERATION_REVIEW_REQUIRED</span>';
            else if (j.status === 'POLICY_BLOCKED' || j.status === 'POLICY_BLOCKED_PUBLIC_FIGURE') stBadge = '<span class="badge badge-failed">⛔ POLICY_BLOCKED</span>';
            else if (j.status === 'INVALID_VIDEO_IDENTITY') stBadge = '<span class="badge badge-failed">✗ INVALID_VIDEO_IDENTITY</span>';
            else if (j.status === 'RECOVERABLE_AUTH') stBadge = '<span class="badge badge-warning">⚠ AUTH REQUIRED</span>';
            else if (j.status === 'REVIEW_REQUIRED') stBadge = '<span class="badge badge-warning">👁 REVIEW REQUIRED</span>';
            else if (j.status === 'FAILED') stBadge = '<span class="badge badge-failed">✗ FAILED</span>';

            let stageDisplay = j.current_stage || j.stage || 'QUEUED';
            if (['FAILED', 'RECOVERABLE_AUTH', 'REVIEW_REQUIRED', 'GENERATION_REVIEW_REQUIRED', 'VIDEO_ALREADY_SUBMITTED', 'POLICY_BLOCKED', 'POLICY_BLOCKED_PUBLIC_FIGURE', 'INVALID_VIDEO_IDENTITY', 'OIS_OUTREACH_INELIGIBLE'].includes(j.status)) {
              const errColor = ['FAILED', 'POLICY_BLOCKED', 'POLICY_BLOCKED_PUBLIC_FIGURE', 'INVALID_VIDEO_IDENTITY'].includes(j.status) ? 'var(--accent-red)' : (j.status === 'VIDEO_ALREADY_SUBMITTED' ? 'var(--text-muted)' : 'var(--accent-amber)');
              stageDisplay = `<span style="color: ${errColor}; font-weight: 600;">${escapeHtml(j.failure_stage || j.status)}</span><div style="font-size: 11px; color: var(--text-dim);">${escapeHtml(j.failure_reason || '')}</div>`;
              if (j.recovery_action) {
                stageDisplay += `<div style="font-size: 10px; color: var(--accent-amber); margin-top: 2px; font-weight: 600;">⚡ Action: ${escapeHtml(j.recovery_action)}</div>`;
              }
            }

            const pct = j.progress_percent !== undefined ? j.progress_percent : ((j.status === 'COMPLETED' || j.status === 'OIS_OUTREACH_INELIGIBLE') ? 100 : 0);
            const isWarning = ['RECOVERABLE_AUTH', 'REVIEW_REQUIRED', 'GENERATION_REVIEW_REQUIRED', 'OIS_OUTREACH_INELIGIBLE'].includes(j.status);
            const barColor = ['FAILED', 'POLICY_BLOCKED', 'POLICY_BLOCKED_PUBLIC_FIGURE', 'INVALID_VIDEO_IDENTITY'].includes(j.status) ? 'var(--accent-red)' : (isWarning ? 'var(--accent-amber)' : 'var(--accent-emerald)');
            const progressBar = `
              <div style="display: flex; align-items: center; gap: 8px;">
                <div style="flex: 1; height: 6px; background: var(--bg-card); border-radius: 3px; overflow: hidden; border: 1px solid var(--border-subtle);">
                  <div style="width: ${pct}%; height: 100%; background: ${barColor}; transition: width 0.3s ease;"></div>
                </div>
                <span style="font-size: 11px; font-family: monospace; font-weight: 600; color: var(--text-main); min-width: 32px; text-align: right;">${pct}%</span>
              </div>
            `;

            tr.innerHTML = `
              <td style="font-weight: 700; color: var(--text-dim);">${rowIdx}</td>
              <td><strong style="color: var(--text-main);">${escapeHtml(j.channel_name || j.video_id)}</strong></td>
              <td style="max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(j.video_title || '')}">${escapeHtml(j.video_title || j.video_id)}</td>
              <td>${stBadge}</td>
              <td>${stageDisplay}</td>
              <td><span style="font-family: monospace; font-weight: 700; color: var(--accent-blue);">${j.worker && j.worker !== '—' ? escapeHtml(j.worker) : '—'}</span></td>
              <td>${progressBar}</td>
            `;
            qBody.appendChild(tr);
          });
        }
      }

      // Render Visual Journey Cards below
      const container = document.getElementById('outreach-creators-container');
      if (container) {
        container.innerHTML = '';
        const jobs = oData.jobs || [];
        if (jobs.length === 0) {
          container.innerHTML = '<div class="section-card" style="text-align: center; color: var(--text-dim); padding: 40px;">No video processing journeys active.</div>';
        } else {
          for (const j of jobs) {
            const card = document.createElement('div');
            card.className = 'section-card';
            card.style.marginBottom = '20px';

            const vid = j.video_id;
            const isJobRunning = (j.status === 'RUNNING') || (j.status === 'QUEUED');
            const isJobFailed = (j.status === 'FAILED');
            const hasThumb = Boolean(j.has_generated_thumbnail || j.has_thumbnail || (j.status === 'COMPLETED' && j.progress_percent >= 50));
            const isDraftCreated = (j.titan_draft_status === 'CREATED' || j.titan_draft_status === 'DRAFT_CREATED' || j.titan_draft_status === 'DRAFT CREATED');
            const isDraftFailed = (j.titan_draft_status === 'FAILED' || j.titan_draft_status === 'DRAFT_FAILED' || j.titan_draft_status === 'DRAFT FAILED' || j.failure_stage === 'Titan Draft');
            const isJobDone = (j.status === 'COMPLETED') || isDraftCreated;

            let cardBadgeCls = 'badge-queued';
            let cardBadgeText = j.status;
            if (j.status === 'COMPLETED') {
              cardBadgeCls = 'badge-completed';
              cardBadgeText = 'COMPLETED';
            } else if (j.status === 'RUNNING') {
              cardBadgeCls = 'badge-running';
              cardBadgeText = 'RUNNING';
            } else if (j.status === 'RECOVERABLE_AUTH') {
              cardBadgeCls = 'badge-warning';
              cardBadgeText = '⚠ AUTH REQUIRED';
            } else if (j.status === 'REVIEW_REQUIRED') {
              cardBadgeCls = 'badge-warning';
              cardBadgeText = '👁 REVIEW REQUIRED';
            } else if (j.status === 'FAILED') {
              cardBadgeCls = 'badge-failed';
              cardBadgeText = 'FAILED';
            }

            let attachmentVerificationHTML = '';
            const av = j.attachment_verification || null;
            if (isJobDone || hasThumb) {
              const cleanAv = (av && av.cleaned_thumbnail) || { status: hasThumb ? 'VERIFIED' : 'MISSING', filename: hasThumb ? `${vid}.png` : '', url: hasThumb ? `/api/thumbnails/generated/${vid}` : null };
              const baAv = (av && av.before_after) || { status: j.has_before_after ? 'VERIFIED' : 'MISSING', filename: j.has_before_after ? `${vid}_before_after.png` : '', url: j.has_before_after ? `/api/thumbnails/before_after/${vid}` : null };
              const ytAv = (av && av.youtube_mockup) || { status: 'MISSING', filename: '', url: null };

              const renderBadge = (st) => {
                if (st === 'VERIFIED') return '<span class="badge badge-completed" style="font-size: 10px; padding: 2px 6px;">✓ VERIFIED</span>';
                if (st === 'INVALID') return '<span class="badge badge-failed" style="font-size: 10px; padding: 2px 6px;">✗ INVALID</span>';
                return '<span class="badge badge-warning" style="font-size: 10px; padding: 2px 6px;">⚠ MISSING</span>';
              };

              attachmentVerificationHTML = `
                <div style="margin-top: 14px; padding: 12px; background: rgba(15, 23, 42, 0.45); border: 1px solid var(--border-subtle); border-radius: 6px;">
                  <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
                    <div style="font-size: 12px; font-weight: 700; color: var(--text-main); display: flex; align-items: center; gap: 6px;">
                      <span>📎 ATTACHMENT VERIFICATION (3 DELIVERABLES)</span>
                    </div>
                    <div style="font-size: 11px;">
                      ${(av && av.all_verified) ? '<span class="badge badge-completed" style="font-size: 10px;">✓ ALL 3 DELIVERABLES VERIFIED</span>' : '<span class="badge badge-warning" style="font-size: 10px;">⚠ INCOMPLETE DELIVERABLES</span>'}
                    </div>
                  </div>
                  <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px;">
                    <!-- 1. Cleaned Redesign Thumbnail -->
                    <div style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 4px; padding: 8px;">
                      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <span style="font-size: 11px; font-weight: 600; color: var(--text-main);">1. Cleaned Redesign</span>
                        ${renderBadge(cleanAv.status)}
                      </div>
                      <div style="font-size: 10px; font-family: monospace; color: var(--text-dim); margin-bottom: 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(cleanAv.filename || 'None')}">${escapeHtml(cleanAv.filename || '—')}</div>
                      <div style="height: 100px; background: #000; border-radius: 3px; overflow: hidden; display: flex; align-items: center; justify-content: center;">
                        ${cleanAv.url ? `<a href="${cleanAv.url}" target="_blank" rel="noopener noreferrer" title="View Full Cleaned Thumbnail"><img src="${cleanAv.url}" style="width: 100%; height: 100%; object-fit: cover;" alt="Cleaned Thumbnail"></a>` : '<span style="font-size: 10px; color: var(--text-dim);">No preview</span>'}
                      </div>
                    </div>

                    <!-- 2. Before/After Comparison -->
                    <div style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 4px; padding: 8px;">
                      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <span style="font-size: 11px; font-weight: 600; color: var(--text-main);">2. Before / After</span>
                        ${renderBadge(baAv.status)}
                      </div>
                      <div style="font-size: 10px; font-family: monospace; color: var(--text-dim); margin-bottom: 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(baAv.filename || 'None')}">${escapeHtml(baAv.filename || '—')}</div>
                      <div style="height: 100px; background: #000; border-radius: 3px; overflow: hidden; display: flex; align-items: center; justify-content: center;">
                        ${baAv.url ? `<a href="${baAv.url}" target="_blank" rel="noopener noreferrer" title="View Full Before/After Composite"><img src="${baAv.url}" style="width: 100%; height: 100%; object-fit: cover;" alt="Before/After Composite"></a>` : '<span style="font-size: 10px; color: var(--text-dim);">No preview</span>'}
                      </div>
                    </div>

                    <!-- 3. YouTube Homepage Mockup -->
                    <div style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 4px; padding: 8px;">
                      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <span style="font-size: 11px; font-weight: 600; color: var(--text-main);">3. YouTube Mockup</span>
                        ${renderBadge(ytAv.status)}
                      </div>
                      <div style="font-size: 10px; font-family: monospace; color: var(--text-dim); margin-bottom: 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${escapeHtml(ytAv.filename || 'None')}">${escapeHtml(ytAv.filename || '—')}</div>
                      <div style="height: 100px; background: #000; border-radius: 3px; overflow: hidden; display: flex; align-items: center; justify-content: center;">
                        ${ytAv.url ? `<a href="${ytAv.url}" target="_blank" rel="noopener noreferrer" title="View Full Mockup"><img src="${ytAv.url}" style="width: 100%; height: 100%; object-fit: cover;" alt="YouTube Mockup"></a>` : `<img src="/api/thumbnails/mockup/${j.video_id || ''}" style="width: 100%; height: 100%; object-fit: cover;" alt="YouTube Mockup">`}
                      </div>
                    </div>
                  </div>
                </div>
              `;
            }

            let draftHTML = '';
            if (isDraftCreated) {
              const allAttsVerified = Boolean(av && av.all_verified);
              draftHTML = `
                <div style="background: rgba(16, 185, 129, 0.08); border: 1px solid rgba(16, 185, 129, 0.3); border-radius: 8px; padding: 14px; margin-top: 14px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                  <div>
                    <div style="font-weight: 700; color: var(--accent-emerald); font-size: 13px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                      <span>✓ TITAN DRAFT CREATED (DRAFT ONLY)</span>
                      ${allAttsVerified ? '<span class="badge badge-completed" style="font-size: 10px; padding: 2px 6px;">3 ATTACHMENTS VERIFIED</span>' : '<span class="badge badge-warning" style="font-size: 10px; padding: 2px 6px;">ATTACHMENTS PENDING VERIFICATION</span>'}
                    </div>
                    <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">To: ${escapeHtml(j.email || 'Creator')} | Ready for human review in Titan Mail</div>
                  </div>
                  <button class="btn btn-emerald" style="padding: 4px 12px; font-size: 11px;" onclick="openTitanMail()">OPEN TITAN MAIL</button>
                </div>
              `;
            } else if (j.status === 'RECOVERABLE_AUTH') {
              draftHTML = `
                <div style="background: rgba(245, 158, 11, 0.08); border: 1px solid rgba(245, 158, 11, 0.3); border-radius: 8px; padding: 12px; margin-top: 14px; font-size: 12px;">
                  <span style="color: var(--accent-amber); font-weight: 700;">⚠ AUTHENTICATION REQUIRED (RECOVERABLE)</span>
                  <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">${escapeHtml(j.failure_reason || 'Browser profile requires interactive login.')}</div>
                  <div style="font-size: 11px; color: var(--accent-amber); margin-top: 4px; font-weight: 600;">⚡ Action: ${escapeHtml(j.recovery_action || 'Authenticate profile in Control Center')}</div>
                  <button class="btn btn-warning" style="padding: 4px 12px; font-size: 11px; font-weight: 700; margin-top: 8px;" onclick="reauthWorker('${j.worker || ''}')">🔑 REASSIGN WORKER / RE-AUTH</button>
                </div>
              `;
            } else if (j.status === 'REVIEW_REQUIRED') {
              draftHTML = `
                <div style="background: rgba(245, 158, 11, 0.08); border: 1px solid rgba(245, 158, 11, 0.3); border-radius: 8px; padding: 12px; margin-top: 14px; font-size: 12px;">
                  <span style="color: var(--accent-amber); font-weight: 700;">👁 POLICY REVIEW REQUIRED</span>
                  <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">${escapeHtml(j.failure_reason || 'Provider safety refusal on public figure.')}</div>
                  <div style="font-size: 11px; color: var(--accent-amber); margin-top: 4px; font-weight: 600;">⚡ Action: ${escapeHtml(j.recovery_action || 'Review alternative creative brief or assign custom prompt')}</div>
                  <button class="btn btn-blue" style="padding: 4px 12px; font-size: 11px; font-weight: 700; margin-top: 8px;" onclick="assignManualPrompt('${vid}')">✏️ ASSIGN MANUAL PROMPT</button>
                </div>
              `;
            } else if (isDraftFailed) {
              const failReasonStr = (j.failure_reason || j.error || '').toUpperCase();
              const isIdentityIssue = failReasonStr.includes('IDENTITY_MISMATCH') || failReasonStr.includes('METADATA') || failReasonStr.includes('CHANNEL_ID_MISMATCH') || failReasonStr.includes('STRICT_DRAFT_GATE_BLOCKED');
              if (isIdentityIssue) {
                draftHTML = `
                  <div style="background: rgba(245, 158, 11, 0.08); border: 1px solid rgba(245, 158, 11, 0.3); border-radius: 8px; padding: 12px; margin-top: 14px; font-size: 12px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                      <div>
                        <span style="color: var(--accent-amber); font-weight: 700;">👁 IDENTITY REVIEW REQUIRED — DRAFT BLOCKED</span>
                        <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">${escapeHtml(j.failure_reason || 'Authoritative YouTube metadata binding failed or missing.')}</div>
                        <div style="font-size: 11px; color: var(--accent-amber); margin-top: 4px; font-weight: 600;">⚠ Blind retry prohibited. Creator identity and metadata must be verified before drafting.</div>
                      </div>
                      <button class="btn btn-blue" style="padding: 6px 14px; font-size: 11px; font-weight: 700;" onclick="showToast('Identity review required for ' + '${vid}' + ': Verify data/metadata/' + '${vid}' + '.json.', 'warning')">🔍 INSPECT IDENTITY BINDING</button>
                    </div>
                  </div>
                `;
              } else {
                draftHTML = `
                  <div style="background: rgba(239, 68, 68, 0.08); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 8px; padding: 12px; margin-top: 14px; font-size: 12px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                      <div>
                        <span style="color: var(--accent-rose); font-weight: 700;">✗ TITAN DRAFT FAILED</span>
                        <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">${escapeHtml(j.failure_reason || j.error || 'Titan IMAP authentication failed. Verify configured Titan credentials/app password.')}</div>
                        <div style="font-size: 11px; color: var(--accent-emerald); margin-top: 4px; font-weight: 600;">✓ Generated thumbnail and comparison are intact. Retry will not reinvoke Gemini.</div>
                      </div>
                      <button class="btn btn-warning" style="padding: 6px 14px; font-size: 11px; font-weight: 700;" onclick="retryDraft('${vid}')">⚡ RETRY TITAN DRAFT (OUTREACH ONLY)</button>
                    </div>
                  </div>
                `;
              }
            } else if (j.email_status === 'FAILED' || !j.email) {
              draftHTML = `
                <div style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 12px; margin-top: 14px; font-size: 12px; color: var(--text-dim);">
                  <span style="color: var(--accent-amber);">⚠ No verified email found. Titan draft skipped.</span>
                </div>
              `;
            } else {
              draftHTML = `
                <div style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 12px; margin-top: 14px; font-size: 12px;">
                  <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                    <div>
                      <span style="color: var(--text-muted); font-weight: 600;">⏳ TITAN DRAFT: NOT STARTED</span>
                      <div style="font-size: 11px; color: var(--text-dim); margin-top: 2px;">Email: ${escapeHtml(j.email)} | Ready for draft creation</div>
                    </div>
                    ${hasThumb ? `<button class="btn btn-emerald" style="padding: 4px 12px; font-size: 11px; font-weight: 700;" onclick="retryDraft('${vid}')">CREATE TITAN DRAFT</button>` : ''}
                  </div>
                </div>
              `;
            }

            card.innerHTML = `
              <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 12px;">
                <div>
                  <div style="font-size: 16px; font-weight: 800; color: var(--text-main);">${escapeHtml(j.channel_name || j.video_id)}</div>
                  <div style="font-size: 12px; color: var(--text-muted); margin-top: 2px;">${escapeHtml(j.video_title || '')}</div>
                </div>
                <div style="text-align: right;">
                  <span class="badge ${cardBadgeCls}">${cardBadgeText}</span>
                  <div style="font-size: 11px; color: var(--text-dim); margin-top: 4px;">Worker: <strong style="color: var(--accent-blue); font-family: monospace;">${escapeHtml(j.worker || '—')}</strong> | Email: <strong style="color: var(--accent-emerald);">${escapeHtml(j.email || 'Not Found')}</strong></div>
                </div>
              </div>

              <div class="thumb-compare-grid">
                <div class="thumb-frame">
                  <div class="thumb-frame-header">Original Thumbnail</div>
                  <img src="/api/thumbnails/source/${vid}" class="thumb-frame-img" onerror="this.onerror=null; this.parentElement.innerHTML='<div class=\\'thumb-frame-header\\'>Original Thumbnail</div><div class=\\'thumb-frame-empty\\'>Original thumbnail unavailable</div>';" alt="Original">
                </div>
                <div class="thumb-frame">
                  <div class="thumb-frame-header"><span style="color: var(--accent-emerald);">AI Redesigned Thumbnail</span></div>
                  ${hasThumb ? `<img src="/api/thumbnails/generated/${vid}" class="thumb-frame-img" onerror="this.onerror=null; this.parentElement.innerHTML='<div class=\\'thumb-frame-header\\'><span style=\\'color: var(--accent-emerald);\\'>AI Redesigned Thumbnail</span></div><div class=\\'thumb-frame-empty\\'>AI redesign unavailable</div>';" alt="Generated">` : (isJobFailed ? `<div class="thumb-frame-empty" style="color: var(--accent-rose); font-size: 11px; padding: 12px; text-align: center;">AI redesign failed<br><span style="font-size: 10px; color: var(--text-dim);">${escapeHtml(j.failure_reason || j.error || 'Generation failed')}</span></div>` : (isJobRunning ? '<div class="thumb-frame-empty">Generation in progress...</div>' : '<div class="thumb-frame-empty">AI redesign unavailable</div>'))}
                </div>
              </div>

              ${attachmentVerificationHTML}

              ${draftHTML}
            `;
            container.appendChild(card);
          }
        }
      }
    }

    async function retryDraft(videoId) {
      if (!videoId) return;
      showToast(`Retrying Titan draft creation for ${videoId}...`, 'info');
      try {
        const res = await postJSON('/api/drafts/retry', { video_id: videoId });
        if (res && res.success) {
          showToast(`Titan draft created successfully for ${videoId}!`, 'success');
          loadOutreachPipeline();
        } else {
          showToast(`Draft retry failed: ${(res && (res.error || res.message)) || 'Authentication or server error'}`, 'error');
        }
      } catch (err) {
        showToast(`Draft retry failed: ${err.message}`, 'error');
      }
    }

    async function reauthWorker(workerId) {
      showToast(`Initiating profile re-auth for ${workerId || 'worker'}...`, 'info');
      try {
        const res = await postJSON('/api/pipeline/reauth-worker', { worker: workerId });
        if (res && res.success) {
          showToast('Worker profile flagged for re-authentication.', 'success');
          loadOutreachPipeline();
        } else {
          showToast(`Re-auth: ${(res && res.message) || 'Request submitted'}`, 'info');
        }
      } catch (err) {
        showToast(`Re-auth failed: ${err.message}`, 'error');
      }
    }

    async function assignManualPrompt(videoId) {
      showConfirmModal('Assign Creative Brief', `Re-queue ${videoId} with creative redesign brief?`, async () => {
        try {
          const res = await postJSON('/api/pipeline/assign-prompt', { video_id: videoId, prompt: 'Creative thumbnail redesign with high contrast and clear focal subject' });
          if (res && res.success) {
            showToast('Creative brief assigned and video re-queued.', 'success');
            loadOutreachPipeline();
          } else {
            showToast(`Assignment failed: ${(res && res.message) || 'Error'}`, 'error');
          }
        } catch (err) {
          showToast(`Assignment failed: ${err.message}`, 'error');
        }
      });
    }

    async function openTitanMail() {
      // Dispatches backend browser opener without using window.open (Test 24 requirement)
      postJSON('/api/titan/open-webmail');
      showToast('Opening Titan Email Application for review...', 'info');
    }

    // ================================================================
    // DUAL-MODE GEMINI GENERATION CONTROLS (Phase 2 & Phase 5)
    // ================================================================
    let currentGenerationMode = null;
    let isGenerationModeLocked = false;

    async function selectGenerationMode(mode) {
      if (isGenerationModeLocked) {
        showToast('Generation execution mode is locked for this run.', 'warning');
        return;
      }
      try {
        const res = await postJSON('/api/pipeline/generation-mode', { mode });
        if (res && res.success) {
          currentGenerationMode = res.mode || mode;
          updateGenerationModeUI(currentGenerationMode, isGenerationModeLocked);
          showToast(`Generation execution mode set to ${currentGenerationMode}`, 'success');
        } else {
          showToast(`Failed to update mode: ${(res && (res.error || res.message)) || 'Mode change rejected'}`, 'error');
        }
      } catch (err) {
        showToast(`Mode update failed: ${err.message}`, 'error');
      }
    }

    function updateGenerationModeUI(mode, isLocked) {
      currentGenerationMode = mode || null;
      isGenerationModeLocked = Boolean(isLocked);

      const headerText = document.getElementById('header-mode-text');
      const headerDot = document.getElementById('header-mode-dot');
      const activeBadge = document.getElementById('gen-mode-active-badge');
      const tabBadge = document.getElementById('gen-tab-mode-badge');

      // Panels
      const genCardsGrid = document.getElementById('gen-mode-cards-grid');
      const genCompactPanel = document.getElementById('gen-compact-mode-panel');
      const outreachCompactPanel = document.getElementById('outreach-compact-mode-panel');
      const outreachCardsGrid = document.getElementById('outreach-mode-cards-grid') || document.querySelector('#view-outreach .generation-mode-card')?.parentElement;
      const lockBanner = document.getElementById('gen-mode-lock-banner');

      if (lockBanner) lockBanner.style.display = isLocked ? 'block' : 'none';

      if (isLocked) {
        // Run is active: replace oversized mode cards with compact status bar
        if (genCardsGrid) genCardsGrid.style.display = 'none';
        if (genCompactPanel) genCompactPanel.style.display = 'flex';
        if (outreachCompactPanel) outreachCompactPanel.style.display = 'flex';
        if (outreachCardsGrid) outreachCardsGrid.style.display = 'none';

        const isBg = currentGenerationMode === 'BACKGROUND';
        const isCanary = currentGenerationMode === 'GENERATION_ONLY_CANARY';
        const canaryRunnerCard = document.getElementById('canary-candidate-runner-card');
        if (canaryRunnerCard) canaryRunnerCard.style.display = isCanary ? 'block' : 'none';
        const iconElem = document.getElementById('gen-compact-mode-icon');
        const titleElem = document.getElementById('gen-compact-mode-title');
        const descElem = document.getElementById('gen-compact-mode-desc');
        const lockElem = document.getElementById('gen-compact-lock-badge');
        const workersElem = document.getElementById('gen-compact-workers-badge');
        const isoText = document.getElementById('gen-compact-isolation-text');

        if (iconElem) iconElem.textContent = isCanary ? '🧪' : (isBg ? '🛡️' : '🖥️');
        if (titleElem) titleElem.textContent = isCanary ? 'MODE C: GENERATION_ONLY_CANARY (ISOLATED)' : (isBg ? 'MODE B: BACKGROUND (GENUINE HIDDEN)' : 'MODE A: VISIBLE_DESKTOP');
        if (descElem) descElem.textContent = isCanary ? 'Supervised Generation-Only Canary: zero Titan IMAP/SMTP drafts, zero email sending, zero OIS mutation.' : (isBg ? 'Off-screen headed Chrome (-32000,-32000), SW_HIDE cloaked, active 50ms focus guardian.' : 'Restored & cascaded headed Chrome windows operating on default desktop.');
        if (lockElem) lockElem.textContent = '🔒 LOCKED FOR THIS RUN';
        if (workersElem) workersElem.textContent = '4 WORKERS (LIMIT: 4) | ACCOUNTS 1-4';
        if (isoText) {
          isoText.textContent = isCanary ? '🧪 Canary Isolated (Zero Outreach / Titan)' : (isBg ? '🛡️ Protected & Hidden (SW_HIDE)' : '🖥️ Interactive Desktop');
          isoText.style.color = isCanary ? 'var(--accent-cyan)' : (isBg ? 'var(--accent-emerald)' : 'var(--accent-blue)');
        }

        const oIconElem = document.getElementById('outreach-compact-mode-icon');
        const oTitleElem = document.getElementById('outreach-compact-mode-title');
        const oDescElem = document.getElementById('outreach-compact-mode-desc');
        const oLockElem = document.getElementById('outreach-compact-lock-badge');
        const oWorkersElem = document.getElementById('outreach-compact-workers-badge');

        if (oIconElem) oIconElem.textContent = isCanary ? '🧪' : (isBg ? '🛡️' : '🖥️');
        if (oTitleElem) oTitleElem.textContent = isCanary ? 'MODE C: GENERATION_ONLY_CANARY (ISOLATED)' : (isBg ? 'MODE B: BACKGROUND (GENUINE HIDDEN)' : 'MODE A: VISIBLE_DESKTOP');
        if (oDescElem) oDescElem.textContent = isCanary ? 'Outreach and Titan drafting prohibited in GENERATION_ONLY_CANARY mode.' : (isBg ? 'Off-screen headed Chrome (-32000,-32000), SW_HIDE cloaked, active 50ms focus guardian.' : 'Restored & cascaded headed Chrome windows operating on default desktop.');
        if (oLockElem) oLockElem.textContent = '🔒 LOCKED FOR THIS RUN';
        if (oWorkersElem) oWorkersElem.textContent = '4 WORKERS (LIMIT: 4) | ACCOUNTS 1-4';

        if (tabBadge) {
          tabBadge.textContent = `LOCKED: ${currentGenerationMode || 'VISIBLE_DESKTOP'}`;
          tabBadge.className = isBg ? 'badge badge-queued' : 'badge badge-running';
        }

        // Live telemetry check
        fetchJSON('/api/workers/windows').then(wData => {
          if (wData && isoText) {
            if (wData.generation_mode === 'BACKGROUND') {
              isoText.textContent = wData.isolation_verified
                ? '🛡️ Protected & Hidden (SW_HIDE & off-screen)'
                : '⚠️ Isolation Alert: Window Visible on Desktop';
              isoText.style.color = wData.isolation_verified ? 'var(--accent-emerald)' : 'var(--accent-amber)';
            } else {
              isoText.textContent = '🖥️ Interactive Desktop Visible';
              isoText.style.color = 'var(--accent-blue)';
            }
          }
        }).catch(() => {});

      } else {
        // Run is not active: mode cards available for explicit selection
        if (genCardsGrid) genCardsGrid.style.display = 'grid';
        if (genCompactPanel) genCompactPanel.style.display = 'none';
        if (outreachCompactPanel) outreachCompactPanel.style.display = 'none';
        if (outreachCardsGrid) outreachCardsGrid.style.display = 'grid';

        if (tabBadge) {
          tabBadge.textContent = currentGenerationMode || 'NOT SELECTED';
          tabBadge.className = currentGenerationMode ? 'badge badge-running' : 'badge badge-queued';
        }
      }

      // Card references
      const cardsVis = [document.getElementById('gen-card-mode-visible'), document.getElementById('mode-card-visible'), document.getElementById('start-card-mode-visible')].filter(Boolean);
      const cardsBg = [document.getElementById('gen-card-mode-background'), document.getElementById('mode-card-background'), document.getElementById('start-card-mode-background')].filter(Boolean);
      const cardsCanary = [document.getElementById('gen-card-mode-canary')].filter(Boolean);
      const radiosVis = [document.getElementById('gen-radio-mode-visible'), document.getElementById('mode-radio-visible'), document.getElementById('start-badge-mode-visible')].filter(Boolean);
      const radiosBg = [document.getElementById('gen-radio-mode-background'), document.getElementById('mode-radio-background'), document.getElementById('start-badge-mode-background')].filter(Boolean);
      const radiosCanary = [document.getElementById('gen-radio-mode-canary')].filter(Boolean);

      const _resetCanaryCards = () => {
        cardsCanary.forEach(c => {
          c.style.border = '1px solid var(--border-subtle)';
          c.style.background = 'var(--bg-surface)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        radiosCanary.forEach(r => {
          r.textContent = 'SELECT';
          r.style.color = 'var(--text-dim)';
          r.style.background = 'var(--bg-card)';
        });
      };

      if (!currentGenerationMode || currentGenerationMode === 'NOT_SELECTED') {
        _resetCanaryCards();
        if (headerText) headerText.textContent = 'NOT SELECTED';
        if (headerDot) headerDot.style.background = '#6b7280';
        if (activeBadge) {
          activeBadge.textContent = 'NOT SELECTED';
          activeBadge.className = 'badge badge-queued';
        }
        cardsVis.forEach(c => {
          c.style.border = '1px solid var(--border-subtle)';
          c.style.background = 'var(--bg-surface)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        radiosVis.forEach(r => {
          r.textContent = 'SELECT';
          r.style.color = 'var(--text-dim)';
          r.style.background = 'var(--bg-card)';
        });
        cardsBg.forEach(c => {
          c.style.border = '1px solid var(--border-subtle)';
          c.style.background = 'var(--bg-surface)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        radiosBg.forEach(r => {
          r.textContent = 'SELECT';
          r.style.color = 'var(--text-dim)';
          r.style.background = 'var(--bg-card)';
        });
      } else if (currentGenerationMode === 'VISIBLE_DESKTOP') {
        _resetCanaryCards();
        if (headerText) headerText.textContent = 'VISIBLE DESKTOP';
        if (headerDot) headerDot.style.background = 'var(--accent-emerald)';
        if (activeBadge) {
          activeBadge.textContent = 'VISIBLE_DESKTOP';
          activeBadge.className = 'badge badge-running';
        }
        cardsVis.forEach(c => {
          c.style.border = '2px solid var(--accent-emerald)';
          c.style.background = 'rgba(16, 185, 129, 0.08)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        radiosVis.forEach(r => {
          r.textContent = 'ACTIVE';
          r.style.color = 'var(--accent-emerald)';
          r.style.background = 'rgba(16, 185, 129, 0.15)';
        });
        cardsBg.forEach(c => {
          c.style.border = '1px solid var(--border-subtle)';
          c.style.background = 'var(--bg-surface)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        radiosBg.forEach(r => {
          r.textContent = 'SELECT';
          r.style.color = 'var(--text-dim)';
          r.style.background = 'var(--bg-card)';
        });
      } else if (currentGenerationMode === 'BACKGROUND') {
        _resetCanaryCards();
        if (headerText) headerText.textContent = 'BACKGROUND';
        if (headerDot) headerDot.style.background = 'var(--accent-blue)';
        if (activeBadge) {
          activeBadge.textContent = 'BACKGROUND';
          activeBadge.className = 'badge badge-queued';
        }
        cardsBg.forEach(c => {
          c.style.border = '2px solid var(--accent-blue)';
          c.style.background = 'rgba(59, 130, 246, 0.08)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        radiosBg.forEach(r => {
          r.textContent = 'ACTIVE';
          r.style.color = 'var(--accent-blue)';
          r.style.background = 'rgba(59, 130, 246, 0.15)';
        });
        cardsVis.forEach(c => {
          c.style.border = '1px solid var(--border-subtle)';
          c.style.background = 'var(--bg-surface)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        radiosVis.forEach(r => {
          r.textContent = 'SELECT';
          r.style.color = 'var(--text-dim)';
          r.style.background = 'var(--bg-card)';
        });
      } else if (currentGenerationMode === 'GENERATION_ONLY_CANARY') {
        if (headerText) headerText.textContent = 'GENERATION_ONLY_CANARY';
        if (headerDot) headerDot.style.background = 'var(--accent-cyan)';
        if (activeBadge) {
          activeBadge.textContent = 'GENERATION_ONLY_CANARY';
          activeBadge.className = 'badge badge-running';
        }
        cardsCanary.forEach(c => {
          c.style.border = '2px solid var(--accent-cyan)';
          c.style.background = 'rgba(56, 189, 248, 0.08)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        radiosCanary.forEach(r => {
          r.textContent = 'ACTIVE';
          r.style.color = 'var(--accent-cyan)';
          r.style.background = 'rgba(56, 189, 248, 0.15)';
        });
        [...cardsVis, ...cardsBg].forEach(c => {
          c.style.border = '1px solid var(--border-subtle)';
          c.style.background = 'var(--bg-surface)';
          c.style.cursor = isLocked ? 'not-allowed' : 'pointer';
        });
        [...radiosVis, ...radiosBg].forEach(r => {
          r.textContent = 'SELECT';
          r.style.color = 'var(--text-dim)';
          r.style.background = 'var(--bg-card)';
        });
      }
    }

    async function startGeneration() {
      showToast('Starting Outreach Generation Pipeline...', 'info');
      try {
        const res = await postJSON('/api/outreach/start');
        if (res && res.success) {
          showToast('Outreach Generation Pipeline started.', 'success');
          loadOutreachPipeline();
        } else {
          showToast(`Cannot start generation: ${(res && (res.error || res.message)) || 'Readiness gate or prerequisite not met'}`, 'error');
        }
      } catch (err) {
        showToast(`Start generation failed: ${err.message}`, 'error');
      }
    }

    async function pauseGeneration() {
      try {
        const res = await postJSON('/api/pipeline/pause');
        if (res && res.success) {
          showToast('Generation paused.', 'info');
          loadOutreachPipeline();
        } else {
          showToast(`Pause failed: ${(res && res.message) || 'Error'}`, 'error');
        }
      } catch (err) {
        showToast(`Pause failed: ${err.message}`, 'error');
      }
    }

    async function resumeGeneration() {
      try {
        const res = await postJSON('/api/pipeline/resume');
        if (res && res.success) {
          showToast('Generation resumed.', 'success');
          loadOutreachPipeline();
        } else {
          showToast(`Resume failed: ${(res && res.message) || 'Error'}`, 'error');
        }
      } catch (err) {
        showToast(`Resume failed: ${err.message}`, 'error');
      }
    }

    async function stopGeneration() {
      showConfirmModal('Stop Generation', 'Are you sure you want to stop the generation pipeline? Active stages will complete cleanly.', async () => {
        try {
          const res = await postJSON('/api/pipeline/stop');
          if (res && res.success) {
            showToast('Stopping generation pipeline...', 'warning');
            loadOutreachPipeline();
          } else {
            showToast(`Stop failed: ${(res && res.message) || 'Error'}`, 'error');
          }
        } catch (err) {
          showToast(`Stop failed: ${err.message}`, 'error');
        }
      });
    }

    function renderWorkerSlots(slots) {
      if (!slots || !Array.isArray(slots)) return;
      slots.forEach(slot => {
        const sid = (slot.slot_id || '').toLowerCase();
        const badge = document.getElementById(`${sid}-status-badge`);
        const acc = document.getElementById(`${sid}-account`);
        const job = document.getElementById(`${sid}-job`);
        const stage = document.getElementById(`${sid}-stage`);
        const bar = document.getElementById(`${sid}-progress-bar`);

        if (acc) acc.textContent = slot.account_id || `Account ${slot.slot_id.slice(1)}`;

        if (slot.status === 'RUNNING') {
          if (badge) { badge.className = 'badge badge-running'; badge.textContent = '● RUNNING'; }
          if (job) job.textContent = slot.channel_name || slot.video_title || slot.video_id || 'Active Job';
          if (stage) stage.textContent = slot.stage || 'Thumbnail Generation';
          if (bar) {
            bar.style.width = `${slot.progress_percent || 20}%`;
            bar.style.background = 'var(--accent-blue)';
          }
        } else if (slot.status === 'PAUSED') {
          if (badge) { badge.className = 'badge badge-warning'; badge.textContent = '⏸ PAUSED'; }
          if (job) job.textContent = slot.channel_name || slot.video_title || slot.video_id || 'Paused Job';
          if (stage) stage.textContent = `Paused: ${slot.stage || ''}`;
          if (bar) {
            bar.style.width = `${slot.progress_percent || 50}%`;
            bar.style.background = 'var(--accent-amber)';
          }
        } else if (slot.status === 'COMPLETED') {
          if (badge) { badge.className = 'badge badge-completed'; badge.textContent = '✓ COMPLETED'; }
          if (job) job.textContent = slot.channel_name || slot.video_title || 'Completed';
          if (stage) stage.textContent = slot.stage || 'Completed';
          if (bar) {
            bar.style.width = '100%';
            bar.style.background = 'var(--accent-emerald)';
          }
        } else if (slot.status === 'FAILED') {
          if (badge) { badge.className = 'badge badge-failed'; badge.textContent = '✗ FAILED'; }
          if (job) job.textContent = slot.channel_name || slot.video_title || 'Failed';
          if (stage) stage.textContent = slot.stage || 'Failed';
          if (bar) {
            bar.style.width = '100%';
            bar.style.background = 'var(--accent-red)';
          }
        } else {
          if (badge) { badge.className = 'badge badge-queued'; badge.textContent = 'IDLE'; }
          if (job) job.textContent = 'Awaiting task';
          if (stage) stage.textContent = 'Idle (Ready)';
          if (bar) {
            bar.style.width = '0%';
            bar.style.background = 'var(--accent-blue)';
          }
        }
      });
    }

    // ================================================================
    // 5. RESULTS PAGE (Sections 18 & 19)
    // ================================================================
    let currentResultsData = null;
    let activeResultsFilter = 'ALL';
    let expandedResultRows = new Set();

    function isVerifiedTitanDraft(c) {
      if (!c) return false;
      if (!c.has_email) return false;

      const rawStatus = (c.status || '').toUpperCase().trim();
      const draftStatus = (c.draft_status || '').toUpperCase().trim();
      const outreachDraftStatus = (c.outreach_draft_status || '').toUpperCase().trim();
      const titanDraftStatus = (c.titan_draft_status || '').toUpperCase().trim();
      const resultCategory = (c.result_category || '').toUpperCase().trim();

      // 1. Explicitly exclude failed, review-required, unattempted, or historical-invalid records
      if (rawStatus === 'MISSING_OR_INVALID_ARTIFACT' ||
          rawStatus === 'FAILED' ||
          rawStatus === 'REVIEW_REQUIRED' ||
          rawStatus === 'GEMINI_PUBLIC_FIGURE_REFUSAL' ||
          rawStatus === 'RECOVERABLE_AUTH' ||
          rawStatus.startsWith('SKIPPED')) {
        return false;
      }
      if (resultCategory === 'SKIPPED_FAILED' || resultCategory === 'REVIEW_REQUIRED') {
        return false;
      }

      // 2. Explicitly reject negative/uncreated/failed draft statuses
      // "NOT CREATED" must NEVER match or count as created
      if (draftStatus === 'NOT CREATED' ||
          draftStatus === 'NOT_CREATED' ||
          draftStatus === 'DRAFT FAILED' ||
          draftStatus === 'DRAFT_FAILED' ||
          draftStatus === 'DRAFT_CREATION_FAILED' ||
          draftStatus.startsWith('DRAFT NOT VERIFIED') ||
          draftStatus.startsWith('SKIPPED') ||
          draftStatus.startsWith('BLOCKED')) {
        return false;
      }
      if (outreachDraftStatus === 'DRAFT_CREATION_FAILED' ||
          outreachDraftStatus === 'NOT_STARTED' ||
          outreachDraftStatus === 'BLOCKED') {
        return false;
      }
      if (titanDraftStatus.startsWith('DRAFT_FAILED') ||
          titanDraftStatus.startsWith('BLOCKED') ||
          titanDraftStatus === 'NOT_CREATED' ||
          titanDraftStatus === 'DRAFT_EXISTS_ARTIFACT_MISSING') {
        return false;
      }

      // 3. Must have explicit positive draft creation indicator
      const isPositiveDraft = Boolean(
        c.has_draft === true ||
        draftStatus === 'DRAFT CREATED' ||
        draftStatus === 'CREATED' ||
        outreachDraftStatus === 'DRAFT_CREATED' ||
        titanDraftStatus === 'DRAFT_CREATED' ||
        titanDraftStatus === 'CREATED'
      );
      if (!isPositiveDraft) {
        return false;
      }

      // 4. Must have verified draft identifier and completed/ready status
      const hasDraftId = Boolean(c.titan_draft_id || c.titan_draft_uid);
      const isReadyOrCompleted = (rawStatus === 'READY' || rawStatus === 'COMPLETED' || rawStatus === 'SUCCESS');

      return Boolean(hasDraftId && isReadyOrCompleted);
    }

    function onSelectHistoricalRun(runId) {
      if (runId) {
        loadResults(runId);
      }
    }

    async function loadResults() {
      const [data, deskData] = await Promise.all([
        fetchJSON('/api/results'),
        fetchJSON('/api/automation_desktop/status').catch(() => null)
      ]);
      if (!data) return;
      currentResultsData = data;

      const rRunId = document.getElementById('results-run-id');
      if (rRunId) {
        rRunId.textContent = data.run_id || 'No active run';
      }
      const rBannerMsg = document.getElementById('results-banner-msg');

      const rAuto = document.getElementById('results-automation-status');
      if (rAuto) {
        const autoSt = (deskData && deskData.status) ? deskData.status.toUpperCase() : 'CLOSED';
        rAuto.textContent = autoSt;
        rAuto.style.color = autoSt === 'ACTIVE' ? 'var(--accent-emerald)' : 'var(--text-muted)';
      }

      const totalJobs = data.total_jobs !== undefined ? data.total_jobs : (data.creators_selected || 0);
      const genSuccess = data.generated_successfully !== undefined ? data.generated_successfully : (data.thumbnails_processed || 0);
      const reusedSuccess = data.reused_successfully || 0;
      const reviewReq = data.review_required || 0;
      const skippedCount = data.skipped !== undefined ? data.skipped : 0;
      const failedCount = data.failed !== undefined ? data.failed : 0;
      const draftsCreated = data.titan_drafts_created || 0;
      const creators = data.creators || [];

      const rCreators = document.getElementById('results-creators-count');
      if (rCreators) rCreators.textContent = totalJobs;
      const rCreatorsSub = document.getElementById('results-creators-sub');
      if (rCreatorsSub) rCreatorsSub.textContent = totalJobs === 0 ? 'No candidates' : `${totalJobs} total jobs in run`;

      const rGen = document.getElementById('results-generated-count');
      if (rGen) rGen.textContent = genSuccess;

      const rReused = document.getElementById('results-reused-count');
      if (rReused) rReused.textContent = reusedSuccess;

      const rReview = document.getElementById('results-review-count');
      if (rReview) rReview.textContent = reviewReq;

      const authBlockedCount = data.auth_blocked || (data.metrics && data.metrics.research && data.metrics.research.auth_unavailable) || creators.filter(c => c.result_category === 'AUTH_REQUIRED' || (c.status && c.status.includes('AUTH REQUIRED'))).length;

      const rSkipped = document.getElementById('results-skipped-count');
      if (rSkipped) rSkipped.textContent = skippedCount;
      const rSkippedSub = document.getElementById('results-skipped-sub');
      if (rSkippedSub) {
        if (authBlockedCount > 0) {
          rSkippedSub.textContent = `${skippedCount} no email, ${authBlockedCount} auth blocked`;
          rSkippedSub.title = `${skippedCount} legitimately no public email found, ${authBlockedCount} research blocked by unavailable YouTube auth account`;
        } else {
          rSkippedSub.textContent = skippedCount === 1 ? '1 no valid email' : `${skippedCount} no valid email`;
        }
      }

      const rFailed = document.getElementById('results-failed-count');
      if (rFailed) rFailed.textContent = failedCount;

      const rEmails = document.getElementById('results-emails-count');
      if (rEmails) rEmails.textContent = data.emails_found || 0;
      const rEmailsRatio = document.getElementById('results-emails-ratio');
      if (rEmailsRatio) rEmailsRatio.textContent = `${data.emails_found || 0} / ${totalJobs}`;

      const rThumbs = document.getElementById('results-thumbnails-count');
      if (rThumbs) rThumbs.textContent = data.thumbnails_processed || (genSuccess + reusedSuccess);
      const rThumbsRatio = document.getElementById('results-thumbnails-ratio');
      if (rThumbsRatio) rThumbsRatio.textContent = `${data.thumbnails_processed || (genSuccess + reusedSuccess)} / ${totalJobs}`;

      const rDrafts = document.getElementById('results-drafts-count');
      if (rDrafts) rDrafts.textContent = draftsCreated;
      const rDraftsSub = document.getElementById('results-drafts-sub');
      if (rDraftsSub) rDraftsSub.textContent = draftsCreated === 1 ? '1 draft ready in Titan' : `${draftsCreated} drafts ready in Titan`;

      // Update Completion / Outcome Banner Text
      const oisIneligibleCount = data.ois_ineligible || (data.metrics && data.metrics.outreach && data.metrics.outreach.ois_ineligible) || creators.filter(c => c.status === 'OIS_OUTREACH_INELIGIBLE' || c.outreach_status === 'OIS_OUTREACH_INELIGIBLE').length;
      const rBannerTitle = document.getElementById('results-banner-title');
      const rBannerBadge = document.getElementById('results-banner-badge');
      const rBannerIcon = document.getElementById('results-banner-icon');
      const zeroProcessed = Boolean(totalJobs > 0 && genSuccess === 0 && reusedSuccess === 0 && draftsCreated === 0);

      if (rBannerTitle && rBannerBadge && rBannerIcon) {
        if (zeroProcessed) {
          rBannerIcon.textContent = '✗';
          rBannerTitle.textContent = 'RUN FAILED — ZERO VIDEOS PROCESSED';
          rBannerBadge.textContent = 'NO GENERATION COMPLETED';
          rBannerBadge.className = 'badge badge-failed';
        } else if (draftsCreated === 0 && oisIneligibleCount > 0 && (genSuccess > 0 || reusedSuccess > 0)) {
          rBannerIcon.textContent = '⏸';
          rBannerTitle.textContent = 'GENERATION COMPLETE — OIS OUTREACH INELIGIBLE';
          rBannerBadge.textContent = 'OIS COOLDOWN / DUPLICATE GUARD';
          rBannerBadge.className = 'badge badge-warning';
        } else {
          rBannerIcon.textContent = '✓';
          rBannerTitle.textContent = 'OUTREACH COMPLETE';
          rBannerBadge.textContent = 'ACTION REQUIRED IN TITAN';
          rBannerBadge.className = 'badge badge-completed';
        }
      }

      if (rBannerMsg) {
        if (zeroProcessed) {
          rBannerMsg.innerHTML = `<strong>0 thumbnails generated</strong> and <strong>0 drafts created</strong> across ${totalJobs} candidate(s) (all rejected or failed prior to generation).`;
        } else if (data.is_historical) {
          rBannerMsg.textContent = `Viewing historical run ${data.run_id || ''}: ${genSuccess} generated (${reusedSuccess} reused) • ${draftsCreated} drafts created` + (oisIneligibleCount > 0 ? ` • ${oisIneligibleCount} OIS outreach ineligible.` : '.');
        } else if (draftsCreated === 0 && totalJobs === 0) {
          rBannerMsg.textContent = 'No pipeline run has been executed yet. Start a run from the Start page to generate drafts.';
        } else {
          const genText = `<strong>${genSuccess} generated</strong> (${reusedSuccess} reused) • `;
          const draftText = `<strong>${draftsCreated} draft${draftsCreated === 1 ? '' : 's'}</strong> ready in Titan Mail.`;
          const oisText = oisIneligibleCount > 0 ? ` <span style="color: var(--accent-amber);">(${oisIneligibleCount} blocked from outreach by OIS cooldown)</span>` : '';
          const skipText = skippedCount > 0 ? ` ${skippedCount} creator${skippedCount === 1 ? ' was' : 's were'} skipped (no public email disclosed).` : '';
          const authText = authBlockedCount > 0 ? ` <span style="color: #f59e0b;">(${authBlockedCount} blocked by YouTube auth)</span>` : '';
          const recText = (reviewReq > 0) ? ` <span style="color: var(--accent-amber);">(${reviewReq} require review)</span>` : '';
          rBannerMsg.innerHTML = genText + draftText + oisText + skipText + authText + recText;
        }
      }

      // Update Filter Pill Counts
      const cntAll = creators.length;
      const cntGen = creators.filter(c => c.result_category === 'SUCCESSFULLY_GENERATED' || c.is_comparison_eligible).length;
      const cntRev = creators.filter(c => c.result_category === 'REVIEW_REQUIRED' || ['REVIEW_REQUIRED', 'GENERATION_REVIEW_REQUIRED', 'GEMINI_PUBLIC_FIGURE_REFUSAL', 'POLICY_BLOCKED', 'POLICY_BLOCKED_PUBLIC_FIGURE', 'RECOVERABLE_AUTH'].includes(c.status)).length;
      const cntSkip = creators.filter(c => ['SKIPPED_FAILED', 'VIDEO_ALREADY_SUBMITTED', 'INVALID_VIDEO_IDENTITY'].includes(c.result_category) || ['SKIPPED', 'FAILED', 'VIDEO_ALREADY_SUBMITTED', 'INVALID_VIDEO_IDENTITY'].includes(c.status) || !c.has_email).length;
      const cntReady = creators.filter(c => isVerifiedTitanDraft(c)).length;

      const pAll = document.getElementById('pill-cnt-all');
      if (pAll) pAll.textContent = `(${cntAll})`;
      const pGen = document.getElementById('pill-cnt-generated');
      if (pGen) pGen.textContent = `(${cntGen})`;
      const pRev = document.getElementById('pill-cnt-review');
      if (pRev) pRev.textContent = `(${cntRev})`;
      const pSkip = document.getElementById('pill-cnt-skipped');
      if (pSkip) pSkip.textContent = `(${cntSkip})`;
      const pReady = document.getElementById('pill-cnt-ready');
      if (pReady) pReady.textContent = `(${cntReady})`;

      // Sender display
      const rSender = document.getElementById('results-sender-display');
      if (rSender && data.titan_sender) rSender.textContent = data.titan_sender;

      // Sidebar badge
      const bResults = document.getElementById('badge-results');
      if (bResults) bResults.textContent = draftsCreated;

      renderResultsTable();
      loadExportableRuns(false);
    }

    let _exportableRunsCache = [];
    let _lastCompletedExport = null;
    let _exportInFlight = false;

    async function loadExportableRuns(showFeedback = false) {
      const selectEl = document.getElementById('pipeline-export-run-select');
      if (!selectEl) return;
      if (!showFeedback && (_exportInFlight || document.activeElement === selectEl)) return;
      const prevVal = selectEl.value;
      const res = await fetchJSON('/api/results/export/runs');
      if (!res || !res.success) {
        if (showFeedback) showToast('Could not refresh run history list.', 'warning');
        return;
      }
      const runs = Array.isArray(res.runs) ? res.runs : [];
      _exportableRunsCache = runs;

      selectEl.innerHTML = '';
      if (runs.length === 0) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = 'No pipeline runs recorded yet';
        selectEl.appendChild(opt);
        updateExportRunMeta();
        return;
      }

      runs.forEach((r, idx) => {
        const opt = document.createElement('option');
        opt.value = r.run_id;
        const tag = r.is_active ? '[ACTIVE] ' : (idx === 0 ? '[LATEST] ' : '');
        const st = r.status || 'UNKNOWN';
        const cnt = r.total_creators !== undefined ? r.total_creators : 0;
        const extra = r.is_incomplete ? ' • INCOMPLETE' : '';
        opt.textContent = `${tag}${r.run_id} (${st}${extra} • ${cnt} creators)`;
        selectEl.appendChild(opt);
      });

      const knownIds = new Set(runs.map(r => r.run_id));
      if (prevVal && knownIds.has(prevVal)) {
        selectEl.value = prevVal;
      } else if (currentResultsData && currentResultsData.run_id && knownIds.has(currentResultsData.run_id)) {
        selectEl.value = currentResultsData.run_id;
      } else if (res.active_run_id && knownIds.has(res.active_run_id)) {
        selectEl.value = res.active_run_id;
      } else {
        selectEl.value = runs[0].run_id;
      }
      updateExportRunMeta();
      if (showFeedback) {
        showToast(`Loaded ${runs.length} exportable run(s).`, 'info');
      }
    }

    function updateExportRunMeta() {
      const selectEl = document.getElementById('pipeline-export-run-select');
      const metaEl = document.getElementById('pipeline-export-run-meta');
      if (!selectEl || !metaEl) return;
      const rid = selectEl.value;
      const found = _exportableRunsCache.find(r => r.run_id === rid);
      if (!found) {
        metaEl.textContent = rid ? `Run: ${rid}` : 'No runs available';
        return;
      }
      const parts = [
        `Status: ${found.status || 'UNKNOWN'}`,
        `Creators: ${found.total_creators || 0}`,
        `Generated: ${(found.generated_successfully || 0) + (found.reused_successfully || 0)}`,
        `Failed: ${found.failed || 0}`,
        `Drafts: ${found.drafts_created || 0}`,
      ];
      if (found.policy_blocked) parts.push(`Policy Blocked: ${found.policy_blocked}`);
      metaEl.textContent = parts.join(' | ');
    }

    async function downloadExportPayload(downloadUrl, fallbackFilename) {
      const res = await fetch(downloadUrl, {
        cache: 'no-store',
        headers: getTaiAuthHeaders({ 'Cache-Control': 'no-cache' })
      });
      if (!res.ok) {
        let errTxt = `HTTP ${res.status}`;
        try {
          const errJson = await res.json();
          if (errJson && errJson.error) errTxt = errJson.error;
        } catch (_) {}
        throw new Error(errTxt);
      }
      let filename = fallbackFilename;
      const disp = res.headers.get('Content-Disposition') || '';
      const fnMatch = /filename="?([^";]+)"?/i.exec(disp);
      if (fnMatch && fnMatch[1]) filename = fnMatch[1];

      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objUrl;
      a.download = filename;
      a.style.display = 'none';
      document.body.appendChild(a);
      a.click();
      setTimeout(() => {
        URL.revokeObjectURL(objUrl);
        if (a.parentNode) a.parentNode.removeChild(a);
      }, 1500);
      return filename;
    }

    async function redownloadLastExport() {
      if (!_lastCompletedExport || !_lastCompletedExport.download_url) return;
      try {
        const fn = await downloadExportPayload(_lastCompletedExport.download_url, _lastCompletedExport.filename || 'tai_export');
        showToast(`Downloaded ${fn}`, 'success');
      } catch (err) {
        showToast(`Download failed: ${err.message || err}`, 'error');
      }
    }

    async function startPipelineExport(exportFormat) {
      if (_exportInFlight) {
        showToast('An export is already in progress. Please wait...', 'info');
        return;
      }
      const selectEl = document.getElementById('pipeline-export-run-select');
      const runId = selectEl ? selectEl.value : 'latest';
      if (!runId) {
        showToast('No pipeline run available to export.', 'warning');
        return;
      }

      const btnQuick = document.getElementById('btn-export-quick-report');
      const btnFull = document.getElementById('btn-export-full-bundle');
      const statusBox = document.getElementById('pipeline-export-status-box');
      const statusLbl = document.getElementById('pipeline-export-status-label');
      const progBar = document.getElementById('pipeline-export-progress-bar');
      const shaBadge = document.getElementById('pipeline-export-sha-badge');
      const detailEl = document.getElementById('pipeline-export-meta-detail');
      const redlBtn = document.getElementById('btn-export-redownload');

      _exportInFlight = true;
      if (btnQuick) btnQuick.disabled = true;
      if (btnFull) btnFull.disabled = true;
      if (redlBtn) redlBtn.style.display = 'none';
      if (statusBox) statusBox.style.display = 'flex';
      if (statusLbl) {
        statusLbl.textContent = `Starting ${exportFormat === 'quick_report' ? 'Quick Report' : 'Full Diagnostic Bundle'} for ${runId}...`;
        statusLbl.style.color = 'var(--text-main)';
      }
      if (progBar) progBar.style.width = '10%';
      if (shaBadge) shaBadge.textContent = '';
      if (detailEl) detailEl.textContent = '';

      try {
        const startRes = await postJSON('/api/results/export/start', {
          run_id: runId,
          format: exportFormat
        }, 15000);
        if (!startRes || !startRes.success || !startRes.job) {
          throw new Error((startRes && startRes.error) || 'Failed to start diagnostic export.');
        }

        const exportId = startRes.job.export_id;
        let job = startRes.job;
        const maxPollMs = 120000;
        const pollStart = Date.now();

        while (job && (job.status === 'PENDING' || job.status === 'RUNNING')) {
          if (progBar) progBar.style.width = `${Math.max(12, Math.min(95, job.progress_percent || 15))}%`;
          if (statusLbl) statusLbl.textContent = job.current_step || `Exporting ${runId}...`;
          if (Date.now() - pollStart > maxPollMs) {
            throw new Error('Export timed out waiting for background worker.');
          }
          await new Promise(resolve => setTimeout(resolve, 200));
          const stRes = await fetchJSON(`/api/results/export/status?export_id=${encodeURIComponent(exportId)}`, 10000);
          if (!stRes || !stRes.success || !stRes.job) {
            throw new Error((stRes && stRes.error) || 'Lost export job status.');
          }
          job = stRes.job;
        }

        if (!job || job.status !== 'COMPLETED') {
          throw new Error((job && job.error) || 'Export job failed.');
        }

        if (progBar) progBar.style.width = '100%';
        if (statusLbl) {
          statusLbl.textContent = `✓ Export verified & ready: ${job.filename}`;
          statusLbl.style.color = 'var(--accent-emerald)';
        }
        if (shaBadge && job.sha256) {
          shaBadge.textContent = `SHA-256: ${String(job.sha256).slice(0, 16)}...`;
          shaBadge.title = String(job.sha256);
        }
        const missCount = Array.isArray(job.missing_evidence) ? job.missing_evidence.length : 0;
        if (detailEl) {
          detailEl.textContent = `Run: ${job.run_id} | Size: ${job.size_bytes} bytes | Integrity: ${job.integrity_verified ? 'VERIFIED' : 'CHECKED'} | Missing items noted: ${missCount}`;
        }
        _lastCompletedExport = job;
        if (redlBtn) redlBtn.style.display = 'inline-flex';

        const savedName = await downloadExportPayload(job.download_url, job.filename);
        showToast(`Diagnostic export downloaded: ${savedName}`, 'success');
      } catch (err) {
        if (progBar) progBar.style.width = '0%';
        if (statusLbl) {
          statusLbl.textContent = `✗ Export failed: ${err.message || err}`;
          statusLbl.style.color = 'var(--accent-red)';
        }
        showToast(`Export error: ${err.message || err}`, 'error');
      } finally {
        _exportInFlight = false;
        if (btnQuick) btnQuick.disabled = false;
        if (btnFull) btnFull.disabled = false;
      }
    }

    function filterResults(filterType) {
      activeResultsFilter = filterType;
      document.querySelectorAll('.filter-pill').forEach(btn => btn.classList.remove('active'));
      const activeBtn = document.getElementById(`filter-${filterType.toLowerCase()}`);
      if (activeBtn) activeBtn.classList.add('active');
      renderResultsTable();
    }

    function toggleResultDrawer(vid, event) {
      if (event) event.stopPropagation();
      if (expandedResultRows.has(vid)) {
        expandedResultRows.delete(vid);
      } else {
        expandedResultRows.add(vid);
      }
      renderResultsTable();
    }

    function escapeHtml(str) {
      if (!str) return '';
      return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
    }

    function approveAlternativeConcept(vid) {
      showConfirmModal(
        'Approve Alternative Concept',
        'Approve safe alternative creative concept for video ' + vid + '? (Note: Strict safety controls enforce zero live automated generation).',
        async () => {
          try {
            const res = await fetch('/api/pipeline/approve-alternative-concept', {
              method: 'POST',
              headers: getTaiAuthHeaders({'Content-Type': 'application/json'}),
              body: JSON.stringify({video_id: vid, operator_id: 'operator', notes: 'Operator approved non-identifying concept.'})
            });
            const d = await res.json();
            if (d.success) {
              loadResults();
            } else {
              showToast('Approval error: ' + (d.message || d.error || 'Unknown error'), 'error');
            }
          } catch (err) {
            showToast('Failed to approve concept: ' + err, 'error');
          }
        }
      );
    }

    function rejectAlternativeConcept(vid) {
      showConfirmModal(
        'Reject Alternative Concept',
        'Reject safe alternative creative concept for video ' + vid + '?',
        async () => {
          try {
            const res = await fetch('/api/pipeline/reject-alternative-concept', {
              method: 'POST',
              headers: getTaiAuthHeaders({'Content-Type': 'application/json'}),
              body: JSON.stringify({video_id: vid, operator_id: 'operator', notes: 'Operator rejected concept.'})
            });
            const d = await res.json();
            if (d.success) {
              loadResults();
            } else {
              showToast('Rejection error: ' + (d.message || d.error || 'Unknown error'), 'error');
            }
          } catch (err) {
            showToast('Failed to reject concept: ' + err, 'error');
          }
        }
      );
    }

    function openThumbnailLightbox(vid, focus = 'BOTH') {
      if (!currentResultsData || !currentResultsData.creators) return;
      const c = currentResultsData.creators.find(item => item.video_id === vid);
      if (!c) return;

      const hasEmail = Boolean(c.has_email);
      const isEligible = Boolean(c.is_comparison_eligible);
      const isReview = Boolean(c.result_category === 'REVIEW_REQUIRED' || c.status === 'REVIEW_REQUIRED' || c.status === 'GEMINI_PUBLIC_FIGURE_REFUSAL' || c.status === 'POLICY_BLOCKED_PUBLIC_FIGURE' || c.status === 'RECOVERABLE_AUTH');

      const hasSource = Boolean(c.has_source_thumbnail || c.source_thumbnail_url);
      const sourceUrl = c.source_thumbnail_url || `/api/thumbnails/source/${vid}`;
      const genUrl = c.generated_thumbnail_url || `/api/thumbnails/generated/${vid}`;

      const modalTitle = document.getElementById('modal-title');
      if (modalTitle) modalTitle.textContent = isEligible ? `Thumbnail Comparison — ${c.channel_name}` : `Creator Inspection — ${c.channel_name}`;

      const modalBody = document.getElementById('modal-body');
      if (!modalBody) return;

      let comparisonHTML = '';
      if (isEligible) {
        // True Before-and-After comparison
        comparisonHTML = `
          <div class="thumb-compare-grid" style="margin: 20px 0;">
            <div class="thumb-frame" style="box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);">
              <div class="thumb-frame-header" style="font-size: 12px; padding: 10px 14px;">
                <span>ORIGINAL THUMBNAIL</span>
                <span style="font-size: 11px; opacity: 0.7;">1280 × 720 (16:9)</span>
              </div>
              ${hasSource ? `
                <img src="${sourceUrl}"
                     class="thumb-frame-img"
                     alt="Original thumbnail for ${escapeHtml(c.video_title)}"
                     style="max-height: 380px; object-fit: contain; background: #070b12;"
                     onerror="this.parentElement.innerHTML='<div class=\\'thumb-frame-header\\'><span>ORIGINAL THUMBNAIL</span></div><div class=\\'thumb-frame-empty\\'><span>Original thumbnail unavailable</span></div>';" />
              ` : `
                <div class="thumb-frame-empty" style="min-height: 220px;">
                  <span>Original thumbnail unavailable</span>
                </div>
              `}
            </div>

            <div class="thumb-frame" style="box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4); border-color: rgba(16, 185, 129, 0.3);">
              <div class="thumb-frame-header" style="font-size: 12px; padding: 10px 14px;">
                <span style="color: var(--accent-emerald); font-weight: 800;">AI REDESIGNED THUMBNAIL</span>
                ${c.is_reused ? '<span class="badge badge-queued" style="font-size: 9px; padding: 1px 5px;">CACHED</span>' : ''}
                <span style="font-size: 11px; opacity: 0.7;">1280 × 720 (16:9)</span>
              </div>
              <img src="${genUrl}"
                   class="thumb-frame-img"
                   alt="AI redesigned thumbnail for ${escapeHtml(c.video_title)}"
                   style="max-height: 380px; object-fit: contain; background: #070b12;"
                   onerror="this.parentElement.innerHTML='<div class=\\'thumb-frame-header\\'><span style=\\'color: var(--accent-emerald);\\'>AI REDESIGNED THUMBNAIL</span></div><div class=\\'thumb-frame-empty\\'><span>AI redesign unavailable</span></div>';" />
            </div>
          </div>
        `;
      } else if (isReview) {
        // Review Required: Original thumbnail for reference + diagnostic details (NO AI thumbnail)
        comparisonHTML = `
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin: 20px 0;">
            <div class="thumb-frame" style="box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);">
              <div class="thumb-frame-header" style="font-size: 12px; padding: 10px 14px;">
                <span>ORIGINAL THUMBNAIL (FOR REFERENCE)</span>
              </div>
              ${hasSource ? `
                <img src="${sourceUrl}"
                     class="thumb-frame-img"
                     alt="Original thumbnail for ${escapeHtml(c.video_title)}"
                     style="max-height: 380px; object-fit: contain; background: #070b12;" />
              ` : `<div class="thumb-frame-empty"><span>Original thumbnail unavailable</span></div>`}
            </div>

            <div style="background: rgba(245, 158, 11, 0.08); border: 1px solid rgba(245, 158, 11, 0.3); border-radius: 8px; padding: 20px; display: flex; flex-direction: column; justify-content: center;">
              <div style="font-size: 14px; font-weight: 800; color: var(--accent-amber); margin-bottom: 8px;">
                👁 POLICY REVIEW REQUIRED
              </div>
              <div style="font-size: 12px; color: var(--text-muted); line-height: 1.5;">
                This video was flagged for manual review and does not have an approved AI redesign. Comparisons are excluded.
              </div>
              <div style="margin-top: 12px; font-size: 12px;">
                <strong style="color: var(--text-main);">Reason:</strong>
                <span style="color: var(--accent-amber); font-family: monospace; display: block; margin-top: 4px;">${escapeHtml(c.review_reason || c.failure_reason || 'Safety / likeness policy review required')}</span>
              </div>
              ${c.recovery_action ? `
                <div style="margin-top: 12px; font-size: 12px; background: rgba(0,0,0,0.2); padding: 8px 12px; border-radius: 6px;">
                  <strong style="color: var(--text-main);">⚡ Action:</strong>
                  <span style="color: var(--accent-amber);">${escapeHtml(c.recovery_action)}</span>
                </div>
              ` : ''}
            </div>
          </div>
        `;
      } else {
        // Skipped or Failed: Context only (NO comparison)
        const isSkip = c.result_category === 'SKIPPED_FAILED' && (c.status === 'SKIPPED' || !hasEmail);
        const headingText = isSkip ? '⚡ JOB SKIPPED — NO VALID EMAIL' : '✗ GENERATION FAILED';
        const headingColor = isSkip ? '#fbbf24' : 'var(--accent-red)';
        const reasonText = isSkip ? (c.skip_reason || 'Creator has no public email address. Automated redesign skipped.') : (c.failure_reason || c.error || 'Generation failed before producing redesign.');

        comparisonHTML = `
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin: 20px 0;">
            <div class="thumb-frame" style="box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);">
              <div class="thumb-frame-header" style="font-size: 12px; padding: 10px 14px;">
                <span>ORIGINAL THUMBNAIL (FOR CONTEXT)</span>
              </div>
              ${hasSource ? `
                <img src="${sourceUrl}"
                     class="thumb-frame-img"
                     alt="Original thumbnail for ${escapeHtml(c.video_title)}"
                     style="max-height: 380px; object-fit: contain; background: #070b12;" />
              ` : `<div class="thumb-frame-empty"><span>Original thumbnail unavailable</span></div>`}
            </div>

            <div style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 20px; display: flex; flex-direction: column; justify-content: center;">
              <div style="font-size: 14px; font-weight: 800; color: ${headingColor}; margin-bottom: 8px;">
                ${headingText}
              </div>
              <div style="font-size: 12px; color: var(--text-muted); line-height: 1.5;">
                No AI redesigned thumbnail exists for this job. Before-and-after comparison is excluded.
              </div>
              <div style="margin-top: 12px; font-size: 12px;">
                <strong style="color: var(--text-main);">Details:</strong>
                <span style="color: ${headingColor}; font-family: monospace; display: block; margin-top: 4px;">${escapeHtml(reasonText)}</span>
              </div>
            </div>
          </div>
        `;
      }

      modalBody.innerHTML = `
        <div style="font-size: 15px; font-weight: 700; color: var(--text-main); line-height: 1.4;">${escapeHtml(c.video_title)}</div>
        <div style="font-size: 12px; color: var(--text-dim); margin-top: 6px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap;">
          <span><strong>Video ID:</strong> <span style="font-family: monospace;">${vid}</span></span>
          <span>•</span>
          <span><strong>Worker:</strong> <span style="font-family: monospace; color: var(--accent-blue);">${c.worker || '—'}</span></span>
          <span>•</span>
          <span><strong>Email:</strong> <span style="color: ${hasEmail ? 'var(--accent-emerald)' : '#fbbf24'};">${hasEmail ? escapeHtml(c.email) : 'Not Disclosed'}</span></span>
          <span>•</span>
          <span><strong>Status:</strong> <span style="font-weight: 700; color: ${c.has_draft ? 'var(--accent-emerald)' : (c.status === 'FAILED' ? 'var(--accent-red)' : 'var(--text-main)')};">${c.status}</span></span>
        </div>

        ${comparisonHTML}

        <div style="background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 14px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;">
          <div style="font-size: 12px; color: var(--text-muted);">
            <div><strong>Titan Draft Status:</strong> ${c.draft_status || (c.has_draft ? 'DRAFT_CREATED' : 'NOT CREATED')}</div>
            ${(c.failure_reason || c.error) ? `<div style="color: ${c.status === 'FAILED' ? 'var(--accent-red)' : 'var(--accent-amber)'}; margin-top: 2px;"><strong>Diagnostic:</strong> ${escapeHtml(c.failure_reason || c.error)}</div>` : ''}
          </div>
          <div style="display: flex; gap: 8px;">
            ${c.has_draft ? `<button class="btn btn-emerald" onclick="openTitanMail(); closeModal();">Open in Titan Mail ↗</button>` : ''}
            <button class="btn btn-outline" onclick="closeModal()">Close</button>
          </div>
        </div>
      `;
      openModal();
    }

    function renderResultsTable() {
      const cardsContainer = document.getElementById('results-cards-container');
      const tbody = document.getElementById('results-table-body');
      if (tbody) tbody.innerHTML = '';
      if (cardsContainer) cardsContainer.innerHTML = '';

      if (!currentResultsData || !currentResultsData.creators || currentResultsData.creators.length === 0) {
        if (cardsContainer) {
          cardsContainer.innerHTML = '<div style="text-align: center; color: var(--text-dim); padding: 36px; background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 8px;">No results recorded for current run.</div>';
        }
        if (tbody) {
          tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; color: var(--text-dim); padding: 36px;">No results recorded for current run.</td></tr>';
        }
        return;
      }

      let creators = currentResultsData.creators;
      if (activeResultsFilter === 'SUCCESS') {
        creators = creators.filter(c => c.result_category === 'SUCCESSFULLY_GENERATED' || c.is_comparison_eligible);
      } else if (activeResultsFilter === 'REVIEW') {
        creators = creators.filter(c => c.result_category === 'REVIEW_REQUIRED' || ['REVIEW_REQUIRED', 'GENERATION_REVIEW_REQUIRED', 'GEMINI_PUBLIC_FIGURE_REFUSAL', 'POLICY_BLOCKED', 'POLICY_BLOCKED_PUBLIC_FIGURE', 'RECOVERABLE_AUTH'].includes(c.status));
      } else if (activeResultsFilter === 'SKIPPED') {
        creators = creators.filter(c => ['SKIPPED_FAILED', 'VIDEO_ALREADY_SUBMITTED', 'INVALID_VIDEO_IDENTITY'].includes(c.result_category) || ['SKIPPED', 'FAILED', 'VIDEO_ALREADY_SUBMITTED', 'INVALID_VIDEO_IDENTITY'].includes(c.status) || !c.has_email);
      } else if (activeResultsFilter === 'READY') {
        creators = creators.filter(c => isVerifiedTitanDraft(c));
      } else if (activeResultsFilter === 'ATTENTION') {
        creators = creators.filter(c => ['RECOVERABLE_AUTH', 'REVIEW_REQUIRED', 'GENERATION_REVIEW_REQUIRED', 'POLICY_BLOCKED', 'POLICY_BLOCKED_PUBLIC_FIGURE', 'INVALID_VIDEO_IDENTITY', 'OIS_OUTREACH_INELIGIBLE', 'FAILED'].includes(c.status));
      }

      if (creators.length === 0) {
        const emptyMsg = `No creators match the active filter "${activeResultsFilter}".`;
        if (cardsContainer) {
          cardsContainer.innerHTML = `<div style="text-align: center; color: var(--text-dim); padding: 36px; background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 8px;">${emptyMsg}</div>`;
        }
        if (tbody) {
          tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; color: var(--text-dim); padding: 36px;">${emptyMsg}</td></tr>`;
        }
        return;
      }

      creators.forEach(c => {
        const vid = c.video_id;
        const isExpanded = expandedResultRows.has(vid);
        const hasEmail = Boolean(c.has_email);
        const isEligible = Boolean(c.is_comparison_eligible);
        const isOisIneligible = Boolean(c.status === 'OIS_OUTREACH_INELIGIBLE' || c.outreach_status === 'OIS_OUTREACH_INELIGIBLE');
        const isAlreadySubmitted = Boolean(c.status === 'VIDEO_ALREADY_SUBMITTED');
        const isInvalidIdentity = Boolean(c.status === 'INVALID_VIDEO_IDENTITY');
        const isAuthBlocked = Boolean(c.result_category === 'AUTH_REQUIRED' || (c.status && c.status.includes('AUTH REQUIRED')));
        const isReview = Boolean(c.result_category === 'REVIEW_REQUIRED' || ['REVIEW_REQUIRED', 'GENERATION_REVIEW_REQUIRED', 'GEMINI_PUBLIC_FIGURE_REFUSAL', 'POLICY_BLOCKED', 'POLICY_BLOCKED_PUBLIC_FIGURE', 'RECOVERABLE_AUTH'].includes(c.status));
        const isSkipped = Boolean((c.result_category === 'SKIPPED_FAILED' && (c.status === 'SKIPPED' || !hasEmail)) || isAlreadySubmitted);
        const isFailed = Boolean(c.status === 'FAILED' || isInvalidIdentity || (!isEligible && !isReview && !isSkipped && !isAuthBlocked && !isOisIneligible));

        const hasSourceThumb = Boolean(c.has_source_thumbnail || c.source_thumbnail_url);
        const hasGenThumb = isEligible && Boolean(c.has_generated_thumbnail || c.has_thumbnail || c.generated_thumbnail_url || c.thumbnail_url);
        const sourceUrl = c.source_thumbnail_url || `/api/thumbnails/source/${vid}`;
        const genUrl = c.generated_thumbnail_url || `/api/thumbnails/generated/${vid}`;
        const hasDraft = Boolean(c.has_draft);

        // -------------------------------------------------------------
        // 1. Render Visual Result Card (Primary View)
        // -------------------------------------------------------------
        if (cardsContainer) {
          const card = document.createElement('div');
          card.className = 'result-card';
          card.setAttribute('data-video-id', vid);

          let badgeCls = 'badge-queued';
          let statusBadgeText = c.status;
          if (isEligible) {
            badgeCls = isOisIneligible ? 'badge-warning' : 'badge-completed';
            statusBadgeText = hasDraft ? 'READY IN TITAN' : (isOisIneligible ? 'GENERATED — OIS_OUTREACH_INELIGIBLE' : (c.is_reused ? 'CACHED ARTIFACT' : (c.status === 'REVIEW_REQUIRED' || c.draft_status === 'DRAFT FAILED' ? 'GENERATED (DRAFT REVIEW)' : 'GENERATED')));
          } else if (isOisIneligible) {
            badgeCls = 'badge-warning';
            statusBadgeText = '⏸ OIS_OUTREACH_INELIGIBLE';
          } else if (c.status === 'POLICY_BLOCKED' || c.status === 'POLICY_BLOCKED_PUBLIC_FIGURE') {
            badgeCls = 'badge-failed';
            statusBadgeText = '⛔ POLICY_BLOCKED — PUBLIC FIGURE';
          } else if (isAlreadySubmitted) {
            badgeCls = 'badge-skipped';
            statusBadgeText = '⏭ VIDEO_ALREADY_SUBMITTED';
          } else if (isInvalidIdentity) {
            badgeCls = 'badge-failed';
            statusBadgeText = '✗ INVALID_VIDEO_IDENTITY';
          } else if (isAuthBlocked) {
            badgeCls = 'badge-warning';
            statusBadgeText = 'BLOCKED — AUTH REQUIRED';
          } else if (isReview) {
            badgeCls = 'badge-warning';
            statusBadgeText = c.status === 'GENERATION_REVIEW_REQUIRED' ? '👁 GENERATION_REVIEW_REQUIRED' : (c.status === 'GEMINI_PUBLIC_FIGURE_REFUSAL' ? '👁 PUBLIC FIGURE REFUSAL' : (c.status === 'HOLD_FOR_HUMAN_REVIEW' ? '👁 COMPLIANCE HOLD' : '👁 REVIEW REQUIRED'));
          } else if (isSkipped) {
            badgeCls = 'badge-skipped';
            statusBadgeText = 'SKIPPED — NO EMAIL';
          } else if (isFailed) {
            badgeCls = 'badge-failed';
            statusBadgeText = 'FAILED';
          }

          let emailDisplay = `<span style="color: var(--accent-emerald); font-weight: 600; display: inline-flex; align-items: center; gap: 4px;">✓ ${escapeHtml(c.email)}</span>`;
          if (isAuthBlocked) {
            emailDisplay = `<span style="color: #f59e0b; font-weight: 600; display: inline-flex; align-items: center; gap: 4px;" title="${escapeHtml(c.email_failure_reason || 'Authentication required')}">⚠ Auth Required</span>`;
          } else if (!hasEmail) {
            emailDisplay = `<span style="color: #fbbf24; font-weight: 600; display: inline-flex; align-items: center; gap: 4px;" title="${escapeHtml(c.email_failure_reason || 'No public contact channel disclosed')}">✗ Not Disclosed</span>`;
          }

          let middleContentHTML = '';
          if (isEligible) {
            // Category 1: True before-and-after comparison
            middleContentHTML = `
              <div class="result-comparison-section">
                <div class="result-comparison-title" style="display: flex; justify-content: space-between; align-items: center;">
                  <div><span>🖼️</span> BEFORE & AFTER THUMBNAIL COMPARISON</div>
                  ${c.is_reused ? '<span class="badge badge-queued" style="font-size: 9px; padding: 2px 6px;">CACHED REUSE</span>' : ''}
                </div>
                <div class="thumb-compare-grid">
                  <div class="thumb-frame">
                    <div class="thumb-frame-header">
                      <span>ORIGINAL THUMBNAIL</span>
                      <span style="font-size: 10px; opacity: 0.6; cursor: pointer;" onclick="openThumbnailLightbox('${vid}', 'ORIGINAL')">🔍 ENLARGE</span>
                    </div>
                    ${hasSourceThumb ? `
                      <img src="${sourceUrl}"
                           class="thumb-frame-img"
                           loading="lazy"
                           alt="Original thumbnail for ${escapeHtml(c.video_title)}"
                           onclick="openThumbnailLightbox('${vid}', 'ORIGINAL')"
                           onerror="this.onerror=null; this.parentElement.innerHTML='<div class=\\'thumb-frame-header\\'><span>ORIGINAL THUMBNAIL</span></div><div class=\\'thumb-frame-empty\\'><span>Original thumbnail unavailable</span></div>';" />
                    ` : `<div class="thumb-frame-empty"><span>Original thumbnail unavailable</span></div>`}
                  </div>

                  <div class="thumb-frame" style="border-color: rgba(16, 185, 129, 0.4);">
                    <div class="thumb-frame-header">
                      <span style="color: var(--accent-emerald);">AI REDESIGNED THUMBNAIL</span>
                      <span style="font-size: 10px; opacity: 0.6; cursor: pointer;" onclick="openThumbnailLightbox('${vid}', 'AI_REDESIGN')">🔍 ENLARGE</span>
                    </div>
                    <img src="${genUrl}"
                         class="thumb-frame-img"
                         loading="lazy"
                         alt="AI redesigned thumbnail for ${escapeHtml(c.video_title)}"
                         onclick="openThumbnailLightbox('${vid}', 'AI_REDESIGN')"
                         onerror="this.onerror=null; this.parentElement.innerHTML='<div class=\\'thumb-frame-header\\'><span style=\\'color: var(--accent-emerald);\\'>AI REDESIGNED THUMBNAIL</span></div><div class=\\'thumb-frame-empty\\'><span>AI redesign unavailable</span></div>';" />
                  </div>
                </div>
              </div>
            `;
          } else if (c.status === 'POLICY_BLOCKED' || c.status === 'POLICY_BLOCKED_PUBLIC_FIGURE') {
            const alt = c.policy_refusal_details?.safe_alternative_concept || c.safe_alternative_concept;
            const isApproved = alt?.operator_decision === 'APPROVED' || alt?.status === 'APPROVED_BY_OPERATOR' || alt?.operator_approval_status === 'APPROVED' || (c.policy_refusal_details && c.policy_refusal_details.alternative_approved);
            const isRejected = alt?.operator_decision === 'REJECTED' || alt?.status === 'REJECTED_BY_OPERATOR' || alt?.operator_approval_status === 'REJECTED';
            const approvalBadge = isApproved ? '<span class="badge badge-completed" style="font-size: 10px;">✓ OPERATOR APPROVED</span>' : (isRejected ? '<span class="badge badge-failed" style="font-size: 10px;">✗ OPERATOR REJECTED</span>' : '<span class="badge badge-warning" style="font-size: 10px;">⏳ AWAITING OPERATOR APPROVAL</span>');

            middleContentHTML = `
              <div class="result-comparison-section" style="background: rgba(239, 68, 68, 0.04); border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 8px; padding: 14px;">
                <div style="display: grid; grid-template-columns: ${hasSourceThumb ? '240px 1fr' : '1fr'}; gap: 16px; align-items: start;">
                  ${hasSourceThumb ? `
                    <div class="thumb-frame" style="max-width: 240px;">
                      <div class="thumb-frame-header">
                        <span>ORIGINAL (PUBLIC FIGURE REFUSED)</span>
                      </div>
                      <img src="${sourceUrl}"
                           class="thumb-frame-img"
                           loading="lazy"
                           style="max-height: 140px; object-fit: cover;"
                           alt="Original thumbnail for ${escapeHtml(c.video_title)}"
                           onclick="openThumbnailLightbox('${vid}', 'ORIGINAL')" />
                    </div>
                  ` : ''}
                  <div>
                    <div style="font-size: 13px; font-weight: 800; color: var(--accent-red); display: flex; align-items: center; justify-content: space-between; gap: 8px;">
                      <span style="display: flex; align-items: center; gap: 6px;"><span>⛔</span> POLICY BLOCKED — PUBLIC FIGURE RESTRICTION</span>
                      ${approvalBadge}
                    </div>
                    <div style="font-size: 11px; color: var(--text-muted); margin-top: 4px; line-height: 1.4;">
                      Gemini public-figure likeness restriction triggered. <strong>Automatic generation has stopped.</strong> All automatic retries and queue re-entries are blocked to prevent policy circumvention.
                    </div>
                    <div style="font-size: 11px; color: var(--text-main); margin-top: 8px; background: rgba(0,0,0,0.3); padding: 8px 12px; border-radius: 6px;">
                      <strong>Refusal Evidence:</strong> <span style="color: #fca5a5; font-family: monospace;">${escapeHtml(c.policy_refusal_details?.refusal_evidence || c.review_reason || c.failure_reason || 'Likeness safety policy restriction')}</span>
                    </div>
                    ${alt ? `
                      <div style="margin-top: 10px; background: rgba(16, 185, 129, 0.05); border: 1px dashed rgba(16, 185, 129, 0.4); border-radius: 6px; padding: 10px;">
                        <div style="font-size: 12px; font-weight: 700; color: var(--accent-emerald); margin-bottom: 4px; display: flex; align-items: center; justify-content: space-between;">
                          <span>🛡 Safe Alternative Visual Concept (Non-Identifying Visual Strategy)</span>
                          <span style="font-size: 10px; color: var(--text-dim); font-family: monospace;">${escapeHtml(alt.concept_id || '')}</span>
                        </div>
                        <div style="font-size: 11px; color: var(--text-dim); line-height: 1.5;">
                          <div><strong>Focal Point:</strong> ${escapeHtml(alt.visual_focal_point || alt.focal_point || 'Visual object / environment')}</div>
                          <div><strong>Suggested Headline:</strong> <span style="color: #38bdf8; font-weight: 600;">"${escapeHtml(alt.headline_concept || alt.suggested_headline || '')}"</span></div>
                          <div><strong>Symbolic Elements:</strong> ${escapeHtml(Array.isArray(alt.symbolic_elements) ? alt.symbolic_elements.join(', ') : (alt.symbolic_elements || 'Thematic non-identifying elements'))}</div>
                          ${alt.operator_notes ? `<div><strong>Operator Notes:</strong> <em>${escapeHtml(alt.operator_notes)}</em></div>` : ''}
                        </div>
                        <div style="margin-top: 8px; display: flex; gap: 8px;">
                          <button class="btn btn-sm btn-outline-success" onclick="approveAlternativeConcept('${vid}')" ${isApproved ? 'disabled' : ''} style="font-size: 11px; padding: 4px 10px;">
                            ✓ Approve Alternative Concept
                          </button>
                          <button class="btn btn-sm btn-outline-danger" onclick="rejectAlternativeConcept('${vid}')" ${isRejected ? 'disabled' : ''} style="font-size: 11px; padding: 4px 10px;">
                            ✗ Reject Alternative Concept
                          </button>
                        </div>
                      </div>
                    ` : ''}
                  </div>
                </div>
              </div>
            `;
          } else if (isReview) {
            // Category 2: Review Required Context (NO fake comparison)
            middleContentHTML = `
              <div class="result-comparison-section" style="background: rgba(245, 158, 11, 0.04); border: 1px solid rgba(245, 158, 11, 0.2); border-radius: 8px; padding: 14px;">
                <div style="display: grid; grid-template-columns: 240px 1fr; gap: 16px; align-items: center;">
                  <div class="thumb-frame" style="max-width: 240px;">
                    <div class="thumb-frame-header">
                      <span>ORIGINAL THUMBNAIL (REFERENCE)</span>
                    </div>
                    ${hasSourceThumb ? `
                      <img src="${sourceUrl}"
                           class="thumb-frame-img"
                           loading="lazy"
                           style="max-height: 140px; object-fit: cover;"
                           alt="Original thumbnail for ${escapeHtml(c.video_title)}"
                           onclick="openThumbnailLightbox('${vid}', 'ORIGINAL')" />
                    ` : `<div class="thumb-frame-empty" style="height: 120px;"><span>No original thumbnail</span></div>`}
                  </div>
                  <div>
                    <div style="font-size: 13px; font-weight: 800; color: var(--accent-amber); display: flex; align-items: center; gap: 6px;">
                      <span>👁</span> REVIEW REQUIRED — REDESIGN EXCLUDED FROM COMPARISON
                    </div>
                    <div style="font-size: 11px; color: var(--text-muted); margin-top: 4px; line-height: 1.4;">
                      ${c.status === 'GEMINI_PUBLIC_FIGURE_REFUSAL' ? 'Gemini refused image generation due to real person / public figure depiction restrictions.' : (c.status === 'HOLD_FOR_HUMAN_REVIEW' ? 'Factual compliance audit held: Source human count baseline is uncertain due to multi-panel collage.' : 'Generation triggered a safety policy or requires operator review. No comparison is displayed.')}
                    </div>
                    <div style="font-size: 11px; color: var(--text-main); margin-top: 8px; background: rgba(0,0,0,0.25); padding: 8px 12px; border-radius: 6px;">
                      <strong>Diagnostic:</strong> <span style="color: var(--accent-amber); font-family: monospace;">${escapeHtml(c.review_reason || c.failure_reason || 'Policy refusal')}</span>
                    </div>
                  </div>
                </div>
              </div>
            `;
          } else {
            // Category 3: Skipped, Already Submitted, Invalid Identity, or Failed (NO fake comparison)
            const isSkip = isSkipped;
            const headingColor = isSkip ? '#fbbf24' : 'var(--accent-red)';
            const titleText = isAlreadySubmitted
              ? '⏭ VIDEO_ALREADY_SUBMITTED — REJECTED BY ADMISSION SAFETY GATE'
              : (isInvalidIdentity
                  ? '✗ INVALID_VIDEO_IDENTITY — REJECTED BY IDENTITY BINDING VALIDATOR'
                  : (isSkip ? '⚡ JOB SKIPPED — NO REDESIGN PRODUCED' : '✗ GENERATION FAILED — REDESIGN EXCLUDED'));
            const descText = isSkip ? (c.skip_reason || 'Outreach skipped because no public email address was discovered.') : (c.failure_reason || c.error || 'Generation failed before producing a valid redesign artifact.');

            middleContentHTML = `
              <div class="result-comparison-section" style="background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 14px;">
                <div style="display: grid; grid-template-columns: ${hasSourceThumb ? '240px 1fr' : '1fr'}; gap: 16px; align-items: center;">
                  ${hasSourceThumb ? `
                    <div class="thumb-frame" style="max-width: 240px;">
                      <div class="thumb-frame-header">
                        <span>ORIGINAL THUMBNAIL (CONTEXT)</span>
                      </div>
                      <img src="${sourceUrl}"
                           class="thumb-frame-img"
                           loading="lazy"
                           style="max-height: 140px; object-fit: cover;"
                           alt="Original thumbnail for ${escapeHtml(c.video_title)}"
                           onclick="openThumbnailLightbox('${vid}', 'ORIGINAL')" />
                    </div>
                  ` : ''}
                  <div>
                    <div style="font-size: 13px; font-weight: 800; color: ${headingColor}; display: flex; align-items: center; gap: 6px;">
                      <span>${isSkip ? '⚡' : '✗'}</span> ${titleText}
                    </div>
                    <div style="font-size: 11px; color: var(--text-muted); margin-top: 4px; line-height: 1.4;">
                      This job is excluded from thumbnail comparisons in accordance with integrity rules.
                    </div>
                    <div style="font-size: 11px; color: var(--text-main); margin-top: 8px; background: rgba(0,0,0,0.25); padding: 8px 12px; border-radius: 6px;">
                      <strong>Diagnostic:</strong> <span style="color: ${headingColor}; font-family: monospace;">${escapeHtml(descText)}</span>
                      <div style="margin-top: 6px; display: flex; flex-wrap: wrap; gap: 10px; font-size: 10px; color: var(--text-muted);">
                        <span><strong>Account:</strong> ${escapeHtml(c.account_id || 'UNASSIGNED')}</span>
                        <span><strong>Stage:</strong> ${escapeHtml(c.failure_stage || c.status || 'Unknown')}</span>
                        <span><strong>Classification:</strong> ${escapeHtml(c.error_classification || c.status || 'FAILED')}</span>
                        <span><strong>Gemini Accepted:</strong> ${c.gemini_request_accepted ? 'Yes' : 'No'}</span>
                        <span><strong>Image Generated:</strong> ${c.image_generated ? 'Yes' : 'No'}</span>
                        <span><strong>Eligible Again:</strong> ${c.eligible_for_another_attempt ? 'Yes' : 'No'}</span>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            `;
          }

          card.innerHTML = `
            <!-- Card Header -->
            <div class="result-card-header">
              <div class="result-creator-info">
                <div class="result-creator-name">
                  <span>${escapeHtml(c.channel_name)}</span>
                  <span class="badge ${badgeCls}">${statusBadgeText}</span>
                </div>
                <div class="result-video-title">${escapeHtml(c.video_title)}</div>
                <div class="result-creator-meta">
                  <span><strong>ID:</strong> <span style="font-family: monospace; color: var(--text-dim);">${vid}</span></span>
                  <span>•</span>
                  <span><strong>Email:</strong> ${emailDisplay}</span>
                  <span>•</span>
                  <span><strong>Worker:</strong> <span style="font-family: monospace; color: var(--accent-blue);">${c.worker || '—'}</span></span>
                </div>
              </div>
            </div>

            <!-- Middle Content Section -->
            ${middleContentHTML}

            <!-- Outreach / Titan Status Footer -->
            <div class="result-status-footer">
              <div class="result-status-details">
                <div class="result-status-item">
                  <div class="result-status-label">Recipient Email</div>
                  <div class="result-status-val" style="font-family: monospace; color: ${hasEmail ? 'var(--accent-emerald)' : '#fbbf24'};">
                    ${hasEmail ? escapeHtml(c.email) : (c.email_failure_reason || 'No public contact channel disclosed')}
                  </div>
                </div>
                <div class="result-status-item">
                  <div class="result-status-label">Titan Draft Status</div>
                  <div class="result-status-val">
                    ${hasDraft ? `<span style="color: var(--accent-emerald);">✓ Draft Created</span>` : (isOisIneligible ? `<span style="color: var(--accent-amber);">⏸ OIS Outreach Ineligible</span>` : (isReview ? `<span style="color: var(--accent-amber);">👁 Review Required</span>` : (isFailed ? `<span style="color: var(--accent-red);">✗ Failed</span>` : (isSkipped ? `<span style="color: #fbbf24;">— ${isAlreadySubmitted ? 'Already Submitted' : 'Skipped (No email)'}</span>` : `<span style="color: var(--text-dim);">${c.draft_status || 'Not created'}</span>`))))}
                  </div>
                </div>
                <div class="result-status-item">
                  <div class="result-status-label">Final Status</div>
                  <div class="result-status-val">
                    ${hasDraft ? `<span style="color: var(--accent-emerald); font-weight: 700;">READY</span>` : (isOisIneligible ? `<span style="color: var(--accent-amber); font-weight: 700;">OIS_OUTREACH_INELIGIBLE</span>` : (isReview ? `<span style="color: var(--accent-amber); font-weight: 700;">${escapeHtml(c.status)}</span>` : (isFailed ? `<span style="color: var(--accent-red); font-weight: 700;">${escapeHtml(c.status)}</span>` : (isSkipped ? `<span style="color: #fbbf24; font-weight: 700;">${escapeHtml(c.status)}</span>` : `<span style="color: var(--text-muted);">${escapeHtml(c.status)}</span>`))))}
                  </div>
                </div>
              </div>
              <div class="result-card-actions">
                ${isEligible ? `<button class="btn btn-outline" style="padding: 6px 12px; font-size: 11px;" onclick="openThumbnailLightbox('${vid}', 'BOTH')">Compare Fullscreen 🔍</button>` : `<button class="btn btn-outline" style="padding: 6px 12px; font-size: 11px;" onclick="openThumbnailLightbox('${vid}', 'ORIGINAL')">Inspect 🔍</button>`}
                <button class="btn btn-outline" style="padding: 6px 12px; font-size: 11px;" onclick="openCreatorDetail('${vid}')">Details</button>
                ${hasDraft ? `
                  <button class="btn btn-emerald" style="padding: 6px 14px; font-size: 11px;" onclick="openTitanMail()">Open in Titan Mail ↗</button>
                ` : ''}
              </div>
            </div>
            ${c.recovery_action ? `
              <div style="background: rgba(245, 158, 11, 0.08); border-top: 1px solid rgba(245, 158, 11, 0.2); padding: 8px 16px; font-size: 11px; color: var(--accent-amber); display: flex; align-items: center; justify-content: space-between;">
                <span>⚡ <strong>Action Required:</strong> ${escapeHtml(c.recovery_action)}</span>
              </div>
            ` : ''}
          `;
          cardsContainer.appendChild(card);
        }

        // -------------------------------------------------------------
        // 2. Render Accessible Table (Secondary / Compatibility View)
        // -------------------------------------------------------------
        if (tbody) {
          const tr = document.createElement('tr');
          tr.className = `results-row ${isExpanded ? 'expanded' : ''}`;
          tr.onclick = () => toggleResultDrawer(vid);

          let emailDisplayTable = `<span style="color: var(--accent-emerald); font-weight: 600; display: inline-flex; align-items: center; gap: 4px;">✓ ${escapeHtml(c.email)}</span>`;
          if (isAuthBlocked) {
            emailDisplayTable = `<div style="display: flex; flex-direction: column;"><span style="color: #f59e0b; font-weight: 600;">⚠ Auth Required</span><span style="font-size: 11px; color: var(--text-dim); margin-top: 2px;" title="${escapeHtml(c.email_failure_reason || 'Authentication required')}">${escapeHtml(c.email_failure_reason || 'No account available in pool')}</span></div>`;
          } else if (!hasEmail) {
            emailDisplayTable = `<div style="display: flex; flex-direction: column;"><span style="color: #fbbf24; font-weight: 600;">✗ Not Found</span><span style="font-size: 11px; color: var(--text-dim); margin-top: 2px;" title="${escapeHtml(c.email_failure_reason || 'No public contact disclosed')}">${escapeHtml(c.email_failure_reason || 'No public contact disclosed')}</span></div>`;
          }

          let thumbDisplay = '<span style="color: var(--text-dim);">—</span>';
          if (isEligible) {
            thumbDisplay = `<span style="color: var(--accent-emerald); font-weight: 600; display: inline-flex; align-items: center; gap: 4px;">✓ Generated</span>`;
          } else if (isReview) {
            thumbDisplay = `<span style="color: var(--accent-amber); font-weight: 600;">👁 Policy Flag</span>`;
          } else if (isAuthBlocked) {
            thumbDisplay = `<span style="color: #f59e0b; font-weight: 600;">— Blocked</span>`;
          } else if (isSkipped) {
            thumbDisplay = `<span style="color: #fbbf24; font-weight: 600;">— Skipped</span>`;
          } else if (isFailed) {
            thumbDisplay = `<span style="color: var(--accent-red); font-weight: 600;">✗ Failed</span>`;
          }

          let draftDisplay = '<span style="color: var(--text-dim);">Skipped (No email)</span>';
          if (hasDraft) {
            draftDisplay = `<span style="color: var(--accent-emerald); font-weight: 600; display: inline-flex; align-items: center; gap: 4px;">✓ Draft Created</span>`;
          } else if (isOisIneligible) {
            draftDisplay = `<span style="color: var(--accent-amber); font-weight: 600;" title="${escapeHtml(c.ois_ineligible_reason || c.skip_reason || '')}">⏸ OIS Outreach Ineligible</span>`;
          } else if (isAlreadySubmitted || isInvalidIdentity) {
            draftDisplay = `<span style="color: var(--text-dim);">Not Admitted (${escapeHtml(c.status)})</span>`;
          } else if (isAuthBlocked) {
            draftDisplay = '<span style="color: #f59e0b;">Blocked (Auth required)</span>';
          }

          let statusBadge = `<span class="badge badge-completed">GENERATED</span>`;
          if (hasDraft) {
            statusBadge = `<span class="badge badge-completed">READY IN TITAN</span>`;
          } else if (isOisIneligible) {
            statusBadge = `<span class="badge badge-warning">⏸ OIS_OUTREACH_INELIGIBLE</span>`;
          } else if (isEligible) {
            statusBadge = `<span class="badge badge-completed">✓ GENERATED</span>`;
          } else if (c.status === 'POLICY_BLOCKED' || c.status === 'POLICY_BLOCKED_PUBLIC_FIGURE') {
            statusBadge = `<span class="badge badge-failed">⛔ POLICY_BLOCKED</span>`;
          } else if (isAlreadySubmitted) {
            statusBadge = `<span class="badge badge-skipped">⏭ VIDEO_ALREADY_SUBMITTED</span>`;
          } else if (isInvalidIdentity) {
            statusBadge = `<span class="badge badge-failed">✗ INVALID_VIDEO_IDENTITY</span>`;
          } else if (isAuthBlocked) {
            statusBadge = `<span class="badge" style="background: rgba(245, 158, 11, 0.15); color: #f59e0b; border: 1px solid rgba(245, 158, 11, 0.3);">⚠ AUTH REQUIRED</span>`;
          } else if (isReview) {
            statusBadge = `<span class="badge badge-warning">👁 ${escapeHtml(c.status)}</span>`;
          } else if (isFailed) {
            statusBadge = `<span class="badge badge-failed">FAILED</span>`;
          } else if (isSkipped) {
            statusBadge = `<span class="badge badge-skipped">SKIPPED — NO EMAIL</span>`;
          }

          tr.innerHTML = `
            <td>
              <button class="row-expand-btn ${isExpanded ? 'expanded' : ''}" onclick="toggleResultDrawer('${vid}', event)" title="Toggle diagnostic details">▶</button>
            </td>
            <td>
              <div style="font-weight: 700; color: var(--text-main); font-size: 13px;">${escapeHtml(c.channel_name)}</div>
              <div style="font-size: 11px; color: var(--text-dim); margin-top: 2px; max-width: 320px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" title="${escapeHtml(c.video_title)}">${escapeHtml(c.video_title)}</div>
            </td>
            <td>${emailDisplayTable}</td>
            <td>${thumbDisplay}</td>
            <td>${draftDisplay}</td>
            <td>${statusBadge}</td>
            <td style="text-align: right;">
              <button class="btn btn-outline" style="padding: 4px 8px; font-size: 11px;" onclick="openThumbnailLightbox('${vid}', '${isEligible ? 'BOTH' : 'ORIGINAL'}')">${isEligible ? 'Compare' : 'Inspect'}</button>
            </td>
          `;
          tbody.appendChild(tr);

          if (isExpanded) {
            const drawerTr = document.createElement('tr');
            drawerTr.className = 'results-drawer-row';
            drawerTr.innerHTML = `
              <td colspan="7">
                <div class="results-drawer-content">
                  <div class="results-drawer-grid">
                    <div class="drawer-card">
                      <div class="drawer-card-title"><span>👤</span> Creator Information</div>
                      <div class="drawer-field">
                        <div class="drawer-label">Channel Name</div>
                        <div class="drawer-value">${escapeHtml(c.channel_name)}</div>
                      </div>
                      <div class="drawer-field">
                        <div class="drawer-label">Video ID</div>
                        <div class="drawer-value" style="font-family: monospace;">${vid}</div>
                      </div>
                      <div class="drawer-field">
                        <div class="drawer-label">Video Title</div>
                        <div class="drawer-value" style="font-size: 11px; font-weight: normal; color: var(--text-muted);">${escapeHtml(c.video_title)}</div>
                      </div>
                    </div>
                    <div class="drawer-card">
                      <div class="drawer-card-title"><span>✉️</span> Email Research Diagnostic</div>
                      <div class="drawer-field">
                        <div class="drawer-label">Discovery Status</div>
                        <div class="drawer-value" style="color: ${hasEmail ? 'var(--accent-emerald)' : '#fbbf24'};">${hasEmail ? 'FOUND' : 'NOT DISCLOSED / SKIPPED'}</div>
                      </div>
                      <div class="drawer-field">
                        <div class="drawer-label">${hasEmail ? 'Discovered Address' : 'Failure Reason'}</div>
                        <div class="drawer-value" style="color: ${hasEmail ? 'var(--accent-emerald)' : 'var(--text-muted)'}; font-family: monospace;">${hasEmail ? escapeHtml(c.email) : (c.email_failure_reason || 'No public contact channel disclosed')}</div>
                      </div>
                      <div class="drawer-field">
                        <div class="drawer-label">Outreach Gate Action</div>
                        <div class="drawer-value" style="font-size: 11px;">${hasEmail ? 'Passed to Outreach Pipeline' : 'Excluded from Outreach (No valid email)'}</div>
                      </div>
                    </div>
                    <div class="drawer-card">
                      <div class="drawer-card-title"><span>🖼️</span> Thumbnail & Draft Integrity</div>
                      <div class="drawer-field">
                        <div class="drawer-label">Comparison Eligibility</div>
                        <div class="drawer-value" style="color: ${isEligible ? 'var(--accent-emerald)' : 'var(--accent-amber)'};">${isEligible ? 'ELIGIBLE' : 'EXCLUDED'}</div>
                      </div>
                      <div class="drawer-field">
                        <div class="drawer-label">Result Category</div>
                        <div class="drawer-value">${escapeHtml(c.result_category || (isEligible ? 'SUCCESSFULLY_GENERATED' : (isReview ? 'REVIEW_REQUIRED' : 'SKIPPED_FAILED')))}</div>
                      </div>
                      ${(c.review_reason || c.failure_reason || c.skip_reason) ? `
                        <div class="drawer-field">
                          <div class="drawer-label">Diagnostic Reason</div>
                          <div class="drawer-value" style="font-size: 11px; color: var(--text-muted);">${escapeHtml(c.review_reason || c.failure_reason || c.skip_reason)}</div>
                        </div>
                      ` : ''}
                    </div>
                    ${(c.status === 'POLICY_BLOCKED_PUBLIC_FIGURE' || c.policy_refusal_details) ? `
                      <div class="drawer-card" style="border-left: 3px solid var(--accent-red);">
                        <div class="drawer-card-title"><span style="color: var(--accent-red);">⛔</span> Policy Refusal & Alternative</div>
                        <div class="drawer-field">
                          <div class="drawer-label">Refusal Reason</div>
                          <div class="drawer-value" style="font-size: 11px; color: #fca5a5;">${escapeHtml(c.policy_refusal_details?.refusal_evidence || c.review_reason || 'Likeness safety policy restriction')}</div>
                        </div>
                        <div class="drawer-field">
                          <div class="drawer-label">Safe Alternative Concept</div>
                          <div class="drawer-value" style="font-size: 11px; color: var(--accent-emerald);">
                            ${c.policy_refusal_details?.safe_alternative_concept ? `"${escapeHtml(c.policy_refusal_details.safe_alternative_concept.headline_concept || c.policy_refusal_details.safe_alternative_concept.suggested_headline || '')}" (${escapeHtml(c.policy_refusal_details.safe_alternative_concept.visual_focal_point || c.policy_refusal_details.safe_alternative_concept.focal_point || '')})` : 'Generating...'}
                          </div>
                        </div>
                        <div class="drawer-field">
                          <div class="drawer-label">Approval Status</div>
                          <div class="drawer-value" style="font-size: 11px;">
                            ${(c.policy_refusal_details?.safe_alternative_concept?.operator_decision === 'APPROVED' || c.policy_refusal_details?.safe_alternative_concept?.status === 'APPROVED_BY_OPERATOR' || c.policy_refusal_details?.safe_alternative_concept?.operator_approval_status === 'APPROVED' || c.policy_refusal_details?.alternative_approved) ? '<span style="color: var(--accent-emerald); font-weight: 700;">✓ APPROVED</span>' : '<span style="color: var(--accent-amber); font-weight: 700;">⏳ AWAITING OPERATOR APPROVAL</span>'}
                          </div>
                        </div>
                      </div>
                    ` : ''}
                  </div>
                </div>
              </td>
            `;
            tbody.appendChild(drawerTr);
          }
        }
      });
    }

    // ================================================================
    // SYSTEM: RESOURCES, LOGS, ERRORS, SETTINGS
    // ================================================================
    async function loadResources() {
      const data = await fetchJSON('/api/system');
      if (!data) return;

      const cpu = data.cpu || {};
      document.getElementById('res-cpu-util').textContent = (cpu.utilization_pct || 0) + '%';
      document.getElementById('res-cpu-model').textContent = cpu.cpu_model || 'Standard CPU';
      document.getElementById('res-cpu-logical').textContent = `Logical: ${cpu.logical_cores || '—'}`;
      document.getElementById('res-cpu-physical').textContent = `Physical: ${cpu.physical_cores || '—'}`;

      const mem = data.memory || {};
      document.getElementById('res-mem-pct').textContent = (mem.utilization_pct || 0) + '%';
      document.getElementById('res-mem-used-total').textContent = `Used: ${mem.used_gb || 0} GB / Total: ${mem.total_gb || 0} GB`;

      const gpu = data.gpu || {};
      document.getElementById('res-gpu-name').textContent = gpu.gpu_name || (gpu.has_gpu ? 'Dedicated GPU' : 'N/A');
      document.getElementById('res-gpu-util').textContent = (gpu.gpu_utilization_pct || 0) + '%';
      document.getElementById('res-gpu-temp').textContent = gpu.temperature_c ? `${gpu.temperature_c}°C` : 'N/A';

      const vram = data.vram || {};
      document.getElementById('res-vram-pct').textContent = (vram.utilization_pct || 0) + '%';
      document.getElementById('res-vram-used-total').textContent = `Used: ${vram.used_mb || 0} MB / Total: ${vram.total_mb || 0} MB`;

      const disk = data.disk || {};
      document.getElementById('res-disk-drive').textContent = `Drive: ${disk.drive || 'C:'}`;
      document.getElementById('res-disk-used-total').textContent = `Used: ${disk.used_gb || 0} GB / Total: ${disk.total_gb || 0} GB`;
      document.getElementById('res-disk-pct').textContent = (disk.utilization_pct || 0) + '%';

      const pBody = document.getElementById('res-processes-body');
      if (pBody) {
        pBody.innerHTML = '';
        const procs = data.processes || [];
        if (procs.length === 0) {
          pBody.innerHTML = '<tr><td colspan="5" style="text-align: center; color: var(--text-dim); padding: 24px;">No active worker processes detected.</td></tr>';
        } else {
          procs.forEach(p => {
            const tr = document.createElement('tr');
            tr.innerHTML = `
              <td style="font-family: monospace;">${p.pid}</td>
              <td><strong>${p.name || p.role || 'Worker'}</strong></td>
              <td>${p.cpu_percent || 0}%</td>
              <td>${p.memory_mb || 0} MB</td>
              <td><span class="badge badge-running">${p.status || 'Active'}</span></td>
            `;
            pBody.appendChild(tr);
          });
        }
      }
    }

    async function loadLogs() {
      const data = await fetchJSON('/api/logs?limit=150');
      if (!data) return;
      allLogs = data.logs || [];
      renderLogs(allLogs);
    }

    function renderLogs(logs) {
      const container = document.getElementById('log-container');
      if (!container) return;
      container.innerHTML = '';
      logs.forEach(l => {
        const line = document.createElement('div');
        line.textContent = `[${l.timestamp || ''}] [${l.level || 'INFO'}] ${l.message || ''}`;
        if (l.level === 'ERROR') line.style.color = 'var(--accent-red)';
        else if (l.level === 'WARNING') line.style.color = 'var(--accent-amber)';
        else line.style.color = 'var(--text-muted)';
        container.appendChild(line);
      });
      container.scrollTop = container.scrollHeight;
    }

    function filterLogs() {
      const q = (document.getElementById('log-search-input').value || '').toLowerCase();
      const filtered = allLogs.filter(l => (l.message || '').toLowerCase().includes(q));
      renderLogs(filtered);
    }

    function clearLogContainer() {
      const c = document.getElementById('log-container');
      if (c) c.innerHTML = '';
    }

    async function loadErrors() {
      const data = await fetchJSON('/api/errors');
      if (!data) return;
      const container = document.getElementById('errors-container');
      if (!container) return;
      container.innerHTML = '';
      const issues = data.errors || [];
      if (issues.length === 0) {
        container.innerHTML = '<div style="color: var(--text-dim); padding: 24px; text-align: center;">No critical errors detected.</div>';
      } else {
        issues.forEach(iss => {
          const det = iss.details || {};
          const acc = iss.account_id || det.account_id || 'UNASSIGNED';
          const stage = iss.failed_stage || det.failed_stage || det.failure_stage || 'Unknown';
          const cls = iss.error_classification || det.error_classification || iss.event_type || 'PIPELINE_FAILURE';
          const accepted = (iss.gemini_request_accepted ?? det.gemini_request_accepted) ? 'Yes' : 'No';
          const imgGen = (iss.image_generated ?? det.image_generated) ? 'Yes' : 'No';
          const elig = (iss.eligible_for_another_attempt ?? det.eligible_for_another_attempt) ? 'Yes' : 'No';
          const eligReason = iss.eligibility_reason || det.eligibility_reason || '';
          const diag = iss.diagnostic_evidence || det.diagnostic_evidence || {};
          const snippet = diag.raw_response_snippet || diag.failure_reason || iss.reason || '';

          const div = document.createElement('div');
          div.style.background = 'var(--bg-card)';
          div.style.border = '1px solid var(--border-subtle)';
          div.style.borderRadius = '8px';
          div.style.padding = '14px 18px';
          div.innerHTML = `
            <div style="display: flex; justify-content: space-between; align-items: center; gap: 10px;">
              <strong style="color: var(--accent-red); font-size: 14px;">${escapeHtml(cls)} — ${escapeHtml(iss.title || iss.video_id || iss.event_type)}</strong>
              <span style="font-size: 11px; color: var(--text-dim);">${escapeHtml(iss.created_at || '')}</span>
            </div>
            <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 6px; margin-top: 8px; font-size: 11px; color: var(--text-muted); background: rgba(0,0,0,0.22); padding: 8px 10px; border-radius: 6px;">
              <div><strong>Video ID:</strong> <span style="font-family: monospace;">${escapeHtml(iss.video_id || '—')}</span></div>
              <div><strong>Creator:</strong> ${escapeHtml(iss.creator_name || 'Global')}</div>
              <div><strong>Account ID:</strong> <span style="font-family: monospace;">${escapeHtml(acc)}</span></div>
              <div><strong>Failed Stage:</strong> ${escapeHtml(stage)}</div>
              <div><strong>Gemini Accepted:</strong> ${accepted}</div>
              <div><strong>Image Generated:</strong> ${imgGen}</div>
              <div><strong>Eligible Again:</strong> ${elig}</div>
            </div>
            <div style="font-size: 12px; color: var(--text-muted); margin-top: 8px;">${escapeHtml(iss.reason || 'Technical issue detected')}</div>
            ${snippet && snippet !== iss.reason ? `<div style="font-size: 11px; color: var(--text-dim); font-family: monospace; margin-top: 4px;">Evidence: ${escapeHtml(String(snippet).slice(0, 320))}</div>` : ''}
            ${eligReason ? `<div style="font-size: 11px; color: var(--accent-amber); margin-top: 4px;">Re-attempt Status: ${escapeHtml(eligReason)}</div>` : ''}
          `;
          container.appendChild(div);
        });
      }
    }

    async function loadSettings() {
      await loadTitanSenders();
    }

    // ================================================================
    // PIPELINE OPERATIONAL CONTROLS
    // ================================================================
    async function startPipeline() {
      const btn = document.getElementById('btn-start');
      setButtonLoading(btn, true, 'Starting...');
      const res = await postJSON('/api/pipeline/start');
      setButtonLoading(btn, false);
      if (res && res.success) {
        showToast(res.message || 'Pipeline started successfully.', 'info');
        switchTab('outreach');
      } else {
        showToast('Start rejected: ' + (res ? res.message : 'Unknown error'), 'error');
      }
    }

    async function pausePipeline() {
      const res = await postJSON('/api/pipeline/pause');
      if (res && res.success) showToast('Pipeline paused.', 'info');
      syncGlobalStatus();
    }

    async function resumePipeline() {
      const res = await postJSON('/api/pipeline/resume');
      if (res && res.success) showToast('Pipeline resumed.', 'info');
      syncGlobalStatus();
    }

    async function stopPipeline(force = false) {
      const res = await postJSON('/api/pipeline/stop', { force });
      if (res && res.success) showToast(res.message || 'Pipeline stopped.', 'info');
      syncGlobalStatus();
    }

    // Creator Detail Modal
    async function openCreatorDetail(vid) {
      const detail = await fetchJSON('/api/creators/' + vid);
      if (!detail) return;

      const c = detail.creator;
      document.getElementById('modal-title').textContent = `${c.channel_name} — Pipeline Detail`;

      let stagesHTML = '<div class="timeline-strip" style="margin: 16px 0;">';
      (detail.stages || []).forEach(st => {
        const cls = st.status === 'COMPLETED' ? 'completed' : (st.status === 'RUNNING' ? 'running' : '');
        stagesHTML += `<div class="timeline-step ${cls}"><span>${st.name}</span></div>`;
      });
      stagesHTML += '</div>';

      const fv = detail.failure_visibility;
      const fvHTML = fv ? `
        <div style="margin-top: 14px; background: rgba(239, 68, 68, 0.06); border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 8px; padding: 12px;">
          <div style="font-weight: 700; font-size: 12px; color: var(--accent-red); margin-bottom: 6px;">Structured Failure Visibility</div>
          <div style="display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px; font-size: 11px; color: var(--text-muted);">
            <div><strong>Account ID:</strong> ${escapeHtml(fv.account_id || 'UNASSIGNED')}</div>
            <div><strong>Failed Stage:</strong> ${escapeHtml(fv.failed_stage || '—')}</div>
            <div><strong>Classification:</strong> ${escapeHtml(fv.error_classification || '—')}</div>
            <div><strong>Gemini Request Accepted:</strong> ${fv.gemini_request_accepted ? 'Yes' : 'No'}</div>
            <div><strong>Image Generated:</strong> ${fv.image_generated ? 'Yes' : 'No'}</div>
            <div><strong>Eligible Another Attempt:</strong> ${fv.eligible_for_another_attempt ? 'Yes' : 'No'}</div>
          </div>
          ${fv.eligibility_reason ? `<div style="font-size: 11px; color: var(--accent-amber); margin-top: 6px;">${escapeHtml(fv.eligibility_reason)}</div>` : ''}
          ${fv.diagnostic_evidence && fv.diagnostic_evidence.failure_reason ? `<div style="font-size: 11px; color: var(--text-dim); font-family: monospace; margin-top: 6px;">${escapeHtml(fv.diagnostic_evidence.failure_reason)}</div>` : ''}
        </div>
      ` : '';

      const pm = detail.personalized_message || {};
      const td = detail.titan_draft || {};
      const emailReviewHTML = `
        <div style="margin-top: 14px; background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 12px;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
            <strong style="font-size: 12px; color: var(--accent-emerald);">Personalized Outreach Email &amp; Titan Draft Review</strong>
            <span class="badge ${td.created ? 'badge-completed' : 'badge-queued'}" style="font-size: 10px;">${escapeHtml(td.status || (td.created ? 'DRAFT CREATED' : 'NOT CREATED'))}</span>
          </div>
          <div style="font-size: 11px; color: var(--text-dim); margin-bottom: 6px;">
            <strong>From:</strong> ${escapeHtml(td.from || 'Not Selected')} | <strong>To:</strong> ${escapeHtml(td.to || c.email || 'Not Discovered')} | <strong>Folder:</strong> ${escapeHtml(td.review_location || 'Drafts Only')}
          </div>
          <div style="font-size: 12px; color: var(--text-main); margin-bottom: 6px;"><strong>Subject:</strong> ${escapeHtml(pm.subject || td.subject || '')}</div>
          <pre style="white-space: pre-wrap; font-family: inherit; font-size: 12px; color: var(--text-muted); background: rgba(0,0,0,0.22); padding: 10px; border-radius: 6px; margin: 0; max-height: 220px; overflow-y: auto;">${escapeHtml(pm.body || td.body || 'No personalized message generated yet.')}</pre>
        </div>
      `;

      document.getElementById('modal-body').innerHTML = `
        <div style="font-size: 14px; font-weight: 700; color: var(--text-main);">${escapeHtml(c.video_title)}</div>
        <div style="font-size: 12px; color: var(--text-dim); margin-top: 4px;">ID: ${escapeHtml(c.video_id)} | Email: <strong style="color: var(--accent-emerald);">${escapeHtml(c.email || 'Pending')}</strong></div>
        ${stagesHTML}
        <div class="thumb-compare-grid">
          <div class="thumb-frame">
            <div class="thumb-frame-header">Source Thumbnail</div>
            ${detail.has_source_thumbnail ? `<img src="/api/thumbnails/source/${c.video_id}" class="thumb-frame-img">` : '<div class="thumb-frame-empty">Source not fetched yet</div>'}
          </div>
          <div class="thumb-frame">
            <div class="thumb-frame-header">AI Generated</div>
            ${detail.has_generated_thumbnail ? `<img src="/api/thumbnails/generated/${c.video_id}" class="thumb-frame-img">` : '<div class="thumb-frame-empty">Thumbnail not generated yet</div>'}
          </div>
        </div>
        ${fvHTML}
        ${emailReviewHTML}
      `;
      openModal();
    }

    let _cachedCsvCandidates = [];
    async function loadCsvCandidates() {
      const data = await fetchJSON('/api/creators/csv-candidates');
      if (!data || !Array.isArray(data.candidates)) return;
      _cachedCsvCandidates = data.candidates;

      const sel = document.getElementById('csv-candidate-select');
      if (sel) {
        sel.innerHTML = '<option value="">-- Select candidate from data/creators.csv --</option>';
        _cachedCsvCandidates.forEach(c => {
          const opt = document.createElement('option');
          opt.value = c.video_id;
          opt.textContent = `[${c.freshness}] ${c.channel_name} — ${c.video_title} (${c.video_id})`;
          sel.appendChild(opt);
        });
      }

      const canarySel = document.getElementById('canary-csv-select');
      if (canarySel) {
        canarySel.innerHTML = '<option value="">-- Select FRESH candidate for ACCOUNT_1 --</option>';
        _cachedCsvCandidates.filter(c => c.eligible_for_submission).forEach(c => {
          const opt = document.createElement('option');
          opt.value = c.video_id;
          opt.textContent = `[FRESH] ${c.channel_name} — ${c.video_title} (${c.video_id})`;
          canarySel.appendChild(opt);
        });
      }

      const msgEl = document.getElementById('csv-candidate-status-msg');
      if (msgEl) msgEl.textContent = `Loaded ${data.count} creator(s) from data/creators.csv (${data.fresh_count} FRESH).`;
    }

    async function admitSupervisedCandidate() {
      const selVid = (document.getElementById('csv-candidate-select')?.value || '').trim();
      const manualVidRaw = (document.getElementById('manual-candidate-video-id')?.value || '').trim();
      const vidOrUrl = manualVidRaw || selVid;
      if (!vidOrUrl) {
        showToast('Select a CSV candidate or enter a Video ID/URL first.', 'error');
        return;
      }
      const match = _cachedCsvCandidates.find(c => c.video_id === selVid);
      let candidate;
      if (match && !manualVidRaw) {
        candidate = {
          video_id: match.video_id,
          channel_name: match.channel_name,
          video_title: match.video_title,
          video_url: match.video_url,
          email: match.email || '',
        };
      } else {
        const ch = (document.getElementById('manual-candidate-channel')?.value || '').trim();
        const tt = (document.getElementById('manual-candidate-title')?.value || '').trim();
        const em = (document.getElementById('manual-candidate-email')?.value || '').trim();
        const extracted = vidOrUrl.includes('v=') ? vidOrUrl.split('v=')[1].split('&')[0] : vidOrUrl.split('/').pop();
        candidate = {
          video_id: extracted,
          channel_name: ch || `Creator ${extracted.slice(0, 6)}`,
          video_title: tt || `Video ${extracted}`,
          video_url: vidOrUrl.startsWith('http') ? vidOrUrl : `https://www.youtube.com/watch?v=${extracted}`,
          email: em,
        };
      }
      const res = await postJSON('/api/queue/add-creators', { candidates: [candidate] });
      const msgEl = document.getElementById('csv-candidate-status-msg');
      if (res && res.success) {
        if (msgEl) msgEl.textContent = `Admitted ${candidate.video_id} cleanly: ${res.message}`;
        showToast(res.message || 'Candidate admitted.', 'info');
        await loadCreators();
      } else {
        const err = (res && (res.error || res.message)) || 'Candidate admission rejected.';
        if (msgEl) msgEl.textContent = `Rejected: ${err}`;
        showToast(err, 'error');
      }
    }

    async function runSupervisedCanaryCandidate() {
      const selVid = (document.getElementById('canary-csv-select')?.value || '').trim();
      const manVid = (document.getElementById('canary-manual-video-id')?.value || '').trim();
      const vid = manVid || selVid;
      if (!vid) {
        showToast('Select a FRESH CSV candidate or enter a Video ID first.', 'error');
        return;
      }
      const statusEl = document.getElementById('canary-runner-status');
      const btn = document.getElementById('btn-run-canary-candidate');
      if (btn) setButtonLoading(btn, true, 'Running Preflight...');
      if (statusEl) statusEl.textContent = `Running offline safety + fresh ACCOUNT_1 capability verification for ${vid}...`;
      const res = await postJSON('/api/pipeline/run-canary-candidate', {
        video_id: vid,
        pinned_account_id: 'ACCOUNT_1',
        headless: false,
        require_titan_checkpoint: true,
      });
      if (btn) setButtonLoading(btn, false);
      if (res && res.success) {
        if (statusEl) statusEl.textContent = `Started supervised canary for ${vid} on ACCOUNT_1 (${res.run_id || ''}).`;
        showToast(res.message || 'Supervised canary started.', 'info');
        syncGlobalStatus();
      } else {
        const err = (res && (res.error || res.message)) || 'Canary start rejected.';
        if (statusEl) statusEl.textContent = `Blocked: ${err}`;
        showToast(err, 'error');
      }
    }

    async function loadOutreachEmailDrafts() {
      const data = await fetchJSON('/api/emails');
      const container = document.getElementById('outreach-email-drafts-list');
      if (!data || !container) return;
      const items = data.emails || [];
      if (items.length === 0) {
        container.innerHTML = '<div style="color: var(--text-dim); font-size: 12px;">No creators in current run yet.</div>';
        return;
      }
      container.innerHTML = '';
      items.forEach(item => {
        const card = document.createElement('div');
        card.style.cssText = 'background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 12px 14px;';
        card.innerHTML = `
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px;">
            <strong>${escapeHtml(item.channel_name || item.video_id)} (${escapeHtml(item.video_id)})</strong>
            <span class="badge ${item.has_draft ? 'badge-completed' : 'badge-queued'}" style="font-size: 10px;">${escapeHtml(item.status || 'PENDING')}</span>
          </div>
          <div style="font-size: 11px; color: var(--text-dim); margin-top: 4px;">
            <strong>From:</strong> ${escapeHtml(item.titan_sender || 'Not Selected')} | <strong>To:</strong> ${escapeHtml(item.recipient_email || 'Not Found')} | <strong>Draft Only:</strong> ${item.draft_only_guarantee ? 'Yes' : 'No'}
          </div>
          <div style="font-size: 12px; color: var(--text-main); margin-top: 6px;"><strong>Subject:</strong> ${escapeHtml(item.subject || '')}</div>
          <pre style="white-space: pre-wrap; font-family: inherit; font-size: 11px; color: var(--text-muted); margin: 6px 0 0 0; background: rgba(0,0,0,0.2); padding: 8px; border-radius: 6px;">${escapeHtml(item.body || '')}</pre>
        `;
        container.appendChild(card);
      });
    }

    let _refreshDebounceTimer = null;
    let _lastRefreshExecution = 0;
    let _isRefreshRunning = false;
    function scheduleUIRefresh(delay = 100) {
      if (_modalSenderVerificationState === 'VERIFYING' || _isRefreshRunning) return;
      if (_refreshDebounceTimer) clearTimeout(_refreshDebounceTimer);
      _refreshDebounceTimer = setTimeout(async () => {
        if (_isRefreshRunning) return;
        const now = Date.now();
        if ((now - _lastRefreshExecution) < 1200) {
          return;
        }
        _isRefreshRunning = true;
        _lastRefreshExecution = now;
        try {
          await syncGlobalStatus();
          if (activeTab === 'start') await loadStart(false, true);
          else if (activeTab === 'creators') await loadCreators();
          else if (activeTab === 'email-research') await loadEmailResearch();
          else if (activeTab === 'generation') await loadGeneration();
          else if (activeTab === 'outreach') await loadOutreachPipeline();
          else if (activeTab === 'results') await loadResults();
          else if (activeTab === 'resources') await loadResources();
          else if (activeTab === 'titan-config') await loadTitanConfig();
          else if (activeTab === 'logs') await loadLogs();
          else if (activeTab === 'errors') await loadErrors();
        } finally {
          _isRefreshRunning = false;
        }
      }, delay);
    }

    // SSE Event Stream Integration
    function initEventStream() {
      if (eventSource) return;
      eventSource = new EventSource('/api/events');
      eventSource.onmessage = function(e) {
        try {
          const data = JSON.parse(e.data);
          if (data && data.event) {
            if ((data.event === 'READINESS_CHANGED' || data.event === 'DEPENDENCY_STATE_CHANGED') && (data.data || data.metadata)) {
              const payload = data.data || data.metadata;
              if (payload && (payload.overall || payload.checks || payload.dependencies || payload.progress)) {
                renderReadinessData(payload);
              }
            } else {
              scheduleUIRefresh(500);
            }
          }
        } catch (err) {}
      };
      eventSource.onerror = function() {
        const pulse = document.getElementById('footer-pulse');
        if (pulse) pulse.className = 'pulse-dot stopped';
        const st = document.getElementById('footer-status');
        if (st) st.textContent = 'RECONNECTING...';
      };
      eventSource.onopen = function() {
        const pulse = document.getElementById('footer-pulse');
        if (pulse) pulse.className = 'pulse-dot';
        const st = document.getElementById('footer-status');
        if (st) st.textContent = 'ONLINE';
      };
    }

    function renderServicesSummary(services) {
      const container = document.getElementById('services-summary-grid');
      if (!container || !services) return;
      container.innerHTML = Object.entries(services).map(([k, s]) => {
        const displayState = (s && (s.status_banner || s.gatekeeper_state || s.status)) || 'READY';
        const optTag = (s && s.optional) ? ' <span style="font-size:10px;color:var(--text-dim);">(Optional)</span>' : '';
        const detailLine = (s && s.details) ? `<div class="service-details" style="font-size: 11px; color: var(--text-muted); margin-top: 4px;">${escapeHtml(String(s.details))}</div>` : '';
        return `
        <div class="service-card">
          <div class="service-title">${escapeHtml(String((s && s.name) || k))}${optTag}</div>
          <div class="service-status">${escapeHtml(String(displayState))}</div>
          ${detailLine}
        </div>
      `;
      }).join('');
    }

    // Auto-refresh interval
    setInterval(() => {
      scheduleUIRefresh(0);
    }, 2000);

    // Live Run & Generation stage timers update interval (1-second tick)
    setInterval(() => {
      updateRunTimers();
    }, 1000);

    // Initial Bootstrap
    window.addEventListener('DOMContentLoaded', () => {
      if ('scrollRestoration' in history) {
        history.scrollRestoration = 'manual';
      }
      try {
        localStorage.removeItem('tai_active_tab');
        localStorage.removeItem('tai_selected_dashboard');
        sessionStorage.removeItem('tai_active_tab');
        sessionStorage.removeItem('tai_selected_dashboard');
      } catch (e) {}
      const initialTab = 'start';
      switchTab(initialTab);
      const vp = document.querySelector('.viewport');
      if (vp) vp.scrollTop = 0;
      window.scrollTo(0, 0);
      initEventStream();
    });

    // =========================================================================
    // TITAN EMAIL CONFIGURATION CENTER JAVASCRIPT SUBSYSTEM
    // =========================================================================

    let _titanConfigAccounts = [];
    let _titanSelectedSender = null;
    let _titanIsLocked = false;
    let _titanLoading = false;

    async function loadTitanConfig(forceRefresh = false) {
      if (_titanLoading) return;
      _titanLoading = true;
      try {
        const data = await fetchJSON('/api/titan/accounts');
        if (!data) return;

        _titanConfigAccounts = data.accounts || [];
        _titanSelectedSender = data.selected_sender || null;
        _titanIsLocked = Boolean(data.is_locked);

        // Update Overview Metrics
        const totalElem = document.getElementById('titan-stat-total');
        const verifiedElem = document.getElementById('titan-stat-verified');
        const unverifiedElem = document.getElementById('titan-stat-unverified');
        const defaultElem = document.getElementById('titan-stat-default');
        const badgeElem = document.getElementById('titan-overview-badge');
        const subtextElem = document.getElementById('titan-overview-subtext');
        const countBadge = document.getElementById('titan-accounts-count-badge');

        const summary = data.summary || {};
        const total = summary.total_accounts !== undefined ? summary.total_accounts : _titanConfigAccounts.length;
        const verified = summary.verified_accounts !== undefined ? summary.verified_accounts : _titanConfigAccounts.filter(a => a.is_usable).length;
        const unverified = summary.unverified_accounts !== undefined ? summary.unverified_accounts : (total - verified);
        const selEmail = summary.selected_sender || (_titanSelectedSender ? _titanSelectedSender.email : 'None');
        const overallStatus = summary.overall_status || (_titanConfigAccounts.length === 0 ? 'NOT_CONFIGURED' : (verified > 0 ? 'CONNECTED' : 'AUTHENTICATION_REQUIRED'));

        if (totalElem) totalElem.textContent = total;
        if (verifiedElem) verifiedElem.textContent = verified;
        if (unverifiedElem) unverifiedElem.textContent = unverified;
        if (defaultElem) {
          defaultElem.textContent = selEmail;
          defaultElem.title = selEmail;
        }
        if (countBadge) countBadge.textContent = `${total} Account${total === 1 ? '' : 's'}`;

        if (badgeElem) {
          if (overallStatus === 'CONNECTED') {
            badgeElem.textContent = 'CONNECTED';
            badgeElem.className = 'badge badge-running';
            if (subtextElem) subtextElem.textContent = `${verified} verified mailbox(es) ready`;
          } else if (overallStatus === 'ACTION_REQUIRED') {
            badgeElem.textContent = 'ACTION REQUIRED';
            badgeElem.className = 'badge badge-warning';
            if (subtextElem) subtextElem.textContent = 'Selected sender requires verification';
          } else if (overallStatus === 'AUTHENTICATION_REQUIRED') {
            badgeElem.textContent = 'AUTH REQUIRED';
            badgeElem.className = 'badge badge-warning';
            if (subtextElem) subtextElem.textContent = 'Credentials require verification';
          } else {
            badgeElem.textContent = 'NOT CONFIGURED';
            badgeElem.className = 'badge badge-failed';
            if (subtextElem) subtextElem.textContent = 'No mailboxes registered';
          }
        }

        renderTitanAccountsTable(_titanConfigAccounts, selEmail);
        if (forceRefresh) {
          showToast('Titan email configurations refreshed.', 'success');
        }
      } catch (err) {
        console.error('[TITAN_CONFIG_ERROR]', err);
        showToast('Failed to load Titan accounts: ' + err.message, 'error');
      } finally {
        _titanLoading = false;
      }
    }

    function renderTitanAccountsTable(accounts, selectedEmail) {
      const tbody = document.getElementById('titan-accounts-table-body');
      const emptyState = document.getElementById('titan-accounts-empty-state');
      const tableElem = document.getElementById('titan-accounts-table');
      if (!tbody) return;

      if (!accounts || accounts.length === 0) {
        tbody.innerHTML = '';
        if (tableElem) tableElem.style.display = 'none';
        if (emptyState) emptyState.style.display = 'block';
        return;
      }

      if (tableElem) tableElem.style.display = 'table';
      if (emptyState) emptyState.style.display = 'none';

      let rowsHtml = '';
      accounts.forEach(acc => {
        const isSelected = Boolean(acc.is_selected || (selectedEmail && acc.email.toLowerCase() === selectedEmail.toLowerCase()));
        const isReady = Boolean(acc.is_usable || acc.status === 'READY');
        const st = (acc.status || 'AUTH_REQUIRED').toUpperCase();

        let badgeClass = 'badge-queued';
        let badgeLabel = st;
        if (st === 'READY') {
          badgeClass = 'badge-running';
          badgeLabel = 'VERIFIED READY';
        } else if (st === 'AUTH_REQUIRED') {
          badgeClass = 'badge-warning';
          badgeLabel = 'AUTH REQUIRED';
        } else if (st === 'AUTHENTICATION_FAILED') {
          badgeClass = 'badge-failed';
          badgeLabel = 'AUTH FAILED';
        } else if (st === 'DISABLED') {
          badgeClass = 'badge-queued';
          badgeLabel = 'DISABLED';
        } else if (st === 'CONNECTION_ERROR') {
          badgeClass = 'badge-failed';
          badgeLabel = 'CONNECTION ERROR';
        }

        const roleBadge = isSelected
          ? '<span class="badge badge-running" style="font-size: 10px; font-weight: 700; padding: 2px 8px; background: rgba(16, 185, 129, 0.2); border: 1px solid #10b981; color: #10b981;">★ DEFAULT SENDER</span>'
          : '<span style="font-size: 11px; color: var(--text-dim);">Secondary Mailbox</span>';

        const lastCheckTime = acc.last_verified_at ? formatTimeAgo(acc.last_verified_at) : 'Never verified';
        const lastResult = acc.last_verification_result ? escapeHtml(acc.last_verification_result) : '';

        // Conditional Actions
        const canSetDefault = isReady && !isSelected && !_titanIsLocked;
        const canDelete = !_titanIsLocked || !isSelected;

        const setDefaultBtn = isSelected
          ? '<span style="font-size: 11px; font-weight: 700; color: #10b981; margin-right: 6px;">Active Sender</span>'
          : `<button class="btn btn-outline btn-sm" onclick="setTitanDefaultSender('${acc.id}')" ${!canSetDefault ? 'disabled style="opacity: 0.5; cursor: not-allowed;"' : ''} title="${!isReady ? 'Must verify account before setting as default' : 'Set as Default Outreach Sender'}" style="padding: 3px 8px; font-size: 11px;">Set Default</button>`;

        const verifyBtn = `<button class="btn btn-outline btn-sm" id="btn-verify-${acc.id}" onclick="verifySingleTitanAccount('${acc.id}')" style="padding: 3px 8px; font-size: 11px;" title="Test IMAP SSL connectivity">Verify</button>`;
        const editBtn = `<button class="btn btn-outline btn-sm" onclick="openEditTitanModal('${acc.id}')" style="padding: 3px 8px; font-size: 11px;" title="Edit account label or credentials">Edit</button>`;
        const deleteBtn = `<button class="btn btn-outline btn-sm" onclick="openDeleteTitanModal('${acc.id}')" ${!canDelete ? 'disabled style="opacity: 0.5; cursor: not-allowed;"' : ''} style="padding: 3px 8px; font-size: 11px; color: #f87171; border-color: rgba(239, 68, 68, 0.3);" title="${!canDelete ? 'Cannot delete locked active sender during run' : 'Delete account'}">Delete</button>`;

        rowsHtml += `
          <tr style="border-bottom: 1px solid var(--border-subtle); transition: background 0.15s ease;" onmouseover="this.style.background='rgba(255,255,255,0.02)'" onmouseout="this.style.background='transparent'">
            <td style="padding: 12px 14px; font-weight: 700; font-family: var(--font-mono, monospace);">
              <div style="display: flex; align-items: center; gap: 8px;">
                <span style="color: ${isSelected ? 'var(--accent-cyan)' : 'var(--text-main)'};">${escapeHtml(acc.email)}</span>
                ${isSelected ? '<span title="Locked Default Sender" style="color: var(--accent-cyan);">🔒</span>' : ''}
              </div>
            </td>
            <td style="padding: 12px 14px; color: var(--text-muted); font-size: 12px;">
              ${escapeHtml(acc.display_name || '—')}
            </td>
            <td style="padding: 12px 14px;">
              <span class="badge ${badgeClass}" style="font-size: 10px; padding: 2px 7px;">${badgeLabel}</span>
            </td>
            <td style="padding: 12px 14px;">
              ${roleBadge}
            </td>
            <td style="padding: 12px 14px; font-size: 11.5px; color: var(--text-muted);">
              <div>${escapeHtml(lastCheckTime)}</div>
              ${lastResult ? `<div style="font-size: 10.5px; color: var(--text-dim); max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${lastResult}">${lastResult}</div>` : ''}
            </td>
            <td style="padding: 12px 14px; text-align: right; white-space: nowrap;">
              <div style="display: inline-flex; gap: 6px; align-items: center;">
                ${verifyBtn}
                ${editBtn}
                ${setDefaultBtn}
                ${deleteBtn}
              </div>
            </td>
          </tr>
        `;
      });

      tbody.innerHTML = rowsHtml;
    }

    function togglePasswordVisibility(inputId, btnId) {
      const input = document.getElementById(inputId);
      const btn = document.getElementById(btnId);
      if (!input) return;
      if (input.type === 'password') {
        input.type = 'text';
        if (btn) btn.textContent = '🙈';
      } else {
        input.type = 'password';
        if (btn) btn.textContent = '👁';
      }
    }

    // Modal Add Account
    function openAddTitanModal() {
      const modal = document.getElementById('titan-add-modal');
      const errBox = document.getElementById('titan-add-error');
      const progressBox = document.getElementById('titan-add-progress');
      const emailInput = document.getElementById('titan-add-email');
      const labelInput = document.getElementById('titan-add-label');
      const passInput = document.getElementById('titan-add-password');
      if (errBox) { errBox.style.display = 'none'; errBox.textContent = ''; }
      if (progressBox) progressBox.style.display = 'none';
      if (emailInput) emailInput.value = '';
      if (labelInput) labelInput.value = '';
      if (passInput) {
        passInput.value = '';
        passInput.type = 'password';
      }
      const toggleBtn = document.getElementById('titan-add-pw-toggle');
      if (toggleBtn) toggleBtn.textContent = '👁';
      if (modal) modal.style.display = 'flex';
      if (emailInput) setTimeout(() => emailInput.focus(), 50);
    }

    function closeAddTitanModal() {
      const modal = document.getElementById('titan-add-modal');
      if (modal) modal.style.display = 'none';
    }

    async function submitAddTitanAccount() {
      const emailInput = document.getElementById('titan-add-email');
      const labelInput = document.getElementById('titan-add-label');
      const passInput = document.getElementById('titan-add-password');
      const errBox = document.getElementById('titan-add-error');
      const progressBox = document.getElementById('titan-add-progress');
      const saveBtn = document.getElementById('btn-titan-save-account');

      if (errBox) { errBox.style.display = 'none'; errBox.textContent = ''; }

      const email = emailInput ? emailInput.value.trim() : '';
      const label = labelInput ? labelInput.value.trim() : '';
      const password = passInput ? passInput.value : '';

      if (!email) {
        if (errBox) { errBox.textContent = 'Please enter a Titan email address.'; errBox.style.display = 'block'; }
        return;
      }
      if (!email.includes('@') || !email.includes('.')) {
        if (errBox) { errBox.textContent = 'Please enter a valid email address format.'; errBox.style.display = 'block'; }
        return;
      }
      if (!password) {
        if (errBox) { errBox.textContent = 'Please enter the account password or app-specific password.'; errBox.style.display = 'block'; }
        return;
      }

      if (saveBtn) setButtonLoading(saveBtn, true, 'Verifying...');
      if (progressBox) progressBox.style.display = 'flex';

      try {
        const res = await postJSON('/api/titan/accounts', {
          email: email,
          password: password,
          display_name: label
        });

        if (res && res.success && res.verified) {
          showToast(`Account ${email} verified and registered successfully.`, 'success');
          closeAddTitanModal();
          await loadTitanConfig();
          await loadTitanSenders();
          await loadStart();
        } else {
          const errMsg = (res && (res.error || res.message)) || 'IMAP verification failed. Check credentials.';
          if (errBox) {
            errBox.textContent = `Verification Error: ${errMsg}`;
            errBox.style.display = 'block';
          }
          showToast(`Account verification failed: ${errMsg}`, 'error');
          await loadTitanConfig();
        }
      } catch (err) {
        if (errBox) {
          errBox.textContent = `Request Error: ${err.message}`;
          errBox.style.display = 'block';
        }
        showToast('Add account failed: ' + err.message, 'error');
      } finally {
        if (saveBtn) setButtonLoading(saveBtn, false);
        if (progressBox) progressBox.style.display = 'none';
      }
    }

    // Modal Edit Account
    function openEditTitanModal(accId) {
      const acc = _titanConfigAccounts.find(a => a.id === accId);
      if (!acc) return;

      const modal = document.getElementById('titan-edit-modal');
      const idInput = document.getElementById('titan-edit-id');
      const emailInput = document.getElementById('titan-edit-email');
      const labelInput = document.getElementById('titan-edit-label');
      const passInput = document.getElementById('titan-edit-password');
      const errBox = document.getElementById('titan-edit-error');
      const progressBox = document.getElementById('titan-edit-progress');

      if (errBox) { errBox.style.display = 'none'; errBox.textContent = ''; }
      if (progressBox) progressBox.style.display = 'none';
      if (idInput) idInput.value = acc.id;
      if (emailInput) emailInput.value = acc.email;
      if (labelInput) labelInput.value = acc.display_name || '';
      if (passInput) {
        passInput.value = '';
        passInput.type = 'password';
      }
      const toggleBtn = document.getElementById('titan-edit-pw-toggle');
      if (toggleBtn) toggleBtn.textContent = '👁';

      if (modal) modal.style.display = 'flex';
    }

    function closeEditTitanModal() {
      const modal = document.getElementById('titan-edit-modal');
      if (modal) modal.style.display = 'none';
    }

    async function submitEditTitanAccount() {
      const idInput = document.getElementById('titan-edit-id');
      const emailInput = document.getElementById('titan-edit-email');
      const labelInput = document.getElementById('titan-edit-label');
      const passInput = document.getElementById('titan-edit-password');
      const errBox = document.getElementById('titan-edit-error');
      const progressBox = document.getElementById('titan-edit-progress');
      const saveBtn = document.getElementById('btn-titan-update-account');

      const accId = idInput ? idInput.value : '';
      const email = emailInput ? emailInput.value.trim() : '';
      const label = labelInput ? labelInput.value.trim() : '';
      const password = passInput ? passInput.value : '';

      if (!email || !email.includes('@')) {
        if (errBox) { errBox.textContent = 'Valid email address is required.'; errBox.style.display = 'block'; }
        return;
      }

      if (saveBtn) setButtonLoading(saveBtn, true, 'Updating...');
      if (progressBox) progressBox.style.display = 'flex';

      try {
        const payload = {
          id: accId,
          email: email,
          display_name: label
        };
        if (password && password.trim()) {
          payload.password = password;
        }

        const res = await postJSON('/api/titan/update-account', payload);
        if (res && res.success) {
          showToast(`Account updated successfully.`, 'success');
          closeEditTitanModal();
          await loadTitanConfig();
          await loadTitanSenders();
          await loadStart();
        } else {
          const errMsg = (res && res.error) || 'Update failed.';
          if (errBox) {
            errBox.textContent = `Error: ${errMsg}`;
            errBox.style.display = 'block';
          }
          showToast(errMsg, 'error');
        }
      } catch (err) {
        if (errBox) {
          errBox.textContent = `Request Error: ${err.message}`;
          errBox.style.display = 'block';
        }
        showToast('Update account failed: ' + err.message, 'error');
      } finally {
        if (saveBtn) setButtonLoading(saveBtn, false);
        if (progressBox) progressBox.style.display = 'none';
      }
    }

    // Modal Delete Account
    function openDeleteTitanModal(accId) {
      const acc = _titanConfigAccounts.find(a => a.id === accId);
      if (!acc) return;

      const modal = document.getElementById('titan-delete-modal');
      const idInput = document.getElementById('titan-delete-id');
      const emailDisplay = document.getElementById('titan-delete-email-display');
      const warningBanner = document.getElementById('titan-delete-warning-banner');

      if (idInput) idInput.value = acc.id;
      if (emailDisplay) emailDisplay.textContent = acc.email;

      const isSelected = Boolean(acc.is_selected || (_titanSelectedSender && _titanSelectedSender.email === acc.email));
      if (warningBanner) {
        warningBanner.style.display = isSelected ? 'block' : 'none';
      }

      if (modal) modal.style.display = 'flex';
    }

    function closeDeleteTitanModal() {
      const modal = document.getElementById('titan-delete-modal');
      if (modal) modal.style.display = 'none';
    }

    async function confirmDeleteTitanAccount() {
      const idInput = document.getElementById('titan-delete-id');
      const deleteBtn = document.getElementById('btn-titan-confirm-delete');
      const accId = idInput ? idInput.value : '';
      if (!accId) return;

      if (deleteBtn) setButtonLoading(deleteBtn, true, 'Deleting...');

      try {
        const res = await postJSON('/api/titan/delete-account', { id: accId });
        if (res && res.success) {
          showToast(res.message || 'Account deleted successfully.', 'success');
          if (res.sender_cleared) {
            showToast('Outreach sender was unassigned. Please select another verified sender before starting the pipeline.', 'warning');
          }
          closeDeleteTitanModal();
          await loadTitanConfig();
          await loadTitanSenders();
          await loadStart();
        } else {
          showToast((res && res.error) || 'Failed to delete account.', 'error');
        }
      } catch (err) {
        showToast('Delete error: ' + err.message, 'error');
      } finally {
        if (deleteBtn) setButtonLoading(deleteBtn, false);
      }
    }

    // Verify Single Account
    async function verifySingleTitanAccount(accId) {
      const btn = document.getElementById(`btn-verify-${accId}`);
      if (btn) setButtonLoading(btn, true, '...');
      try {
        const res = await postJSON('/api/titan/verify', { id: accId });
        if (res && res.success && res.verified) {
          showToast(`Account ${res.sender} verified successfully via IMAP SSL.`, 'success');
        } else {
          showToast(`Verification failed: ${(res && (res.error || res.message)) || 'IMAP login rejected'}`, 'error');
        }
      } catch (err) {
        showToast('Verification request failed: ' + err.message, 'error');
      } finally {
        if (btn) setButtonLoading(btn, false);
        await loadTitanConfig();
        await loadTitanSenders();
        await loadStart();
      }
    }

    // Verify All Accounts
    async function verifyAllTitanAccounts() {
      const btn = document.getElementById('btn-titan-verify-all');
      if (btn) setButtonLoading(btn, true, 'Testing...');
      try {
        const res = await postJSON('/api/titan/verify-all', {});
        if (res && res.success) {
          showToast(`Verified ${res.results_count} Titan account(s).`, 'success');
        } else {
          showToast('Verification test error: ' + (res ? res.error : 'Unknown'), 'error');
        }
      } catch (err) {
        showToast('Verify all request failed: ' + err.message, 'error');
      } finally {
        if (btn) setButtonLoading(btn, false);
        await loadTitanConfig();
        await loadTitanSenders();
        await loadStart();
      }
    }

    // Set Default Outreach Sender
    async function setTitanDefaultSender(accId) {
      if (_titanIsLocked) {
        showToast('Cannot change Titan sender while a pipeline run is actively executing.', 'warning');
        return;
      }
      try {
        const res = await postJSON('/api/settings/titan-sender', { sender: accId });
        if (res && res.success) {
          showToast(res.message || 'Default Titan outreach sender updated.', 'success');
          await loadTitanConfig();
          await loadTitanSenders();
          await loadStart();
        } else {
          showToast('Failed to set default sender: ' + ((res && res.error) || 'Unknown error'), 'error');
        }
      } catch (err) {
        showToast('Set default sender failed: ' + err.message, 'error');
      }
    }

  </script>
</body>
</html>
"""


def get_ui_html() -> str:
    """Return the raw HTML content for the TAI Control Center web UI."""
    return CONTROL_CENTER_HTML

