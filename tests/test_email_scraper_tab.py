"""
tests/test_email_scraper_tab.py
================================
Comprehensive test suite verifying the Email Scraper / Research tab in TAI Control Center:
- Strictly sources creators from Module 0B selection -> current TAI queue -> email research.
- Empty state when 0 creators are selected (no historical/stale leaks).
- Real-time research states: QUEUED, SEARCHING, FOUND, NOT_FOUND, RESEARCH_ERROR, AUTH_ERROR.
- Multi-source process tracking (YouTube About, Website, /contact, Socials, Verification).
- Multi-email handling with primary business verification.
- Complete API routes: GET/POST /api/email-scraper, detail modal endpoints, retry.
- UI assets verification (sidebar nav order, table, detail modal, dashboard widget).
"""

from __future__ import annotations

import json
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest

from modules.control_center.api_routes import ApiRouter
from modules.control_center.email_scraper_manager import EmailScraperManager
from modules.control_center.event_manager import EventType, get_event_manager
from modules.control_center.pipeline_manager import PipelineManager
from modules.control_center.prospecting_manager import ProspectingManager
from modules.control_center.ui_assets import CONTROL_CENTER_HTML


def test_creator_queue_preserves_research_fallback_identity():
    candidate = {
        "video_id": "A418nUWRz_M",
        "channel_name": "Brigette and Danielle",
        "channel_url": "https://www.youtube.com/@brigetteanddanielle",
        "video_title": "nyc during christmas time",
    }
    manager = SimpleNamespace(
        _lock=RLock(),
        _video_jobs={},
        _all_selected_candidates=[],
        _current_run_id="test-run",
        _generation_mode=None,
        email_scraper_mgr=SimpleNamespace(get_email_scraper_queue=lambda: {"items": [candidate]}),
        state_manager=SimpleNamespace(get_creator_pipeline_state=lambda video_id: None),
        is_pipeline_running=lambda: True,
    )

    item, = PipelineManager.get_unified_queue(manager)["items"]

    assert item["channel_name"] == candidate["channel_name"]
    assert item["channel_handle"] == "@brigetteanddanielle"
    assert item["video_title"] == candidate["video_title"]
    assert PipelineManager.get_unified_queue(manager, search_query="@BRIGETTEANDDANIELLE")["items"] == [item]
    assert PipelineManager.get_unified_queue(manager, search_query="@anotherchannel")["items"] == []


def test_titan_retry_forwards_the_validated_comparison_and_mockup(tmp_path, monkeypatch):
    vid = "A418nUWRz_M"
    qa_dir = tmp_path / "data" / "qa" / vid
    qa_dir.mkdir(parents=True)
    thumbnail = qa_dir / f"{vid}.png"
    comparison = qa_dir / "validated-comparison.png"
    mockup = qa_dir / f"{vid}_youtube_mockup.png"
    mockup.touch()
    candidate = {
        "video_id": vid,
        "channel_name": "Brigette and Danielle",
        "video_title": "nyc during christmas time",
        "email": "creator@example.com",
    }
    manager = SimpleNamespace(
        _lock=RLock(),
        _video_jobs={vid: candidate},
        _current_run_id="test-run",
        is_canary_mode=lambda: False,
        get_selected_titan_sender=lambda: "sender@example.com",
        _is_valid_email=lambda value: True,
        _update_disk_summary_draft_status=MagicMock(),
        event_manager=SimpleNamespace(publish=MagicMock()),
    )
    writer = MagicMock(return_value=SimpleNamespace(
        status="SUCCESS", draft_id="mock-draft", draft_uid="1", verified_in_mailbox=True,
    ))
    monkeypatch.setattr("modules.control_center.pipeline_manager.PROJECT_ROOT", tmp_path)
    monkeypatch.setattr("modules.stage0_lead_ingestion.get_cached_contact", lambda _: None)
    monkeypatch.setattr("modules.identity_binding_validator.validate_identity_binding", lambda **_: SimpleNamespace(is_valid=True))
    monkeypatch.setattr("modules.control_center.pipeline_manager.find_and_validate_canonical_thumbnail", lambda *_: (True, thumbnail))
    monkeypatch.setattr("modules.control_center.pipeline_manager.find_and_validate_before_after", lambda *_: ("VERIFIED", comparison, ""))
    monkeypatch.setattr("modules.email_drafter.create_titan_draft", writer)

    ok, message = PipelineManager.retry_draft(manager, vid)

    assert ok, message
    writer.assert_called_once()
    draft = writer.call_args.kwargs["input_data"]
    assert draft.generated_thumbnail_image_path == str(thumbnail)
    assert draft.before_after_image_path == str(comparison)
    assert draft.youtube_mockup_image_path == str(mockup)


