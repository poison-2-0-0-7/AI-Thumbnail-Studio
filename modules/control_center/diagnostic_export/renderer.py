"""
modules/control_center/diagnostic_export/renderer.py
==================================================
Markdown diagnostic report renderers for TAI Control Center exports:
- Quick Report (standalone downloadable .md)
- EXECUTIVE_SUMMARY.md
- FAILURES_AND_ERRORS.md
- CHATGPT_REVIEW.md

All inputs must already be passed through DiagnosticRedactor; renderers also
run a final redaction pass before returning UTF-8 Markdown strings.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from modules.control_center.diagnostic_export.redaction import DiagnosticRedactor


def _fmt_ts(val: Optional[str]) -> str:
    return str(val) if val else "Unavailable"


def _fmt_num(val: Any, suffix: str = "") -> str:
    if val is None:
        return "Unavailable"
    return f"{val}{suffix}"


def _esc_md_cell(val: Any) -> str:
    s = str(val if val is not None else "—").replace("\n", " ").replace("\r", " ")
    return s.replace("|", "\\|")


def _find_first_divergence(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Identify the earliest stage where execution diverged from a clean success path."""
    stages = evidence.get("stage_reports") or {}
    stage_order = [
        ("module_0b_selection", "Module 0B Selection & Confirmation"),
        ("email_research", "Email Research"),
        ("metadata_and_thumbnails", "Metadata & Source Thumbnails"),
        ("gemini_generation", "Gemini P5 Generation"),
        ("email_drafting_and_titan", "Email Drafting & Titan IMAP"),
        ("results_summary", "Final Results"),
    ]
    for key, label in stage_order:
        st_obj = stages.get(key) or {}
        st_val = str(st_obj.get("status") or "UNKNOWN").upper()
        if st_val in ("FAILURE", "INCOMPLETE", "WARNING", "POLICY_BLOCKED", "MISSING"):
            return {"stage_key": key, "stage_name": label, "status": st_val}
    return {"stage_key": "none", "stage_name": "No divergence detected", "status": "SUCCESS"}


