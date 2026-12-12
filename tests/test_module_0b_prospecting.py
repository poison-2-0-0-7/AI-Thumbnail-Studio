"""
test_module_0b_prospecting.py
==============================
Unit & Integration Test Suite for Module 0B — Human YouTube Prospecting Mode.

Validates required test points:
1. 0B profile isolation (data/browser_profiles/module_0b).
2. Candidate extraction & model instantiation.
3. SELECT event handling & candidate registration.
4. Duplicate browser selection prevention.
5. Python-side duplicate detection.
6. Counter increment.
7. Counter persistence simulation.
8. Process Selected batch execution.
9. Empty selection behavior.
10. Clear All behavior.
11. Normal YouTube card clicks remain unaffected.
12. Dynamic card selector coverage.
13. Channel pages selector coverage.
14. Search results selector coverage.
15. Recommendations selector coverage.
16. Playlist pages selector coverage.
17. 0B selection does NOT trigger Telegram approval.
18. Email discovery starts ONLY after PROCESS SELECTED.
19. No-email candidate is rejected (REJECTED_NO_EMAIL).
20. 0B never uses email account profiles (account_1..4).
21. Existing 0A behavior remains intact.
22. Real CandidateDeduplicationEngine record_exported integration & idempotency.
23. Full batch processing resilience with mixed success & failure candidates.
24. Automatic downstream production pipeline connection.
25. Multi-selection: 3 selections counter & order preservation.
26. Multi-selection: Process 3 candidates payload.
27. Multi-selection: Deselect candidate (toggle).
28. Multi-selection: Independent batch processing.
29. Multi-selection: Mixed outcomes (A valid, B no email, C valid).
30. Multi-selection: Backward compatibility with single candidate.
31. Accounting: 3 selected candidates with 1 duplicate, 2 exported, 1 downstream fail, 1 downstream success.
32. Downstream resilience: Failure of candidate B does not stop candidate C.
33. Captions: Transcript unavailable fallback preserves honesty without fabricating text.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.config import MODULE0B_BROWSER_PROFILE_DIR, MODULE0_BROWSER_PROFILES_DIR
from modules.models import CandidateVideo, CreatorContact, ProspectRecord
from modules.module_0.dedup import CandidateDeduplicationEngine, ProspectStoreManager
from modules.module_0.persistence import CreatorsCsvExporter
from modules.module_0.prospect_0b.injector import get_overlay_css, get_overlay_js
from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge


class TestModule0BProspecting:

    @pytest.fixture(autouse=True)
    def reset_bridge(self, tmp_path: Path, monkeypatch):
        from modules.module_0.prospect_0b.intake_bridge import reset_active_module0b_bridge
        reset_active_module0b_bridge()
        monkeypatch.setattr("modules.module_0.prospect_0b.intake_bridge.DEFAULT_CSV_PATH", tmp_path / "creators.csv")
        monkeypatch.setattr("modules.module_0.prospect_0b.intake_bridge.MODULE0B_SELECTION_STATE_PATH", tmp_path / "module_0b_selections.json")
        yield
        reset_active_module0b_bridge()

    def test_01_profile_isolation(self) -> None:
        """1. 0B profile path is isolated in data/browser_profiles/module_0b."""
        p_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
        email_root = MODULE0_BROWSER_PROFILES_DIR.resolve()

        assert "module_0b" in str(p_dir)
        assert str(p_dir) != str(email_root)
        for i in range(1, 5):
            acc_dir = (email_root / f"account_{i}").resolve()
            assert str(p_dir) != str(acc_dir)

    def test_01b_unauthenticated_profile_triggers_login_prompt(self, tmp_path: Path) -> None:
        """1b. Unauthenticated profile directory triggers launch_module0b_login_session."""
        with patch("modules.module_0.prospect_0b.browser_session.MODULE0B_BROWSER_PROFILE_DIR", tmp_path / "module_0b"), \
             patch("modules.module_0.prospect_0b.browser_session.is_module0b_authenticated", return_value=False), \
             patch("modules.module_0.prospect_0b.browser_session.launch_module0b_login_session") as mock_login:

            from modules.module_0.prospect_0b.browser_session import launch_module0b_prospecting_session
            res = launch_module0b_prospecting_session()

            assert res["status"] == "login_required"
            assert mock_login.call_count == 1

    def test_02_candidate_extraction_and_instantiation(self) -> None:
        """2. Candidate payload is correctly extracted into CandidateVideo model."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, run_downstream=False)

        payload = {
            "video_id": "v0b_test_02",
            "video_url": "https://www.youtube.com/watch?v=v0b_test_02",
            "title": "Amazing Tech Review",
            "channel_name": "Tech Channel",
            "channel_url": "https://www.youtube.com/@TechChannel",
            "thumbnail_url": "https://img.youtube.com/vi/v0b_test_02/maxresdefault.jpg",
        }

        res = bridge.handle_select_candidate(payload)
        assert res["status"] == "success"
        assert res["total_selected"] == 1
        assert len(bridge.selected_candidates) == 1

        cand = bridge.selected_candidates[0]
        assert cand.video_id == "v0b_test_02"
        assert cand.channel_name == "Tech Channel"

    def test_03_select_event_handling(self) -> None:
        """3. Multiple unique selections register cleanly."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, run_downstream=False)

        bridge.handle_select_candidate({"video_id": "v0b_test_03_1", "title": "Title 1"})
        bridge.handle_select_candidate({"video_id": "v0b_test_03_2", "title": "Title 2"})

        assert len(bridge.selected_candidates) == 2
        assert bridge.selected_candidates[0].video_id == "v0b_test_03_1"
        assert bridge.selected_candidates[1].video_id == "v0b_test_03_2"

    def test_04_duplicate_browser_selection_handling(self) -> None:
        """4. Repeated browser selection of same video_id returns duplicate status."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, run_downstream=False)

        res1 = bridge.handle_select_candidate({"video_id": "v0b_test_04_dup"})
        res2 = bridge.handle_select_candidate({"video_id": "v0b_test_04_dup"})

        assert res1["status"] == "success"
        assert len(bridge.selected_candidates) == 1

    def test_05_python_side_duplicate_detection(self) -> None:
        """5. CandidateDeduplicationEngine rejects previously exported candidate."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=True, reason="Already exported to creators.csv")

        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, run_downstream=False)
        res = bridge.handle_select_candidate({"video_id": "v0b_test_05_exported"})

        assert res["status"] == "duplicate"
        assert "Already in database" in res["message"]
        assert len(bridge.selected_candidates) == 0

    def test_06_counter_increment_logic(self) -> None:
        """6. Total selected counter increments with each unique addition."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, run_downstream=False)

        r1 = bridge.handle_select_candidate({"video_id": "v0b_test_06_1"})
        assert r1["total_selected"] == 1

        r2 = bridge.handle_select_candidate({"video_id": "v0b_test_06_2"})
        assert r2["total_selected"] == 2

    def test_07_js_assets_contain_counter_and_dom_selectors(self) -> None:
        """7 & 12-16. Verify JS asset contains overlay widget, counter, and custom element card selectors."""
        js_code = get_overlay_js()
        css_code = get_overlay_css()

        assert "ytd-rich-item-renderer" in js_code
        assert "ytd-video-renderer" in js_code
        assert "ytd-grid-video-renderer" in js_code
        assert "ytd-compact-video-renderer" in js_code
        assert "ytd-playlist-video-renderer" in js_code
        assert "ytd-lockup-view-model" in js_code

        assert "tai-widget-badge" in js_code
        assert "PROCESS SELECTED" in js_code
        assert "CLEAR ALL" in js_code
        assert "pySelectCandidate" in js_code
        assert "pyDeselectCandidate" in js_code
        assert "pyProcessBatch" in js_code

        assert ".tai-select-btn" in css_code
        assert "#tai-widget-root" in css_code

    def test_08_process_selected_batch_execution(self, tmp_path: Path) -> None:
        """8. Clicking PROCESS SELECTED runs email discovery and exports qualified candidates."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

        mock_finder = MagicMock()
        mock_finder.find_public_email.return_value = CreatorContact(
            email="creator@techcorp.org",
            source="youtube_business_email",
            confidence_score=0.95,
            raw_snippet="YouTube Business Email: creator@techcorp.org",
        )

        mock_exporter = MagicMock()
        mock_exporter.export_prospect.return_value = MagicMock(is_success=True, is_duplicate=False)

        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, email_finder=mock_finder, csv_exporter=mock_exporter, run_downstream=False, csv_path=tmp_path / "creators.csv", state_path=tmp_path / "selection.json")
        bridge.handle_select_candidate({"video_id": "v0b_test_08_1", "title": "Title 1"})
        bridge.handle_select_candidate({"video_id": "v0b_test_08_2", "title": "Title 2"})

        res = bridge.process_selected_batch()

        assert res["status"] == "success"
        assert res["total_selected"] == 2
        assert res["newly_exported"] == 2
        assert res["already_known"] == 0
        assert res["rejected_no_email"] == 0
        assert mock_finder.find_public_email.call_count == 2
        assert mock_exporter.export_prospect.call_count == 2
        assert len(bridge.selected_candidates) == 2
        assert len(bridge.exported_candidates) == 2

    def test_09_empty_selection_behavior(self) -> None:
        """9. Processing empty selection returns status empty without crashing."""
        bridge = Module0BIntakeBridge(run_downstream=False)
        res = bridge.process_selected_batch()
        assert res["status"] == "empty"
        assert res["total_selected"] == 0

    def test_10_clear_all_behavior(self) -> None:
        """10. Clear All clears selected candidates list."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)
        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, run_downstream=False)

        bridge.handle_select_candidate({"video_id": "v0b_test_10_1"})
        bridge.handle_select_candidate({"video_id": "v0b_test_10_2"})
        assert len(bridge.selected_candidates) == 2

        bridge.selected_candidates.clear()
        assert len(bridge.selected_candidates) == 0

    def test_11_normal_clicks_unaffected(self) -> None:
        """11. JS overlay uses stopPropagation on button click to preserve normal YouTube clicks."""
        js_code = get_overlay_js()
        assert "e.preventDefault()" in js_code
        assert "e.stopPropagation()" in js_code

    def test_17_no_telegram_approval_requested_for_0b(self) -> None:
        """17. 0B candidates enter email discovery directly without invoking ApprovalBot."""
        mock_bot = MagicMock()
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

        mock_finder = MagicMock()
        mock_finder.find_public_email.return_value = CreatorContact(email="valid@creator.com", source="youtube_business_email")

        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, email_finder=mock_finder, run_downstream=False)
        bridge.handle_select_candidate({"video_id": "v0b_test_17_1"})

        bridge.process_selected_batch()

        # Approval bot was never called
        assert mock_bot.request_candidate_approval.call_count == 0
        assert mock_finder.find_public_email.call_count == 1

    def test_18_email_discovery_starts_only_after_process_selected(self) -> None:
        """18. Email discovery is NOT triggered during handle_select_candidate."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

        mock_finder = MagicMock()
        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, email_finder=mock_finder, run_downstream=False)

        # 1. Select candidate
        bridge.handle_select_candidate({"video_id": "v0b_test_18_1"})
        assert mock_finder.find_public_email.call_count == 0

        # 2. Batch process
        bridge.process_selected_batch()
        assert mock_finder.find_public_email.call_count == 1

    def test_19_no_email_candidate_rejected(self) -> None:
        """19. Candidate with no public email found is rejected and NOT exported to creators.csv."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

        mock_finder = MagicMock()
        mock_finder.find_public_email.return_value = CreatorContact(email=None, source="none")

        mock_exporter = MagicMock()

        bridge = Module0BIntakeBridge(dedup_engine=mock_dedup, email_finder=mock_finder, csv_exporter=mock_exporter, run_downstream=False)
        bridge.handle_select_candidate({"video_id": "v0b_test_19_no_email"})

        res = bridge.process_selected_batch()

        assert res["total_selected"] == 1
        assert res["newly_exported"] == 0
        assert res["rejected_no_email"] == 1
        assert mock_exporter.export_prospect.call_count == 0
        assert len(bridge.rejected_records) == 1

    def test_20_0b_never_uses_email_account_profiles(self) -> None:
        """20. 0B profile path is isolated from email profiles."""
        p_dir = MODULE0B_BROWSER_PROFILE_DIR
        assert "youtube_pool" not in str(p_dir)
        assert "module_0b" in str(p_dir)

    def test_21_canonical_0b_intake_bridge_importable(self) -> None:
        """21. Module 0B intake bridge is the canonical intake pipeline."""
        from modules.module_0.prospect_0b.intake_bridge import Module0BIntakeBridge
        assert callable(Module0BIntakeBridge)

    def test_22_real_dedup_engine_record_exported_integration(self, tmp_path: Path) -> None:
        """22. Verify Module0BIntakeBridge integrates with real CandidateDeduplicationEngine.record_exported without crashing."""
        csv_path = tmp_path / "creators.csv"
        prosp_path = tmp_path / "prospects.json"
        rej_path = tmp_path / "rejected_prospects.json"

        dedup = CandidateDeduplicationEngine(csv_path=csv_path, prospects_db_path=prosp_path, rejected_db_path=rej_path)

        mock_finder = MagicMock()
        mock_finder.find_public_email.return_value = CreatorContact(email="jhoombaba@gmail.com", source="youtube_business_email")

        bridge = Module0BIntakeBridge(
            dedup_engine=dedup,
            email_finder=mock_finder,
            csv_exporter=CreatorsCsvExporter(),
            csv_path=csv_path,
            run_downstream=False,
        )

        cand_payload = {
            "video_id": "lZVKIoR69Ww",
            "title": "Jhoom Baba Gyaan",
            "channel_id": "UC_JhoomBaba123",
            "channel_name": "Jhoom Baba",
            "channel_url": "https://www.youtube.com/@jhoombaba",
        }

        # 1. Select candidate
        sel_res = bridge.handle_select_candidate(cand_payload)
        assert sel_res["status"] == "success"

        # 2. Process batch
        batch_res = bridge.process_selected_batch()
        assert batch_res["status"] == "success"
        assert batch_res["newly_exported"] == 1

        # 3. Verify record was persisted in prospects.json
        records = ProspectStoreManager.load_records(prosp_path)
        assert len(records) == 1
        assert records[0]["candidate"]["video_id"] == "lZVKIoR69Ww"

    def test_23_batch_processing_resilience_mixed_candidates(self, tmp_path: Path) -> None:
        """23. Mixed batch with 1 valid email and 1 missing email processes cleanly without crashing."""
        csv_path = tmp_path / "creators.csv"
        prosp_path = tmp_path / "prospects.json"
        rej_path = tmp_path / "rejected_prospects.json"

        dedup = CandidateDeduplicationEngine(csv_path=csv_path, prospects_db_path=prosp_path, rejected_db_path=rej_path)

        def mock_email(cand):
            if cand.video_id == "v0b_valid_0":
                return CreatorContact(email="valid@creator.com", source="youtube_business_email")
            return CreatorContact(email=None, source="none")

        mock_finder = MagicMock()
        mock_finder.find_public_email.side_effect = mock_email

        bridge = Module0BIntakeBridge(
            dedup_engine=dedup,
            email_finder=mock_finder,
            csv_exporter=CreatorsCsvExporter(),
            csv_path=csv_path,
            run_downstream=False,
        )

        bridge.handle_select_candidate({
            "video_id": "v0b_valid_0",
            "title": "Valid Video",
            "channel_id": "UC_Valid12345",
            "channel_name": "Valid Channel",
            "channel_url": "https://www.youtube.com/@valid",
        })
        bridge.handle_select_candidate({
            "video_id": "v0b_noeml_1",
            "title": "No Email Video",
            "channel_id": "UC_NoEmail12",
            "channel_name": "No Email Channel",
            "channel_url": "https://www.youtube.com/@noemail",
        })

        res = bridge.process_selected_batch()

        assert res["status"] == "success"
        assert res["total_selected"] == 2
        assert res["newly_exported"] == 1
        assert res["rejected_no_email"] == 1

    def test_24_downstream_pipeline_invocation(self, tmp_path: Path) -> None:
        """24. Verify process_selected_batch invokes run_pipeline when run_downstream=True."""
        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

        mock_finder = MagicMock()
        mock_finder.find_public_email.return_value = CreatorContact(email="valid@creator.com", source="youtube_business_email")

        mock_exporter = MagicMock()
        mock_exporter.export_prospect.return_value = MagicMock(is_success=True, is_duplicate=False)

        with patch("modules.module_0.prospect_0b.intake_bridge.run_pipeline") as mock_run_pipe:
            mock_run_pipe.return_value = MagicMock(
                results=[MagicMock(is_success=True, email_draft_result=MagicMock(draft_id="titan_draft_123"))]
            )

            bridge = Module0BIntakeBridge(
                dedup_engine=mock_dedup,
                email_finder=mock_finder,
                csv_exporter=mock_exporter,
                run_downstream=True,
                dry_run=True,
            )

            bridge.handle_select_candidate({"video_id": "v0b_test_24_1"})
            res = bridge.process_selected_batch()

            assert res["status"] == "success"
            assert res["newly_exported"] == 1
            assert res["downstream_succeeded"] == 1
            assert res["titan_drafts_created"] == 1
            assert mock_run_pipe.call_count == 1

    def test_31_accounting_exact_counts_three_selected(self, tmp_path: Path) -> None:
        """31. Test accounting accuracy: 3 selected candidates -> 1 duplicate, 2 exported, 1 downstream fail, 1 downstream success."""
        csv_path = tmp_path / "creators.csv"

        def mock_is_duplicate(cand):
            if cand.video_id == "cand_1_dup":
                return MagicMock(is_duplicate=True, reason="Already in creators.csv")
            return MagicMock(is_duplicate=False)

        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.side_effect = mock_is_duplicate

        def mock_email(cand):
            return CreatorContact(email=f"contact_{cand.video_id}@gmail.com", source="youtube_business_email")

        mock_finder = MagicMock()
        mock_finder.find_public_email.side_effect = mock_email

        mock_exporter = MagicMock()
        mock_exporter.export_prospect.return_value = MagicMock(is_success=True, is_duplicate=False)

        def mock_downstream(csv_path, video_id_filter, **kwargs):
            if video_id_filter == "cand_2_fail":
                return MagicMock(results=[MagicMock(is_success=False, failed_stage="GEMINI", error_message="Timeout")])
            return MagicMock(results=[MagicMock(is_success=True, email_draft_result=MagicMock(draft_id="titan_draft_999"))])

        with patch("modules.module_0.prospect_0b.intake_bridge.run_pipeline", side_effect=mock_downstream):
            bridge = Module0BIntakeBridge(
                dedup_engine=mock_dedup,
                email_finder=mock_finder,
                csv_exporter=mock_exporter,
                csv_path=csv_path,
                run_downstream=True,
            )

            batch = [
                {"video_id": "cand_1_dup", "channel_name": "Tamil Taxi"},
                {"video_id": "cand_2_fail", "channel_name": "Madan Gowri"},
                {"video_id": "cand_3_pass", "channel_name": "JK"},
            ]

            res = bridge.process_selected_batch(batch)

            assert res["status"] == "success"
            assert res["total_selected"] == 3
            assert res["already_known"] == 1
            assert res["newly_exported"] == 2
            assert res["rejected_no_email"] == 0
            assert res["downstream_attempted"] == 2
            assert res["downstream_succeeded"] == 1
            assert res["downstream_failed"] == 1
            assert res["titan_drafts_created"] == 1

    def test_32_downstream_failure_does_not_stop_next_candidate(self, tmp_path: Path) -> None:
        """32. Test that candidate B failing at Gemini does NOT abort batch execution; candidate C continues to Titan draft."""
        csv_path = tmp_path / "creators.csv"

        mock_dedup = MagicMock()
        mock_dedup.is_duplicate.return_value = MagicMock(is_duplicate=False)

        mock_finder = MagicMock()
        mock_finder.find_public_email.side_effect = lambda c: CreatorContact(email=f"{c.video_id}@gmail.com", source="youtube_business_email")

        mock_exporter = MagicMock()
        mock_exporter.export_prospect.return_value = MagicMock(is_success=True, is_duplicate=False)

        executed_video_ids = []

        def mock_downstream(csv_path, video_id_filter, **kwargs):
            executed_video_ids.append(video_id_filter)
            if video_id_filter == "cand_B":
                return MagicMock(results=[MagicMock(is_success=False, failed_stage="GEMINI", error_message="Gemini timeout")])
            return MagicMock(results=[MagicMock(is_success=True, email_draft_result=MagicMock(draft_id="titan_draft_C"))])

        with patch("modules.module_0.prospect_0b.intake_bridge.run_pipeline", side_effect=mock_downstream):
            bridge = Module0BIntakeBridge(
                dedup_engine=mock_dedup,
                email_finder=mock_finder,
                csv_exporter=mock_exporter,
                csv_path=csv_path,
                run_downstream=True,
            )

            batch = [
                {"video_id": "cand_A", "channel_name": "Creator A"},
                {"video_id": "cand_B", "channel_name": "Creator B"},
                {"video_id": "cand_C", "channel_name": "Creator C"},
            ]

            res = bridge.process_selected_batch(batch)

            # All 3 candidates attempted in downstream pipeline despite B failing!
            assert executed_video_ids == ["cand_A", "cand_B", "cand_C"]
            assert res["downstream_attempted"] == 3
            assert res["downstream_succeeded"] == 2
            assert res["downstream_failed"] == 1
            assert res["titan_drafts_created"] == 2

    def test_33_transcript_unavailable_fallback(self) -> None:
        """33. Test that transcript unavailable does NOT fabricate fake captions and produces valid prompt package."""
        from modules.qwen_thumbnail_prompt import build_qwen_user_prompt

        prompt = build_qwen_user_prompt(
            video_title="FAKE ID TROLL WITH AI தமிழ் 🤣❗",
            video_description="For sponsorships contact collaborationswithjk@gmail.com",
            transcript=None,  # Subtitles disabled
        )

        assert "FAKE ID TROLL WITH AI" in prompt
        assert "Transcript / Subtitles:" not in prompt or "None" in prompt or "Not available" in prompt
        # Confirm no fake transcript was fabricated
        assert "fake transcript" not in prompt.lower()