@pytest.fixture
def clean_environment(tmp_path):
    """Sets up an isolated environment with temporary state files."""
    state_file = tmp_path / "module_0b_selections.json"
    cache_dir = tmp_path / "contact_discovery_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    csv_file = tmp_path / "creators.csv"

    # Initialize empty selection state
    state_file.write_text(json.dumps({
        "version": 0,
        "selected_count": 0,
        "selected_candidates": [],
        "exported_candidates": [],
    }), encoding="utf-8")

    csv_file.write_text("email,video_url\n", encoding="utf-8")

    prospecting_mgr = ProspectingManager(state_path=state_file)
    scraper_mgr = EmailScraperManager(prospecting_manager=prospecting_mgr, cache_dir=cache_dir)
    return scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file


class TestEmailScraperBackend:

    def test_empty_state_when_no_creators_selected(self, clean_environment):
        """When 0 creators selected via Module 0B, queue must be empty with zero fabricated items."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        data = scraper_mgr.get_email_scraper_queue()

        assert data["count"] == 0
        assert data["queue"] == []
        assert data["is_running"] is False
        assert data["summary"]["found"] == 0
        assert data["summary"]["not_found"] == 0
        assert data["summary"]["failed"] == 0
        assert data["summary"]["searching"] == 0
        assert data["summary"]["queued"] == 0

    def test_queue_populates_only_from_module0b_selections(self, clean_environment):
        """When Module 0B selects 2 creators, exactly those 2 creators appear in email research queue."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        # Simulate Module 0B selection
        state_file.write_text(json.dumps({
            "version": 1,
            "selected_count": 2,
            "selected_candidates": [
                {
                    "video_id": "vid_abc_01",
                    "channel_title": "Veritasium Tech",
                    "channel_name": "Veritasium Tech",
                    "title": "Why Physics Is Cool",
                    "channel_url": "https://youtube.com/@veritasium",
                },
                {
                    "video_id": "vid_xyz_02",
                    "channel_title": "Kurzgesagt Studio",
                    "channel_name": "Kurzgesagt Studio",
                    "title": "The Universe Explained",
                    "channel_url": "https://youtube.com/@kurzgesagt",
                },
            ],
            "exported_candidates": [],
        }), encoding="utf-8")

        data = scraper_mgr.get_email_scraper_queue()

        assert data["count"] == 2
        assert len(data["queue"]) == 2

        q0 = data["queue"][0]
        assert q0["video_id"] == "vid_abc_01"
        assert q0["channel_name"] == "Veritasium Tech"
        assert q0["video_title"] == "Why Physics Is Cool"
        assert q0["status"] == "QUEUED"
        assert q0["current_process"] == "Waiting in queue"

        q1 = data["queue"][1]
        assert q1["video_id"] == "vid_xyz_02"
        assert q1["channel_name"] == "Kurzgesagt Studio"
        assert q1["status"] == "QUEUED"

    def test_cached_discovery_reconciliation(self, clean_environment):
        """Persistent cache results in data/cache/contact_discovery/<video_id>.json are truthfully reflected."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        # Add 1 creator to selection
        state_file.write_text(json.dumps({
            "version": 1,
            "selected_count": 1,
            "selected_candidates": [
                {
                    "video_id": "vid_cached_01",
                    "channel_name": "3Blue1Brown",
                    "title": "Neural Networks Chapter 1",
                    "channel_url": "https://youtube.com/@3blue1brown",
                }
            ],
            "exported_candidates": [],
        }), encoding="utf-8")

        # Save cached discovery result
        cache_file = cache_dir / "vid_cached_01.json"
        cache_file.write_text(json.dumps({
            "video_id": "vid_cached_01",
            "email": "grant@3blue1brown.com",
            "all_emails": ["grant@3blue1brown.com", "press@3blue1brown.com"],
            "found_via": "Official Website",
            "website": "https://3blue1brown.com",
            "evidence": {
                "website_url": "https://3blue1brown.com",
                "contact_page_url": "https://3blue1brown.com/contact",
                "about_page_checked": True,
            },
            "channel_title": "3Blue1Brown",
        }), encoding="utf-8")

        data = scraper_mgr.get_email_scraper_queue()

        assert data["count"] == 1
        item = data["queue"][0]
        assert item["video_id"] == "vid_cached_01"
        assert item["status"] == "FOUND"
        assert item["email"] == "grant@3blue1brown.com"
        assert len(item["all_emails"]) == 2
        assert item["found_via"] == "Official Website"
        assert data["summary"]["found"] == 1

    def test_creator_detail_dossier_structure(self, clean_environment):
        """get_creator_detail builds full dossier with checklist, evidence, multiple emails, and diagnosis."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        # Add selection
        state_file.write_text(json.dumps({
            "version": 1,
            "selected_count": 1,
            "selected_candidates": [
                {
                    "video_id": "vid_dossier_01",
                    "channel_name": "Computerphile",
                    "title": "Turing Machines",
                    "channel_url": "https://youtube.com/@computerphile",
                }
            ],
            "exported_candidates": [],
        }), encoding="utf-8")

        # Cache with not found
        cache_file = cache_dir / "vid_dossier_01.json"
        cache_file.write_text(json.dumps({
            "video_id": "vid_dossier_01",
            "email": None,
            "all_emails": [],
            "found_via": None,
            "website": "https://computerphile.com",
            "evidence": {
                "website_url": "https://computerphile.com",
                "about_page_checked": True,
                "contact_pages_checked": ["https://computerphile.com/contact"],
                "bio_links": ["https://twitter.com/computerphile"],
            },
            "channel_title": "Computerphile",
        }), encoding="utf-8")

        detail = scraper_mgr.get_creator_detail("vid_dossier_01")
        assert detail is not None
        assert detail["video_id"] == "vid_dossier_01"
        assert detail["status"] == "NOT_FOUND"
        assert detail["primary_email"] is None
        assert len(detail["step_checklist"]) == 5

        # Check step labels
        labels = [s["label"] for s in detail["step_checklist"]]
        assert "YouTube About Page" in labels
        assert "Official Website Discovery" in labels
        assert "Contact / About Pages" in labels
        assert "Social & Bio Links" in labels
        assert "Email Syntax & Deliverability" in labels

    def test_failure_diagnosis_classification(self, clean_environment):
        """Distinguishes between clean NOT_FOUND, technical SEARCH_TIMEOUT, and AUTH_REQUIRED."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        # 1. Clean not found
        cache_dir.joinpath("vid_clean_01.json").write_text(json.dumps({
            "video_id": "vid_clean_01",
            "email": None,
            "evidence": {"about_page_checked": True},
        }), encoding="utf-8")
        clean_detail = scraper_mgr.get_creator_detail("vid_clean_01")
        assert clean_detail["status"] == "NOT_FOUND"

        # 2. Research technical error
        cache_dir.joinpath("vid_err_02.json").write_text(json.dumps({
            "video_id": "vid_err_02",
            "email": None,
            "error": "HTTP Connection timed out after 30s",
        }), encoding="utf-8")
        err_detail = scraper_mgr.get_creator_detail("vid_err_02")
        assert err_detail["status"] == "SEARCH_TIMEOUT"
        assert "timed out" in err_detail["failure_reason"]

        # 3. Auth gate / bot challenge
        cache_dir.joinpath("vid_auth_03.json").write_text(json.dumps({
            "video_id": "vid_auth_03",
            "email": None,
            "error": "YOUTUBE_BOT_CHALLENGE: sign in to confirm you are not a robot",
        }), encoding="utf-8")
        auth_detail = scraper_mgr.get_creator_detail("vid_auth_03")
        assert auth_detail["status"] == "AUTH_REQUIRED"
        assert "bot" in auth_detail["failure_reason"].lower()

    def test_live_research_progress_and_event_publishing(self, clean_environment):
        """Verifies progress updates publish SSE events and update live active task status."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        state_file.write_text(json.dumps({
            "version": 1,
            "selected_count": 1,
            "selected_candidates": [
                {
                    "video_id": "vid_live_01",
                    "channel_name": "Tom Scott",
                    "title": "Why This Road Is Dangerous",
                    "channel_url": "https://youtube.com/@tomscott",
                }
            ],
            "exported_candidates": [],
        }), encoding="utf-8")

        events_published = []
        event_mgr = get_event_manager()

        def _sub(ev):
            events_published.append(ev)

        event_mgr.subscribe(_sub)

        try:
            # Mock the stage0 execution to simulate discovery stages
            def mock_stage0(lead, *args, **kwargs):
                progress_callback = kwargs.get("progress_callback")
                if progress_callback:
                    progress_callback("CHECKING_ABOUT", "Searching YouTube About page", "https://youtube.com/@tomscott/about")
                    progress_callback("SEARCHING_WEBSITE", "Searching creator website", "https://tomscott.com")
                    progress_callback("VERIFYING_EMAIL", "Verifying discovered email", "tom@tomscott.com")
                    progress_callback("FOUND", "Email discovery completed", "tom@tomscott.com")
                return {
                    "video_id": lead.get("video_id"),
                    "email": "tom@tomscott.com",
                    "all_emails": ["tom@tomscott.com"],
                    "found_via": "Official Website",
                    "evidence": {"website_url": "https://tomscott.com"},
                }

            with patch("modules.control_center.email_scraper_manager.process_lead_stage0", side_effect=mock_stage0):
                ok, msg = scraper_mgr.start_research(["vid_live_01"])
                assert ok is True

                if scraper_mgr._worker_thread:
                    scraper_mgr._worker_thread.join(timeout=5.0)
                else:
                    time.sleep(0.5)

                # Verify queue updated
                data = scraper_mgr.get_email_scraper_queue()
                item = data["queue"][0]
                assert item["video_id"] == "vid_live_01"
                assert item["status"] == "FOUND"
                assert item["email"] == "tom@tomscott.com"

                # Verify SSE events were emitted
                event_types = [ev.get("event") for ev in events_published if ev.get("event")]
                assert any("EMAIL_RESEARCH" in t or "EMAIL_FOUND" in t for t in event_types)
        finally:
            event_mgr.unsubscribe(_sub)


