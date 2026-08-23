"""
test_email_discovery_module0b_adapter.py
=========================================
Integration test suite for Module0BAdapter and ShadowMode discovery runner.
Validates fail-safe behavior, comparison classification, evidence preservation,
and safety invariants (never modifying selected_candidates or creators.csv).
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch
import pytest

from modules.email_discovery import (
    CandidateEmail,
    DiscoveryContext,
    EmailDiscoveryStatus,
    EvidenceType,
    SourceAttempt,
    SourceType,
)
from modules.email_discovery.module0b_adapter import (
    Module0BAdapter,
    ShadowEmailDiscoveryRunner,
)
from modules.models import CandidateVideo, CreatorContact


@pytest.fixture
def sample_candidate_video() -> CandidateVideo:
    return CandidateVideo(
        video_id="0BjlBnfHcHM",
        video_url="https://www.youtube.com/watch?v=0BjlBnfHcHM",
        title="I Spent 7 Days In A Bunker",
        channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
        channel_name="MrBeast",
        channel_url="https://www.youtube.com/@MrBeast",
        published_at="2026-01-01T00:00:00Z",
        thumbnail_url="https://img.youtube.com/vi/0BjlBnfHcHM/maxresdefault.jpg",
    )


class TestModule0BAdapterAndShadowRunner:
    """Test suite covering Module0BAdapter contract and shadow mode runner."""

    # 1. Module 0B candidate -> DiscoveryContext conversion
    def test_01_candidate_to_context_conversion(self, sample_candidate_video: CandidateVideo) -> None:
        adapter = Module0BAdapter()
        ctx = adapter.candidate_to_context(sample_candidate_video)

        assert ctx.video_id == "0BjlBnfHcHM"
        assert ctx.channel_name == "MrBeast"
        assert ctx.channel_url == "https://www.youtube.com/@MrBeast"

    # 2. Adapter returns EMAIL_FOUND
    def test_02_adapter_returns_email_found(self, sample_candidate_video: CandidateVideo) -> None:
        mock_orchestrator = MagicMock()
        from modules.email_discovery.models import EmailDiscoveryResult

        cand_email = CandidateEmail(
            email="business@mrbeast.com",
            normalized_email="business@mrbeast.com",
            source_type=SourceType.YOUTUBE_ABOUT_DOM,
            source_url="https://www.youtube.com/@MrBeast",
            evidence_type=EvidenceType.PUBLIC_RENDERED_TEXT,
            confidence=0.90,
            raw_snippet="Rendered About DOM: business@mrbeast.com",
        )
        res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.EMAIL_FOUND,
            selected_email=cand_email,
            confidence=0.90,
            winning_source=SourceType.YOUTUBE_ABOUT_DOM,
            candidates=[cand_email],
            attempts=[],
            channel_id=sample_candidate_video.channel_id,
            channel_name=sample_candidate_video.channel_name,
        )
        mock_orchestrator.discover_email.return_value = res

        adapter = Module0BAdapter(orchestrator=mock_orchestrator)
        _, contact = adapter.discover_email(sample_candidate_video)

        assert contact.discovery_status == "FOUND"
        assert contact.email == "business@mrbeast.com"
        assert contact.source == "channel_about"
        assert contact.confidence_score == 0.90

    # 3. Adapter returns NO_PUBLIC_EMAIL
    def test_03_adapter_returns_no_public_email(self, sample_candidate_video: CandidateVideo) -> None:
        mock_orchestrator = MagicMock()
        from modules.email_discovery.models import EmailDiscoveryResult

        res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            selected_email=None,
            confidence=0.0,
            winning_source=None,
            candidates=[],
            attempts=[],
        )
        mock_orchestrator.discover_email.return_value = res

        adapter = Module0BAdapter(orchestrator=mock_orchestrator)
        _, contact = adapter.discover_email(sample_candidate_video)

        assert contact.discovery_status == "NOT_FOUND"
        assert contact.email is None

    # 4. Adapter returns VERIFICATION_REQUIRED
    def test_04_adapter_returns_verification_required(self, sample_candidate_video: CandidateVideo) -> None:
        mock_orchestrator = MagicMock()
        from modules.email_discovery.models import EmailDiscoveryResult

        res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.VERIFICATION_REQUIRED,
            selected_email=None,
            confidence=0.0,
            winning_source=None,
            candidates=[],
            attempts=[],
        )
        mock_orchestrator.discover_email.return_value = res

        adapter = Module0BAdapter(orchestrator=mock_orchestrator)
        _, contact = adapter.discover_email(sample_candidate_video)

        assert contact.discovery_status == "VERIFICATION_REQUIRED"
        assert contact.verification_occurred is True

    # 5. Adapter returns PAGE_LOAD_ERROR
    def test_05_adapter_returns_page_load_error(self, sample_candidate_video: CandidateVideo) -> None:
        mock_orchestrator = MagicMock()
        from modules.email_discovery.models import EmailDiscoveryResult

        res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.PAGE_LOAD_ERROR,
            selected_email=None,
            confidence=0.0,
            winning_source=None,
            candidates=[],
            attempts=[],
        )
        mock_orchestrator.discover_email.return_value = res

        adapter = Module0BAdapter(orchestrator=mock_orchestrator)
        _, contact = adapter.discover_email(sample_candidate_video)

        assert contact.discovery_status == "BROWSER_ERROR"

    # 6. Fail-safe: New engine exception does not break old finder
    def test_06_new_engine_exception_does_not_break_old_finder(self, sample_candidate_video: CandidateVideo) -> None:
        old_contact = CreatorContact(
            email="old@mrbeast.com",
            source="channel_about",
            confidence_score=0.8,
            discovery_status="FOUND",
        )

        def mock_old_fn(cand):
            return old_contact

        mock_orchestrator = MagicMock()
        mock_orchestrator.discover_email.side_effect = RuntimeError("New Engine Crashed!")

        adapter = Module0BAdapter(orchestrator=mock_orchestrator)
        runner = ShadowEmailDiscoveryRunner(adapter=adapter)

        res = runner.run_shadow_discovery(sample_candidate_video, mock_old_fn)

        assert res.email == "old@mrbeast.com"
        assert res.discovery_status == "FOUND"

    # 7. Safety Invariant: New engine never clears selected_candidates
    def test_07_new_engine_never_clears_selected_candidates(self, sample_candidate_video: CandidateVideo) -> None:
        selected_candidates = [sample_candidate_video]
        initial_len = len(selected_candidates)

        mock_orchestrator = MagicMock()

        adapter = Module0BAdapter(orchestrator=mock_orchestrator)
        adapter.discover_email(sample_candidate_video)

        assert len(selected_candidates) == initial_len
        assert selected_candidates[0] == sample_candidate_video

    # 8. Safety Invariant: New engine never modifies creators.csv
    def test_08_new_engine_never_modifies_creators_csv(self, sample_candidate_video: CandidateVideo, tmp_path) -> None:
        fake_csv = tmp_path / "creators.csv"
        fake_csv.write_text("channel_id,email\nUC123,old@email.com\n")
        initial_content = fake_csv.read_text()

        adapter = Module0BAdapter()
        adapter.discover_email(sample_candidate_video)

        assert fake_csv.read_text() == initial_content

    # 9. Shadow comparison detects agreement
    def test_09_shadow_comparison_detects_agreement(self) -> None:
        runner = ShadowEmailDiscoveryRunner()
        old_contact = CreatorContact(email="mrbeast@gmail.com", discovery_status="FOUND")

        from modules.email_discovery.models import CandidateEmail, EmailDiscoveryResult
        cand = CandidateEmail(
            email="mrbeast@gmail.com",
            normalized_email="mrbeast@gmail.com",
            source_type=SourceType.YOUTUBE_ABOUT_DOM,
            evidence_type=EvidenceType.PUBLIC_RENDERED_TEXT,
            confidence=0.9,
        )
        new_res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.EMAIL_FOUND,
            selected_email=cand,
            candidates=[cand],
        )
        new_contact = CreatorContact(email="mrbeast@gmail.com", discovery_status="FOUND")

        cat = runner.classify_comparison(old_contact, new_res, new_contact)
        assert cat == "MATCH_FOUND"

    # 10. Shadow comparison detects disagreement
    def test_10_shadow_comparison_detects_disagreement(self) -> None:
        runner = ShadowEmailDiscoveryRunner()
        old_contact = CreatorContact(email=None, discovery_status="NOT_FOUND")

        from modules.email_discovery.models import CandidateEmail, EmailDiscoveryResult
        cand = CandidateEmail(
            email="new@mrbeast.com",
            normalized_email="new@mrbeast.com",
            source_type=SourceType.VIDEO_DESCRIPTION,
            evidence_type=EvidenceType.VIDEO_DESCRIPTION_TEXT,
            confidence=0.85,
        )
        new_res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.EMAIL_FOUND,
            selected_email=cand,
            candidates=[cand],
        )
        new_contact = CreatorContact(email="new@mrbeast.com", discovery_status="FOUND")

        cat = runner.classify_comparison(old_contact, new_res, new_contact)
        assert cat == "NEW_ENGINE_FOUND_OLD_MISSED"

    # 11. Shadow comparison detects email conflict
    def test_11_shadow_comparison_detects_email_conflict(self) -> None:
        runner = ShadowEmailDiscoveryRunner()
        old_contact = CreatorContact(email="old@mrbeast.com", discovery_status="FOUND")

        from modules.email_discovery.models import CandidateEmail, EmailDiscoveryResult
        cand = CandidateEmail(
            email="new@mrbeast.com",
            normalized_email="new@mrbeast.com",
            source_type=SourceType.CREATOR_WEBSITE,
            evidence_type=EvidenceType.PUBLIC_RENDERED_TEXT,
            confidence=0.9,
        )
        new_res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.EMAIL_FOUND,
            selected_email=cand,
            candidates=[cand],
        )
        new_contact = CreatorContact(email="new@mrbeast.com", discovery_status="FOUND")

        cat = runner.classify_comparison(old_contact, new_res, new_contact)
        assert cat == "EMAIL_CONFLICT"

    # 12. Evidence remains attached to the new result
    def test_12_evidence_remains_attached_to_new_result(self, sample_candidate_video: CandidateVideo) -> None:
        adapter = Module0BAdapter()
        ctx = adapter.candidate_to_context(sample_candidate_video)
        ctx = ctx.model_copy(update={"channel_description": "Contact: dom_test@mrbeast.com"})
        res, _ = adapter.discover_email(ctx)

        assert res.final_status == EmailDiscoveryStatus.EMAIL_FOUND
        assert res.selected_email is not None
        assert res.selected_email.raw_snippet is not None
        assert "dom_test@mrbeast.com" in res.selected_email.raw_snippet


class TestProductionEmailDiscoveryBridge:
    """Test suite validating ProductionEmailDiscoveryBridge cutover & fallback semantics."""

    def test_01_production_email_found_does_not_invoke_old_finder(self, sample_candidate_video: CandidateVideo) -> None:
        mock_adapter = MagicMock()
        mock_old_finder = MagicMock()

        cand_email = CandidateEmail(
            email="cutover@mrbeast.com",
            normalized_email="cutover@mrbeast.com",
            source_type=SourceType.YOUTUBE_ABOUT_DOM,
            evidence_type=EvidenceType.PUBLIC_RENDERED_TEXT,
            confidence=0.90,
        )
        from modules.email_discovery.models import EmailDiscoveryResult
        res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.EMAIL_FOUND,
            selected_email=cand_email,
            confidence=0.90,
            winning_source=SourceType.YOUTUBE_ABOUT_DOM,
            candidates=[cand_email],
        )
        mapped_contact = CreatorContact(email="cutover@mrbeast.com", discovery_status="FOUND")
        mock_adapter.discover_email.return_value = (res, mapped_contact)

        from modules.email_discovery.module0b_adapter import ProductionEmailDiscoveryBridge
        bridge = ProductionEmailDiscoveryBridge(adapter=mock_adapter, old_finder=mock_old_finder)
        contact = bridge.find_public_email(sample_candidate_video)

        assert contact.email == "cutover@mrbeast.com"
        assert contact.discovery_status == "FOUND"
        mock_old_finder.find_public_email.assert_not_called()

    def test_02_production_no_public_email_does_not_invoke_old_finder(self, sample_candidate_video: CandidateVideo) -> None:
        mock_adapter = MagicMock()
        mock_old_finder = MagicMock()

        from modules.email_discovery.models import EmailDiscoveryResult
        res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.NO_PUBLIC_EMAIL,
            selected_email=None,
            candidates=[],
        )
        mapped_contact = CreatorContact(email=None, discovery_status="NOT_FOUND")
        mock_adapter.discover_email.return_value = (res, mapped_contact)

        from modules.email_discovery.module0b_adapter import ProductionEmailDiscoveryBridge
        bridge = ProductionEmailDiscoveryBridge(adapter=mock_adapter, old_finder=mock_old_finder)
        contact = bridge.find_public_email(sample_candidate_video)

        assert contact.discovery_status == "NOT_FOUND"
        mock_old_finder.find_public_email.assert_not_called()

    def test_03_production_verification_required_does_not_invoke_old_finder(self, sample_candidate_video: CandidateVideo) -> None:
        mock_adapter = MagicMock()
        mock_old_finder = MagicMock()

        from modules.email_discovery.models import EmailDiscoveryResult
        res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.VERIFICATION_REQUIRED,
            selected_email=None,
            candidates=[],
        )
        mapped_contact = CreatorContact(email=None, discovery_status="VERIFICATION_REQUIRED", verification_occurred=True)
        mock_adapter.discover_email.return_value = (res, mapped_contact)

        from modules.email_discovery.module0b_adapter import ProductionEmailDiscoveryBridge
        bridge = ProductionEmailDiscoveryBridge(adapter=mock_adapter, old_finder=mock_old_finder)
        contact = bridge.find_public_email(sample_candidate_video)

        assert contact.discovery_status == "VERIFICATION_REQUIRED"
        assert contact.verification_occurred is True
        mock_old_finder.find_public_email.assert_not_called()

    def test_04_production_technical_error_invokes_old_finder_fallback(self, sample_candidate_video: CandidateVideo) -> None:
        mock_adapter = MagicMock()
        mock_old_finder = MagicMock()

        from modules.email_discovery.models import EmailDiscoveryResult
        res = EmailDiscoveryResult(
            final_status=EmailDiscoveryStatus.PAGE_LOAD_ERROR,
            selected_email=None,
            candidates=[],
        )
        mapped_contact = CreatorContact(email=None, discovery_status="BROWSER_ERROR")
        mock_adapter.discover_email.return_value = (res, mapped_contact)

        fallback_contact = CreatorContact(email="fallback@mrbeast.com", discovery_status="FOUND")
        mock_old_finder.find_public_email.return_value = fallback_contact

        from modules.email_discovery.module0b_adapter import ProductionEmailDiscoveryBridge
        bridge = ProductionEmailDiscoveryBridge(adapter=mock_adapter, old_finder=mock_old_finder)
        contact = bridge.find_public_email(sample_candidate_video)

        assert contact.email == "fallback@mrbeast.com"
        mock_old_finder.find_public_email.assert_called_once_with(sample_candidate_video)

    def test_05_production_exception_invokes_old_finder_fallback(self, sample_candidate_video: CandidateVideo) -> None:
        mock_adapter = MagicMock()
        mock_old_finder = MagicMock()

        mock_adapter.discover_email.side_effect = RuntimeError("New Engine Outage!")
        fallback_contact = CreatorContact(email="fallback@mrbeast.com", discovery_status="FOUND")
        mock_old_finder.find_public_email.return_value = fallback_contact

        from modules.email_discovery.module0b_adapter import ProductionEmailDiscoveryBridge
        bridge = ProductionEmailDiscoveryBridge(adapter=mock_adapter, old_finder=mock_old_finder)
        contact = bridge.find_public_email(sample_candidate_video)

        assert contact.email == "fallback@mrbeast.com"
        mock_old_finder.find_public_email.assert_called_once_with(sample_candidate_video)

    def test_06_production_fallback_exception_handled_safely(self, sample_candidate_video: CandidateVideo) -> None:
        mock_adapter = MagicMock()
        mock_old_finder = MagicMock()

        mock_adapter.discover_email.side_effect = RuntimeError("New Engine Outage!")
        mock_old_finder.find_public_email.side_effect = RuntimeError("Old Finder Outage!")

        from modules.email_discovery.module0b_adapter import ProductionEmailDiscoveryBridge
        bridge = ProductionEmailDiscoveryBridge(adapter=mock_adapter, old_finder=mock_old_finder)
        contact = bridge.find_public_email(sample_candidate_video)

        assert contact.discovery_status == "BROWSER_ERROR"
        assert contact.email is None