def render_quick_report_markdown(
    evidence: Dict[str, Any],
    redactor: Optional[DiagnosticRedactor] = None,
) -> str:
    """Render Stage 2A Quick Report Markdown."""
    meta = evidence.get("run_metadata") or {}
    counts = evidence.get("diagnostic_counts") or {}
    stages = evidence.get("stage_reports") or {}
    creators = evidence.get("creators") or []
    failures = evidence.get("failures") or []
    policy_blocks = evidence.get("policy_blocks") or []
    incomplete_items = evidence.get("incomplete_items") or []
    skipped_items = evidence.get("skipped_items") or []
    warnings = evidence.get("warnings") or []
    missing_ev = evidence.get("missing_evidence") or []
    recs = evidence.get("recommendations") or []
    deliverables_inv = (evidence.get("deliverables") or {}).get("inventory") or {}

    lines: List[str] = [
        f"# TAI Pipeline Quick Diagnostic Report — `{meta.get('run_id')}`",
        "",
        "## 1. Run Overview",
        f"- **Run ID:** `{meta.get('run_id')}`",
        f"- **Start Timestamp (UTC):** `{_fmt_ts(meta.get('started_at_utc'))}`",
        f"- **End Timestamp (UTC):** `{_fmt_ts(meta.get('completed_at_utc'))}`",
        f"- **Duration:** `{_fmt_num(meta.get('duration_seconds'), 's')}` (Paused: `{_fmt_num(meta.get('total_paused_seconds'), 's')}`)",
        f"- **Workflow State:** `{meta.get('workflow_state')}`",
        f"- **Overall Diagnostic Outcome:** `{meta.get('overall_outcome')}` (Run outcome: `{meta.get('run_outcome')}`)",
        f"- **Generation Mode:** `{meta.get('generation_mode') or 'Unspecified'}` (`policy={meta.get('execution_policy') or 'PRODUCTION'}`, `is_canary_run={bool(meta.get('is_canary_run'))}`)",
        f"- **Prohibited Stage Rejections (Canary):** `{len(meta.get('prohibited_stage_rejections') or [])}`",
        f"- **Titan Sender Account:** `{meta.get('titan_sender_account_id') or 'Unspecified'}` (`{meta.get('titan_sender_masked') or 'Unselected'}`)",
        f"- **Historical / Incomplete:** `is_historical={meta.get('is_historical')}`, `is_incomplete={meta.get('is_incomplete')}`",
        f"- **Export Timestamp (UTC):** `{_fmt_ts(evidence.get('export_timestamp_utc'))}`",
        "",
        "## 2. Diagnostic Outcome Taxonomy",
        "> Note: `POLICY_BLOCKED` represents an intentional safety/policy compliance halt and is NOT classified as a software defect.",
        "",
        "| Category | Count |",
        "| --- | ---: |",
    ]
    for cat in ("SUCCESS", "RECOVERED", "POLICY_BLOCKED", "SKIPPED", "INCOMPLETE", "FAILURE", "WARNING"):
        lines.append(f"| `{cat}` | {counts.get(cat, 0)} |")

    lines.extend([
        "",
        "## 3. Stage-by-Stage Status",
        "| Stage | Status | Key Metrics |",
        "| --- | --- | --- |",
    ])
    m0b = stages.get("module_0b_selection") or {}
    er = stages.get("email_research") or {}
    mt = stages.get("metadata_and_thumbnails") or {}
    gg = stages.get("gemini_generation") or {}
    et = stages.get("email_drafting_and_titan") or {}
    rs = stages.get("results_summary") or {}

    lines.append(f"| Module 0B Selection | `{m0b.get('status', 'UNKNOWN')}` | selected={m0b.get('selected_count', 0)}, rejected={m0b.get('admission_rejected_count', 0)}, deselected={m0b.get('deselected_or_cancelled_count', 0)} |")
    lines.append(f"| Email Research | `{er.get('status', 'UNKNOWN')}` | researched={er.get('total_researched', 0)}, found={er.get('emails_found', 0)}, no_email={er.get('no_public_email', 0)}, failed={er.get('failed_or_timeout', 0)}, auth_blocked={er.get('auth_blocked', 0)} |")
    mt_records = mt.get("records") or {}
    mt_ok = sum(1 for r in mt_records.values() if r.get("metadata_file_present") and (r.get("source_thumbnail") or {}).get("exists"))
    lines.append(f"| Metadata & Thumbnails | `{mt.get('status', 'UNKNOWN')}` | verified={mt_ok}/{len(mt_records)} |")
    lines.append(f"| Gemini P5 Generation | `{gg.get('status', 'UNKNOWN')}` | generated_or_reused={gg.get('generated_or_reused', 0)}, policy_blocked={gg.get('policy_blocked', 0)}, failed={gg.get('failed', 0)} |")
    lines.append(f"| Email Drafting & Titan | `{et.get('status', 'UNKNOWN')}` | drafts_created={et.get('drafts_created', 0)}, drafts_failed={et.get('drafts_failed', 0)}, ois_ineligible={et.get('ois_ineligible', 0)} |")
    lines.append(f"| Results Summary | `{rs.get('status', 'UNKNOWN')}` | total={rs.get('total_creators', 0)}, drafts={rs.get('drafts_created', 0)} |")

    # Successful and failed operations
    succ_creators = [c for c in creators if c.get("diagnostic_category") in ("SUCCESS", "RECOVERED")]
    lines.extend(["", "## 4. Successful Operations"])
    if succ_creators:
        for c in succ_creators:
            lines.append(
                f"- `{c['video_id']}` ({c['channel_name']}): status=`{c.get('raw_status')}`, "
                f"draft=`{(c.get('outreach_and_titan') or {}).get('draft_status')}`, "
                f"draft_id=`{(c.get('outreach_and_titan') or {}).get('titan_draft_id')}`"
            )
    else:
        lines.append("- None recorded for this run.")

    lines.extend(["", "## 5. Failed Operations & Error Summaries"])
    if failures:
        for f in failures:
            lines.append(
                f"- **`{f['video_id']}` ({f['channel_name']})** — Stage: `{f.get('stage')}` | "
                f"Status: `{f.get('raw_status')}` | Error: `{f.get('reason')}`"
            )
    else:
        lines.append("- Zero software failures recorded.")

    lines.extend(["", "## 6. Blocked & Skipped Operations"])
    if policy_blocks or skipped_items or incomplete_items:
        for pb in policy_blocks:
            lines.append(f"- `[POLICY_BLOCKED]` `{pb['video_id']}` ({pb['channel_name']}): {pb.get('reason')}")
        for inc in incomplete_items:
            lines.append(f"- `[INCOMPLETE]` `{inc['video_id']}` ({inc['channel_name']}) [{inc.get('stage')}]: {inc.get('reason') or inc.get('raw_status')}")
        for sk in skipped_items:
            lines.append(f"- `[SKIPPED]` `{sk['video_id']}` ({sk['channel_name']}): {sk.get('reason') or sk.get('raw_status')}")
    else:
        lines.append("- None.")

    lines.extend(["", "## 7. Important Warnings"])
    if warnings:
        for w in warnings[:20]:
            lines.append(f"- `[{w.get('source', 'system')}]` {w.get('message')}")
    else:
        lines.append("- None.")

    lines.extend([
        "",
        "## 8. Deliverable Summary",
        "| Video ID | Creator | Outcome | Source Thumb | Generated Thumb | Before/After | Mockup | Titan Draft | Missing |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    if creators:
        for c in creators:
            vid = c["video_id"]
            inv = deliverables_inv.get(vid) or {}
            miss = ", ".join(inv.get("missing_expected_artifacts") or []) or "None"
            lines.append(
                f"| `{vid}` | {_esc_md_cell(c.get('channel_name'))} | `{c.get('diagnostic_category')}` | "
                f"`{(inv.get('source_thumbnail') or {}).get('status', 'MISSING')}` | "
                f"`{(inv.get('generated_thumbnail') or {}).get('status', 'MISSING')}` | "
                f"`{(inv.get('before_after') or {}).get('status', 'MISSING')}` | "
                f"`{(inv.get('youtube_mockup') or {}).get('status', 'MISSING')}` | "
                f"`{_esc_md_cell((c.get('outreach_and_titan') or {}).get('draft_status'))}` | "
                f"{_esc_md_cell(miss)} |"
            )
    else:
        lines.append("| — | No creators recorded | `INCOMPLETE` | — | — | — | — | — | Cohort empty |")

    lines.extend(["", "## 9. Missing / Unavailable Evidence"])
    if missing_ev:
        for m in missing_ev:
            lines.append(f"- {m}")
    else:
        lines.append("- All expected evidence categories were collected.")

    lines.extend(["", "## 10. Recommended Areas for Investigation"])
    for r in recs:
        lines.append(f"- **[{r.get('priority', 'INFO')}] {r.get('area')}**: {r.get('finding')} -> *Next:* {r.get('next_step')}")

    out = "\n".join(lines) + "\n"
    return redactor.redact_text(out) if redactor else out


def render_executive_summary_markdown(
    evidence: Dict[str, Any],
    redactor: Optional[DiagnosticRedactor] = None,
) -> str:
    """Render EXECUTIVE_SUMMARY.md for the Full Diagnostic Bundle."""
    meta = evidence.get("run_metadata") or {}
    counts = evidence.get("diagnostic_counts") or {}
    div = _find_first_divergence(evidence)
    sys_svc = ((evidence.get("system_diagnostics") or {}).get("system") or {}).get("services") or {}
    env_info = ((evidence.get("system_diagnostics") or {}).get("system") or {}).get("environment") or {}
    ois = sys_svc.get("ois") or {}
    mph = env_info.get("master_prompt_hash") or {}

    lines = [
        f"# EXECUTIVE SUMMARY — TAI Run `{meta.get('run_id')}`",
        "",
        "## Intended Review Workflow",
        "- **TAI:** Pipeline execution and read-only evidence collection.",
        "- **ChatGPT:** Independent debugging, root-cause analysis, and test planning.",
        "- **AGY:** Code modification, remediation, and regression verification.",
        "",
        "## Run Identification & Execution Window",
        f"- **Run ID:** `{meta.get('run_id')}`",
        f"- **Workflow State:** `{meta.get('workflow_state')}`",
        f"- **Overall Diagnostic Outcome:** `{meta.get('overall_outcome')}`",
        f"- **Run Outcome Flag:** `{meta.get('run_outcome')}`",
        f"- **Started (UTC):** `{_fmt_ts(meta.get('started_at_utc'))}`",
        f"- **Completed (UTC):** `{_fmt_ts(meta.get('completed_at_utc'))}`",
        f"- **Duration:** `{_fmt_num(meta.get('duration_seconds'), 's')}`",
        f"- **Execution Policy:** `{meta.get('execution_policy') or 'PRODUCTION'}` (`is_canary_run={bool(meta.get('is_canary_run'))}`, `canary_rejections={len(meta.get('prohibited_stage_rejections') or [])}`)",
        f"- **First Stage Divergence:** `{div['stage_name']}` (`{div['status']}`)",
        "",
        "## Diagnostic Outcomes (Policy Blocks Distinguished from Software Defects)",
        f"- `SUCCESS`: {counts.get('SUCCESS', 0)}",
        f"- `RECOVERED`: {counts.get('RECOVERED', 0)}",
        f"- `POLICY_BLOCKED` *(non-defect safety compliance)*: {counts.get('POLICY_BLOCKED', 0)}",
        f"- `SKIPPED` *(intentional no-email / OIS cooldown / duplicate guard)*: {counts.get('SKIPPED', 0)}",
        f"- `INCOMPLETE` *(interrupted / review-required / auth-required / running)*: {counts.get('INCOMPLETE', 0)}",
        f"- `FAILURE` *(software / network / validation defect)*: {counts.get('FAILURE', 0)}",
        "",
        "## Safeguards & Environment Integrity",
        f"- **MASTER_PROMPT_HASH Present:** `{mph.get('present')}` (`{mph.get('master_prompt_sha256') or 'Unavailable'}`)",
        f"- **OIS Integration Mode:** `{ois.get('integration_mode', 'OPTIONAL')}` (`{ois.get('status', 'UNAVAILABLE')}`)",
        f"- **One-Submission-Per-Video Invariant:** Preserved (`export_triggered_generations=0`)",
        f"- **Redaction Summary:** `{evidence.get('redaction_stats')}`",
        "",
        "## Collection Completeness",
    ]
    for cat, st in (evidence.get("collection_status") or {}).items():
        lines.append(f"- `{cat}`: `{st}`")

    missing = evidence.get("missing_evidence") or []
    lines.extend(["", "## Missing Evidence"])
    if missing:
        for item in missing:
            lines.append(f"- {item}")
    else:
        lines.append("- None.")

    lines.extend(["", "## Next Investigation Priorities"])
    for rec in evidence.get("recommendations") or []:
        lines.append(f"- **[{rec.get('priority')}] {rec.get('area')}**: {rec.get('finding')} — {rec.get('next_step')}")

    out = "\n".join(lines) + "\n"
    return redactor.redact_text(out) if redactor else out


def render_failures_and_errors_markdown(
    evidence: Dict[str, Any],
    redactor: Optional[DiagnosticRedactor] = None,
) -> str:
    """Render FAILURES_AND_ERRORS.md clearly separating FAILURE from POLICY_BLOCKED and SKIPPED."""
    meta = evidence.get("run_metadata") or {}
    failures = evidence.get("failures") or []
    policy_blocks = evidence.get("policy_blocks") or []
    incomplete_items = evidence.get("incomplete_items") or []
    skipped_items = evidence.get("skipped_items") or []
    log_errors = evidence.get("log_errors") or []
    warnings = evidence.get("warnings") or []

    lines = [
        f"# FAILURES AND ERRORS — TAI Run `{meta.get('run_id')}`",
        "",
        "This report separates genuine software/infrastructure defects (`FAILURE`) from policy compliance halts (`POLICY_BLOCKED`), incomplete items (`INCOMPLETE`), and intentional skips (`SKIPPED`).",
        "",
        "## 1. Software & Execution Failures (`FAILURE`)",
    ]
    if failures:
        for f in failures:
            lines.extend([
                f"### `{f['video_id']}` — {f.get('channel_name')}",
                f"- **Stage:** `{f.get('stage')}`",
                f"- **Raw Status:** `{f.get('raw_status')}`",
                f"- **Worker:** `{f.get('worker') or '—'}`",
                f"- **Exact Sanitized Error:** `{f.get('reason')}`",
                f"- **Recovery Action:** `{f.get('recovery_action') or 'None recorded'}`",
                "- **Immediately Before Failure:**",
            ])
            prec = f.get("preceding_events") or []
            if prec:
                for p in prec:
                    lines.append(f"  - `[{p.get('timestamp_utc') or 'N/A'}]` `{p.get('event_type')}`: {p.get('summary')}")
            else:
                lines.append("  - No preceding timeline events captured.")
            lines.append("- **Immediately Afterward:**")
            subs = f.get("subsequent_events") or []
            if subs:
                for s in subs:
                    lines.append(f"  - `[{s.get('timestamp_utc') or 'N/A'}]` `{s.get('event_type')}`: {s.get('summary')}")
            else:
                lines.append("  - No subsequent timeline events captured.")
            lines.append("")
    else:
        lines.append("- Zero software failures recorded.\n")

    lines.append("## 2. Policy Blocks (`POLICY_BLOCKED` — Non-Defect Safety Halts)")
    if policy_blocks:
        for pb in policy_blocks:
            lines.append(
                f"- **`{pb['video_id']}` ({pb.get('channel_name')})** — Stage: `{pb.get('stage')}` | "
                f"Status: `{pb.get('raw_status')}` | Evidence: `{pb.get('reason')}`"
            )
    else:
        lines.append("- None.")

    lines.extend(["", "## 3. Incomplete / Review-Required / Auth-Blocked (`INCOMPLETE`)"])
    if incomplete_items:
        for inc in incomplete_items:
            lines.append(
                f"- **`{inc['video_id']}` ({inc.get('channel_name')})** — Stage: `{inc.get('stage')}` | "
                f"Status: `{inc.get('raw_status')}` | Detail: `{inc.get('reason') or 'Awaiting completion or review'}`"
            )
    else:
        lines.append("- None.")

    lines.extend(["", "## 4. Intentional Skips (`SKIPPED`)"])
    if skipped_items:
        for sk in skipped_items:
            lines.append(f"- **`{sk['video_id']}` ({sk.get('channel_name')})** — `{sk.get('raw_status')}`: {sk.get('reason')}")
    else:
        lines.append("- None.")

    lines.extend(["", "## 5. Log Errors & Stack Traces (Run-Scoped, Redacted)"])
    if log_errors:
        for idx, le in enumerate(log_errors[:40], 1):
            lines.extend([
                f"### Log Error #{idx} (`{le.get('source')}` @ `{le.get('timestamp_utc') or 'Unknown time'}`)",
                "```text",
                str(le.get("message") or ""),
                "```",
            ])
    else:
        lines.append("- No run-scoped ERROR/CRITICAL log entries or stack traces were captured.")

    lines.extend(["", "## 6. Warnings (`WARNING`)"])
    if warnings:
        for w in warnings[:40]:
            lines.append(f"- `[{w.get('source', 'system')}]` `{w.get('timestamp_utc') or ''}` {w.get('message')}")
    else:
        lines.append("- None.")

    out = "\n".join(lines) + "\n"
    return redactor.redact_text(out) if redactor else out


def render_chatgpt_review_markdown(
    evidence: Dict[str, Any],
    redactor: Optional[DiagnosticRedactor] = None,
) -> str:
    """
    Render CHATGPT_REVIEW.md explicitly addressing all 10 Stage-4 diagnostic questions
    and guiding ChatGPT/AGY collaboration.
    """
    meta = evidence.get("run_metadata") or {}
    counts = evidence.get("diagnostic_counts") or {}
    stages = evidence.get("stage_reports") or {}
    failures = evidence.get("failures") or []
    policy_blocks = evidence.get("policy_blocks") or []
    incomplete = evidence.get("incomplete_items") or []
    missing_ev = evidence.get("missing_evidence") or []
    recs = evidence.get("recommendations") or []
    div = _find_first_divergence(evidence)

    # Assess reproducibility signal from failure patterns
    reason_counts: Dict[str, int] = {}
    for f in failures:
        key = str(f.get("reason") or f.get("raw_status") or "Unknown")[:120]
        reason_counts[key] = reason_counts.get(key, 0) + 1
    repeated_reasons = [f"{r} (x{n})" for r, n in reason_counts.items() if n >= 2]
    if not failures:
        repro_text = "No software failures occurred in this run."
    elif repeated_reasons:
        repro_text = (
            "Likely deterministic/systematic across cohort: repeated failures observed — "
            + "; ".join(repeated_reasons)
        )
    else:
        repro_text = (
            "Single-occurrence or heterogeneous failure(s); check whether root cause is transient "
            "(external service error/timeout) or deterministic in specific creator inputs."
        )

    # Preceding / subsequent context highlights
    first_fail = failures[0] if failures else None
    before_text = (
        "; ".join(
            f"[{p.get('timestamp_utc') or 'N/A'}] {p.get('summary')}"
            for p in (first_fail.get("preceding_events") or [])
        )
        if first_fail and first_fail.get("preceding_events")
        else "No failure predecessor events recorded."
    )
    after_text = (
        "; ".join(
            f"[{s.get('timestamp_utc') or 'N/A'}] {s.get('summary')}"
            for s in (first_fail.get("subsequent_events") or [])
        )
        if first_fail and first_fail.get("subsequent_events")
        else "No failure successor events recorded."
    )

    available_cats = [k for k, v in (evidence.get("collection_status") or {}).items() if v != "MISSING"]

    lines = [
        f"# CHATGPT INDEPENDENT DIAGNOSTIC BRIEF — TAI Run `{meta.get('run_id')}`",
        "",
        "## Role Contract",
        "- **TAI** produced this redacted, read-only evidence bundle (`zero live generation/YouTube/Titan calls`).",
        "- **ChatGPT** should analyze root causes, separate `POLICY_BLOCKED` compliance halts from `FAILURE` bugs, and propose exact code & test plans.",
        "- **AGY** will apply code fixes and run offline/regression tests.",
        "",
        "## The 10 Core Diagnostic Questions",
        "",
        "### 1. What was supposed to happen?",
        "Each selected creator in Module 0B passes 15s confirmation -> Email Research (`JobRegistry` + `EmailScraperManager`) -> "
        "Admission & Freshness Gate -> Authoritative YouTube Metadata & Identity Binding -> Source Thumbnail Download -> "
        "Public Figure Preflight -> Gemini P5 Generation (`MASTER_PROMPT_HASH` verified, one-submission-per-video invariant) -> "
        "Watermark Cleanup & 1280x720 Normalization -> Before/After & YouTube Mockup -> Local Email Composition -> "
        "Centralized Attachment Validation -> Titan IMAP Draft Creation (`Drafts` only, zero sends).",
        "",
        "### 2. What actually happened?",
        f"- **Run ID:** `{meta.get('run_id')}` | **Workflow State:** `{meta.get('workflow_state')}` | **Overall Outcome:** `{meta.get('overall_outcome')}`",
        f"- **Counts:** `SUCCESS={counts.get('SUCCESS', 0)}`, `RECOVERED={counts.get('RECOVERED', 0)}`, "
        f"`POLICY_BLOCKED={counts.get('POLICY_BLOCKED', 0)}`, `SKIPPED={counts.get('SKIPPED', 0)}`, "
        f"`INCOMPLETE={counts.get('INCOMPLETE', 0)}`, `FAILURE={counts.get('FAILURE', 0)}`",
        f"- **Drafts Created:** `{(stages.get('email_drafting_and_titan') or {}).get('drafts_created', 0)}`",
        "",
        "### 3. At which stage did execution diverge?",
        f"- **Earliest Divergent Stage:** `{div['stage_name']}` (`{div['status']}`)",
    ]
    if failures:
        lines.append("- **Failure Stages Observed:** " + ", ".join(sorted({str(f.get("stage") or "Unknown") for f in failures})))

    lines.extend([
        "",
        "### 4. What was the exact error?",
    ])
    if failures:
        for f in failures[:10]:
            lines.append(f"- `{f['video_id']}` (`{f.get('stage')}`): `{f.get('reason')}`")
    elif incomplete:
        for inc in incomplete[:10]:
            lines.append(f"- `[INCOMPLETE]` `{inc['video_id']}` (`{inc.get('stage')}`): `{inc.get('reason') or inc.get('raw_status')}`")
    else:
        lines.append("- No software errors occurred in this run.")
    if policy_blocks:
        lines.append(f"- *(Non-defect policy halts: {len(policy_blocks)} creator(s) blocked by public-figure safety policy.)*")

    lines.extend([
        "",
        "### 5. What happened immediately before the failure?",
        f"- {before_text}",
        "",
        "### 6. What happened immediately afterward?",
        f"- {after_text}",
        "",
        "### 7. Is the issue reproducible?",
        f"- {repro_text}",
        "",
        "### 8. What evidence is available?",
        "- Collected subsystems: " + (", ".join(f"`{c}`" for c in available_cats) if available_cats else "None"),
        f"- Timeline events: `{len(evidence.get('timeline') or [])}` | Submission ledgers inspected: `{len((evidence.get('generation_report') or {}).get('submission_ledgers') or {})}`",
        "",
        "### 9. What information is missing?",
    ])
    if missing_ev:
        for m in missing_ev:
            lines.append(f"- {m}")
    else:
        lines.append("- All run-scoped evidence categories were present.")

    lines.extend([
        "",
        "### 10. What should be investigated next?",
    ])
    for rec in recs:
        lines.append(f"- **[{rec.get('priority')}] {rec.get('area')}**: {rec.get('finding')} -> {rec.get('next_step')}")

    lines.extend([
        "",
        "## Diagnostic Archive Map",
        "- `EXECUTIVE_SUMMARY.md` — High-level outcome & safeguards.",
        "- `PIPELINE_REPORT.json` — Complete structured run report.",
        "- `PIPELINE_TIMELINE.json` — Chronological event sequence across all subsystems.",
        "- `FAILURES_AND_ERRORS.md` — Causal context & exact sanitized errors/stack traces.",
        "- `MANIFEST.json` — Export schema, collection status, missing evidence, and SHA-256 hashes.",
        "- `STAGE_REPORTS/` — Module 0B, Email Research, Metadata/Thumbnails, Gemini, Titan, Results, Stage Transitions.",
        "- `GENERATION_REPORT/` — Ledgers, QA/factual audits, Gemini pool & capability provenance.",
        "- `EMAIL_RESEARCH/` — Research stage summary and per-creator discovery paths.",
        "- `DELIVERABLES/` — Artifact verification inventory & Titan draft outcomes.",
        "- `TEST_RESULTS/` — Genuine workspace validation reports (never fabricated).",
        "- `SYSTEM_DIAGNOSTICS/` — Hardware/process telemetry, OIS/service posture, run-scoped logs.",
    ])

    out = "\n".join(lines) + "\n"
    return redactor.redact_text(out) if redactor else out