class TestEmailScraperApiRoutes:

    def test_api_get_email_scraper_empty_and_populated(self, clean_environment, monkeypatch):
        """GET /api/email-scraper returns correct status and JSON response."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        router = ApiRouter()
        router.email_scraper_mgr = scraper_mgr

        # Empty state
        code, ctype, body = router.handle_get("/api/email-scraper", {})
        assert code == 200
        assert ctype == "application/json"
        data = json.loads(body.decode("utf-8"))
        assert data["count"] == 0
        assert data["queue"] == []

        # Populate Module 0B
        state_file.write_text(json.dumps({
            "version": 1,
            "selected_count": 1,
            "selected_candidates": [
                {
                    "video_id": "vid_api_01",
                    "channel_name": "API Creator",
                    "title": "API Testing 101",
                }
            ],
            "exported_candidates": [],
        }), encoding="utf-8")

        monkeypatch.setattr(router.pipeline_mgr, "has_active_run", lambda: True)
        code, ctype, body = router.handle_get("/api/email-scraper", {})
        assert code == 200
        data = json.loads(body.decode("utf-8"))
        assert data["count"] == 1
        assert data["queue"][0]["video_id"] == "vid_api_01"

    def test_api_get_creator_detail(self, clean_environment):
        """GET /api/email-scraper/<video_id> returns dossier detail."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        router = ApiRouter()
        router.email_scraper_mgr = scraper_mgr

        state_file.write_text(json.dumps({
            "version": 1,
            "selected_count": 1,
            "selected_candidates": [
                {
                    "video_id": "vid_detail_01",
                    "channel_name": "Detail Creator",
                    "title": "Dossier Video",
                }
            ],
            "exported_candidates": [],
        }), encoding="utf-8")

        code, ctype, body = router.handle_get("/api/email-scraper/vid_detail_01", {})
        assert code == 200
        detail = json.loads(body.decode("utf-8"))
        assert detail["video_id"] == "vid_detail_01"
        assert detail["channel_name"] == "Detail Creator"

    def test_api_post_start_and_retry(self, clean_environment):
        """POST /api/email-scraper/start and POST /api/email-scraper/<id>/retry."""
        scraper_mgr, prospecting_mgr, state_file, cache_dir, csv_file = clean_environment

        router = ApiRouter()
        router.email_scraper_mgr = scraper_mgr

        state_file.write_text(json.dumps({
            "version": 1,
            "selected_count": 1,
            "selected_candidates": [
                {
                    "video_id": "vid_ctrl_01",
                    "channel_name": "Control Test",
                    "title": "Control Video",
                }
            ],
            "exported_candidates": [],
        }), encoding="utf-8")

        with patch.object(scraper_mgr, "start_research", return_value=(True, "Started 1 research tasks")):
            code, ctype, body = router.handle_post("/api/email-scraper/start", json.dumps({}).encode("utf-8"))
            assert code == 200
            resp = json.loads(body.decode("utf-8"))
            assert resp["success"] is True

        with patch.object(scraper_mgr, "retry_creator", return_value=(True, "Retrying creator")):
            code, ctype, body = router.handle_post("/api/email-scraper/vid_ctrl_01/retry", b"{}")
            assert code == 200
            resp = json.loads(body.decode("utf-8"))
            assert resp["success"] is True


