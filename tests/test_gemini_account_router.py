"""
tests/test_gemini_account_router.py
===================================

Comprehensive test suite verifying the Two-Account Gemini Browser Profile Router:
1. Exactly two accounts configured (ACCOUNT_1, ACCOUNT_2).
2. ACCOUNT_1 uses profile directory 1.
3. ACCOUNT_2 uses profile directory 2.
4. Deterministic round-robin selection (1 -> ACC_1, 2 -> ACC_2, 3 -> ACC_1, 4 -> ACC_2).
5. Profile paths are completely isolated (ACCOUNT_1 profile != ACCOUNT_2 profile).
6. Account runtime states transition accurately (AVAILABLE -> IN_USE -> AVAILABLE).
7. Completed generation returns account to AVAILABLE.
8. Low Creative QA score (e.g. 50 / BELOW_CREATIVE_TARGET) never switches accounts or causes regeneration.
9. Two sequential videos alternate accounts deterministically.
10. Context manager concurrency protection / failsafe release.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    DEFAULT_BROWSER_PROFILES_DIR,
)
from modules.gemini_account_router import (
    AccountRuntimeState,
    GeminiAccountConfig,
    GeminiAccountRouter,
    get_global_account_router,
    reset_global_account_router,
)
from modules.models import (
    AssetManifest,
    CreativeDimensionScore,
    CreativeJudgmentReport,
    CreativeQualityGates,
    CreativeScores,
    GeminiPromptPackage,
    QACheckDetail,
    QAReport,
    QAScores,
)
from modules.thumbnail_generation_controller import run_controlled_generation


@pytest.fixture(autouse=True)
def clean_router():
    reset_global_account_router()
    yield
    reset_global_account_router()


@pytest.fixture
def mock_workspace(tmp_path: Path):
    src = tmp_path / "source.jpg"
    Image.new("RGB", (1280, 720), color=(100, 150, 200)).save(src)

    manifest = AssetManifest(
        schema_version="1.0",
        video_id="test_vid_router",
        source_thumbnail_path=str(src),
        source_thumbnail_hash="hash_router",
        created_at="2026-08-16T00:00:00Z",
        assets=[],
    )

    pkg = GeminiPromptPackage(
        video_id="test_vid_router",
        thumbnail_path=str(src),
        video_title="Router Test Video",
        model="qwen3-vl:8b-instruct",
        prompt_version="phase24",
        gemini_prompt="Master prompt test body",
        created_at="2026-08-16T00:00:00Z",
        status="success",
    )
    pkg_path = tmp_path / "pkg.json"
    pkg_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

    return {
        "src": src,
        "manifest": manifest,
        "pkg_path": pkg_path,
        "gen_dir": tmp_path / "generated",
        "qa_dir": tmp_path / "qa",
        "profile_1": tmp_path / "browser_profiles" / "account_1",
        "profile_2": tmp_path / "browser_profiles" / "account_2",
    }


def make_dummy_qa_pass(vid: str = "test_vid_router") -> QAReport:
    return QAReport(
        schema_version="1.0",
        video_id=vid,
        source_thumbnail_path="",
        generated_thumbnail_path="",
        created_at="2026-08-16T00:00:00Z",
        overall_status="PASS",
        scores=QAScores(overall_score=92.0),
        checks={"tech": QACheckDetail(check_name="tech", status="pass", score=92.0, reason="Valid")},
        tier1_assets=[],
        warnings=[],
        failures=[],
    )


def make_dummy_creative_report(score: float, decision: str = "REGENERATE") -> CreativeJudgmentReport:
    dim = CreativeDimensionScore(score=score, weight=0.10)
    scores = CreativeScores(
        subject_dominance=dim, composition_flow=dim, scroll_stop_power=dim,
        visual_impact=dim, story_clarity=dim, typography_hierarchy=dim,
        asset_utilization=dim, background_control=dim, thumbnail_aesthetic=dim,
        mobile_readability=dim, overall_creative_score=score,
    )
    gates = CreativeQualityGates(
        subject_dominance_pass=False, composition_pass=False,
        story_clarity_pass=False, visual_impact_pass=False,
        thumbnail_aesthetic_pass=False, mobile_readability_pass=True,
        scroll_stop_pass=False, design_type_pass=False,
        no_critical_issues_pass=False, major_issues_count_pass=False,
        overall_score_pass=False, all_gates_passed=False,
    )
    return CreativeJudgmentReport(
        schema_version="1.1",
        video_id="test_vid_router",
        attempt_number=1,
        candidate_image_path="c1.png",
        source_image_path="s.jpg",
        created_at="",
        decision=decision,
        thumbnail_design_type="PROFESSIONAL_YOUTUBE_THUMBNAIL",
        scores=scores,
        quality_gates=gates,
        critical_issue_count=1,
        major_issue_count=1,
        minor_issue_count=0,
        acceptance_blockers=[f"Score {score:.1f} < 80"],
        strengths=[],
        issues=[],
        correction_priorities=[],
        creative_correction_prompt="",
    )


def test_01_router_has_exactly_two_accounts_and_isolated_profiles():
    """1. Router configures exactly two accounts with separate profile directories."""
    router = GeminiAccountRouter()
    assert len(router.accounts) == 2
    acc1 = router.get_account("ACCOUNT_1")
    acc2 = router.get_account("ACCOUNT_2")

    assert acc1 is not None
    assert acc2 is not None
    assert acc1.account_id == "ACCOUNT_1"
    assert acc2.account_id == "ACCOUNT_2"

    # Strict profile isolation
    assert acc1.profile_path != acc2.profile_path
    assert "account_1" in str(acc1.profile_path).lower()
    assert "account_2" in str(acc2.profile_path).lower()


def test_02_deterministic_round_robin_rotation():
    """2. Round robin alternates deterministically: 1->ACC_1, 2->ACC_2, 3->ACC_1, 4->ACC_2."""
    router = GeminiAccountRouter()

    a1 = router.get_next_available_account("vid_1")
    assert a1.account_id == "ACCOUNT_1"
    router.release_account("ACCOUNT_1")

    a2 = router.get_next_available_account("vid_2")
    assert a2.account_id == "ACCOUNT_2"
    router.release_account("ACCOUNT_2")

    a3 = router.get_next_available_account("vid_3")
    assert a3.account_id == "ACCOUNT_1"
    router.release_account("ACCOUNT_1")

    a4 = router.get_next_available_account("vid_4")
    assert a4.account_id == "ACCOUNT_2"
    router.release_account("ACCOUNT_2")


def test_03_account_runtime_state_transitions():
    """3. Runtime state transitions AVAILABLE -> IN_USE -> AVAILABLE."""
    router = GeminiAccountRouter()
    acc1 = router.get_account("ACCOUNT_1")
    assert acc1.runtime_state == AccountRuntimeState.AVAILABLE

    with router.acquire_account("vid_test") as acquired:
        assert acquired.account_id == "ACCOUNT_1"
        assert acquired.runtime_state == AccountRuntimeState.IN_USE

    assert acc1.runtime_state == AccountRuntimeState.AVAILABLE


def test_04_low_creative_qa_does_not_switch_account_or_regenerate(mock_workspace):
    """
    4. CRITICAL MOCK TEST:
    Video 1 uses ACCOUNT_1.
    Gemini generates, download succeeds.
    Creative QA returns low score (50.0 / REGENERATE).
    Assert:
    - Gemini generation count == 1
    - Account used == ACCOUNT_1
    - No switch to ACCOUNT_2
    - Output accepted as single generation result
    """
    ws = mock_workspace
    captured_accounts: list[str] = []
    captured_profiles: list[Path] = []

    def mock_gemini_web(output_image_path, account_id="ACCOUNT_1", browser_profile_dir=None, **kwargs):
        captured_accounts.append(account_id)
        captured_profiles.append(Path(browser_profile_dir))
        out_p = Path(output_image_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1280, 720), color="red").save(out_p)
        return True, out_p, "Success"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=mock_gemini_web), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=make_dummy_qa_pass("vid_1")), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=make_dummy_creative_report(50.0)):

        result = run_controlled_generation(
            video_id="vid_1",
            source_thumbnail_path=ws["src"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["gen_dir"],
            qa_dir=ws["qa_dir"],
            max_attempts=3,
            force_refresh=True,
            enable_qa=True,
        )

    # Exactly 1 Gemini generation occurred
    assert len(captured_accounts) == 1
    assert captured_accounts[0] == "ACCOUNT_1"
    assert "account_1" in str(captured_profiles[0]).lower()
    assert result.total_attempts == 1
    assert result.final_status == "ACCEPT"
    assert result.final_creative_score == 50.0


def test_05_sequential_controller_executions_alternate_accounts(mock_workspace):
    """
    5. Sequential controller runs alternate between ACCOUNT_1 and ACCOUNT_2.
    """
    ws = mock_workspace
    history: list[tuple[str, str, Path]] = []

    def mock_gemini_web(output_image_path, account_id="ACCOUNT_1", browser_profile_dir=None, **kwargs):
        history.append((kwargs.get("video_id", ""), account_id, Path(browser_profile_dir)))
        out_p = Path(output_image_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1280, 720), color="blue").save(out_p)
        return True, out_p, "Success"

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=mock_gemini_web), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", side_effect=lambda **kw: make_dummy_qa_pass(kw.get("video_id", "v"))), \
         patch("modules.thumbnail_generation_controller.evaluate_thumbnail_creative_quality", return_value=None):

        # Run Video 1
        res1 = run_controlled_generation(
            video_id="video_seq_1",
            source_thumbnail_path=ws["src"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["gen_dir"],
            qa_dir=ws["qa_dir"],
            force_refresh=True,
        )

        # Run Video 2
        res2 = run_controlled_generation(
            video_id="video_seq_2",
            source_thumbnail_path=ws["src"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["gen_dir"],
            qa_dir=ws["qa_dir"],
            force_refresh=True,
        )

        # Run Video 3
        res3 = run_controlled_generation(
            video_id="video_seq_3",
            source_thumbnail_path=ws["src"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["gen_dir"],
            qa_dir=ws["qa_dir"],
            force_refresh=True,
        )

        # Run Video 4
        res4 = run_controlled_generation(
            video_id="video_seq_4",
            source_thumbnail_path=ws["src"],
            prompt_package_path=ws["pkg_path"],
            asset_manifest=ws["manifest"],
            generated_dir=ws["gen_dir"],
            qa_dir=ws["qa_dir"],
            force_refresh=True,
        )

    assert [h[1] for h in history] == ["ACCOUNT_1", "ACCOUNT_2", "ACCOUNT_1", "ACCOUNT_2"]
    assert "account_1" in str(history[0][2]).lower()
    assert "account_2" in str(history[1][2]).lower()
    assert "account_1" in str(history[2][2]).lower()
    assert "account_2" in str(history[3][2]).lower()


def test_06_context_manager_exception_safety():
    """6. Exception during acquisition safely releases the account."""
    router = GeminiAccountRouter()
    acc = router.get_account("ACCOUNT_1")

    with pytest.raises(ValueError):
        with router.acquire_account("vid_err"):
            assert acc.runtime_state == AccountRuntimeState.IN_USE
            raise ValueError("Simulated network drop")

    assert acc.runtime_state == AccountRuntimeState.AVAILABLE
    assert acc.last_error == "Simulated network drop"