class TestEmailScraperUI:

    def test_sidebar_navigation_order(self):
        """Email Scraper navigation item must be placed between Emails and Queue."""
        html = CONTROL_CENTER_HTML

        assert "switchTab('email-scraper')" in html
        assert "Email Scraper" in html

        pos_emails = html.find("switchTab('emails')")
        pos_email_scraper = html.find("switchTab('email-scraper')")
        pos_queue = html.find("switchTab('queue')")

        assert pos_emails != -1
        assert pos_email_scraper != -1
        assert pos_queue != -1
        assert pos_emails < pos_email_scraper < pos_queue, "Email Scraper must be positioned between Emails and Queue"

    def test_email_scraper_view_panel_elements(self):
        """Verify view panel markup has live table, summary chips, empty state, and modal."""
        html = CONTROL_CENTER_HTML

        # Panel
        assert 'id="view-email-scraper"' in html

        # Summary KPIs
        assert 'id="es-summary-total"' in html
        assert 'id="es-summary-searching"' in html
        assert 'id="es-summary-found"' in html
        assert 'id="es-summary-not-found"' in html
        assert 'id="es-summary-failed"' in html

        # Table & Empty state
        assert 'id="email-scraper-table"' in html
        assert 'id="email-scraper-table-body"' in html
        assert 'id="email-scraper-empty-state"' in html
        assert "No creators selected." in html

        # Detail Modal
        assert 'id="email-research-modal"' in html
        assert 'id="es-modal-title"' in html
        assert 'id="email-modal-body"' in html

        # Dashboard integration widget
        assert 'id="card-dashboard-email-research"' in html
        assert 'id="dash-email-total"' in html
        assert 'id="dash-email-searching"' in html
        assert 'id="dash-email-found"' in html

    def test_email_scraper_javascript_handlers(self):
        """Verify javascript functions exist for rendering, filtering, modals, and SSE."""
        html = CONTROL_CENTER_HTML

        assert "loadEmailScraper" in html
        assert "filterEmailScraper" in html
        assert "renderEmailScraperTable" in html
        assert "openEmailResearchDetail" in html
        assert "closeEmailResearchModal" in html
        assert "startEmailResearch" in html
        assert "retryEmailResearch" in html
        assert "EMAIL_RESEARCH_" in html
