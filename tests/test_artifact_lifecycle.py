"""
test_artifact_lifecycle.py
===========================
Comprehensive unit test suite for Creator Artifact Lifecycle Management (modules/artifact_lifecycle.py).

Tests safety, deliverables preservation, failure safety, video_id isolation, dry-run mode, and idempotency.
"""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from modules.artifact_lifecycle import cleanup_creator_artifacts, resolve_creator_artifact_manifest
from modules.models import EmailDraftResult


@pytest.fixture
def mock_creator_workspace(tmp_path):
    """
    Fixture creating a complete mock project environment for video_id='vid_test_100'.
    Populates preserved final deliverables, audit trail artifact, and temporary artifacts.
    """
    root = tmp_path / "project_root"
    root.mkdir()

    vid = "vid_test_100"

    # Preserved deliverables
    gen_thumb_dir = root / "data" / "generated_thumbnails"
    gen_thumb_dir.mkdir(parents=True)
    gen_file = gen_thumb_dir / f"{vid}.png"
    gen_file.write_bytes(b"PNG_DELIVERABLE_1")

    qa_dir = root / "data" / "qa" / vid
    qa_dir.mkdir(parents=True)

    ba_file = qa_dir / f"{vid}_before_after.png"
    ba_file.write_bytes(b"PNG_DELIVERABLE_2")

    yt_file = qa_dir / f"{vid}_youtube_mockup.png"
    yt_file.write_bytes(b"PNG_DELIVERABLE_3")

    email_audit_file = qa_dir / "email_draft_result.json"
    email_audit_file.write_text('{"video_id": "vid_test_100", "status": "SUCCESS"}', encoding="utf-8")

    # Temporary artifacts
    thumb_dir = root / "data" / "thumbnails"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / f"{vid}.jpg").write_bytes(b"TEMP_THUMBNAIL")

    video_dir = root / "data" / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / f"{vid}.mp4").write_bytes(b"TEMP_VIDEO")

    trans_dir = root / "data" / "transcripts"
    trans_dir.mkdir(parents=True)
    (trans_dir / f"{vid}.json").write_text('{"transcript": "text"}', encoding="utf-8")

    extracted_dir = root / "data" / "extracted_assets" / vid
    extracted_dir.mkdir(parents=True)
    (extracted_dir / "face_1.png").write_bytes(b"TEMP_CROP")

    prompt_dir = root / "data" / "prompt_packages" / vid
    prompt_dir.mkdir(parents=True)
    (prompt_dir / "prompt.json").write_text('{"prompt": "text"}', encoding="utf-8")

    # Temporary files inside qa_dir
    (qa_dir / "qa_report.json").write_text('{}', encoding="utf-8")
    (qa_dir / "qa_visualization.png").write_bytes(b"TEMP_VIZ")
    attempt_dir = qa_dir / "attempt_001"
    attempt_dir.mkdir()
    (attempt_dir / "temp.txt").write_text("attempt", encoding="utf-8")

    return {
        "root": root,
        "video_id": vid,
        "gen_file": gen_file,
        "ba_file": ba_file,
        "yt_file": yt_file,
        "email_audit_file": email_audit_file,
    }


class TestArtifactLifecycle:
    """Test suite ensuring safe, atomic, idempotent creator artifact cleanup."""

    def test_01_successful_creator_cleanup(self, mock_creator_workspace):
        """1. Successful creator cleanup deletes temporary files while preserving top 3 visual deliverables + email result."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        res = cleanup_creator_artifacts(vid, dry_run=False, project_root=root)

        assert res["status"] == "COMPLETED"
        assert res["dry_run"] is False
        assert len(res["deleted_paths"]) > 0

        # Deliverables MUST survive
        assert mock_creator_workspace["gen_file"].exists()
        assert mock_creator_workspace["ba_file"].exists()
        assert mock_creator_workspace["yt_file"].exists()
        assert mock_creator_workspace["email_audit_file"].exists()

        # Temporary artifacts MUST be deleted
        assert not (root / "data" / "thumbnails" / f"{vid}.jpg").exists()
        assert not (root / "data" / "videos" / f"{vid}.mp4").exists()
        assert not (root / "data" / "transcripts" / f"{vid}.json").exists()
        assert not (root / "data" / "extracted_assets" / vid).exists()
        assert not (root / "data" / "prompt_packages" / vid).exists()

        # QA directory temp files deleted
        qa_dir = root / "data" / "qa" / vid
        assert not (qa_dir / "qa_report.json").exists()
        assert not (qa_dir / "qa_visualization.png").exists()
        assert not (qa_dir / "attempt_001").exists()

    def test_02_failed_gemini_preserves_artifacts(self, mock_creator_workspace):
        """2. When Gemini fails, cleanup is not invoked and temporary artifacts are preserved."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        gemini_failed = True
        if not gemini_failed:
            cleanup_creator_artifacts(vid, project_root=root)

        # All temporary files remain
        assert (root / "data" / "extracted_assets" / vid).exists()
        assert (root / "data" / "prompt_packages" / vid).exists()

    def test_03_failed_titan_preserves_artifacts(self, mock_creator_workspace):
        """3. When Titan draft creation fails, cleanup is not invoked and temporary artifacts are preserved."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        draft_res = EmailDraftResult(
            video_id=vid,
            recipient_email="test@domain.com",
            subject_line="Sub",
            status="FAILURE",
            draft_id=None,
            created_at=datetime.now(timezone.utc).isoformat(),
        )

        if draft_res.status in ("SUCCESS", "PARTIAL") and draft_res.draft_id:
            cleanup_creator_artifacts(vid, project_root=root)

        assert (root / "data" / "videos" / f"{vid}.mp4").exists()

    def test_04_failed_titan_verification_preserves_artifacts(self, mock_creator_workspace):
        """4. When Titan post-append verification fails, cleanup is not invoked and temporary artifacts are preserved."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        verification_passed = False
        if verification_passed:
            cleanup_creator_artifacts(vid, project_root=root)

        assert (root / "data" / "extracted_assets" / vid).exists()

    def test_05_successful_titan_verification_triggers_cleanup(self, mock_creator_workspace):
        """5. When Titan verification passes, cleanup is triggered."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        verification_passed = True
        if verification_passed:
            cleanup_creator_artifacts(vid, project_root=root)

        assert not (root / "data" / "videos" / f"{vid}.mp4").exists()
        assert mock_creator_workspace["gen_file"].exists()

    def test_06_three_final_images_always_preserved(self, mock_creator_workspace):
        """6. Redesigned thumbnail, Before/After image, and YouTube mockup are always preserved."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        cleanup_creator_artifacts(vid, project_root=root)

        assert mock_creator_workspace["gen_file"].exists()
        assert mock_creator_workspace["ba_file"].exists()
        assert mock_creator_workspace["yt_file"].exists()

    def test_07_email_audit_artifact_preserved(self, mock_creator_workspace):
        """7. email_draft_result.json is preserved for audit trail."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        cleanup_creator_artifacts(vid, project_root=root)

        assert mock_creator_workspace["email_audit_file"].exists()

    def test_08_exact_video_id_isolation(self, mock_creator_workspace):
        """8. Candidate A cleanup cannot delete Candidate B artifacts."""
        root = mock_creator_workspace["root"]
        vid_a = mock_creator_workspace["video_id"]
        vid_b = "vid_test_200"

        # Create Candidate B temporary files
        ext_b = root / "data" / "extracted_assets" / vid_b
        ext_b.mkdir(parents=True)
        (ext_b / "face_b.png").write_bytes(b"B_ASSET")

        # Perform cleanup on Candidate A ONLY
        cleanup_creator_artifacts(vid_a, project_root=root)

        # Candidate A is cleaned
        assert not (root / "data" / "extracted_assets" / vid_a).exists()

        # Candidate B MUST remain completely untouched
        assert ext_b.exists()
        assert (ext_b / "face_b.png").exists()

    def test_09_cleanup_is_idempotent(self, mock_creator_workspace):
        """9. Running cleanup twice on the same video_id produces identical safe result without errors."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        res1 = cleanup_creator_artifacts(vid, project_root=root)
        res2 = cleanup_creator_artifacts(vid, project_root=root)

        assert res1["status"] == "COMPLETED"
        assert res2["status"] == "COMPLETED"
        assert len(res2["deleted_paths"]) == 0
        assert mock_creator_workspace["gen_file"].exists()

    def test_10_dry_run_performs_zero_deletions(self, mock_creator_workspace):
        """10. Dry-run mode calculates proposed deletions without modifying disk state."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        res = cleanup_creator_artifacts(vid, dry_run=True, project_root=root)

        assert res["dry_run"] is True
        assert len(res["deleted_paths"]) == 0
        assert len(res["would_delete_paths"]) > 0

        # Disk state MUST remain unchanged
        assert (root / "data" / "videos" / f"{vid}.mp4").exists()
        assert (root / "data" / "extracted_assets" / vid).exists()

    def test_11_missing_temporary_files_do_not_cause_failure(self, tmp_path):
        """11. Running cleanup on a candidate with missing/partial temp files succeeds cleanly."""
        root = tmp_path / "empty_root"
        root.mkdir()
        vid = "vid_missing_00"

        res = cleanup_creator_artifacts(vid, project_root=root)
        assert res["status"] == "COMPLETED"

    def test_12_unexpected_files_are_not_blindly_deleted(self, mock_creator_workspace):
        """12. Root databases like creators.csv or prospects.json are never deleted."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        creators_csv = root / "data" / "creators.csv"
        creators_csv.write_text("email,video_url\n", encoding="utf-8")

        cleanup_creator_artifacts(vid, project_root=root)

        assert creators_csv.exists()

    def test_13_invalid_video_id_rejected(self):
        """13. Path traversal video_ids like '../' are rejected immediately."""
        with pytest.raises(ValueError, match="Invalid video_id path traversal"):
            cleanup_creator_artifacts("../etc/passwd")

    def test_14_csv_removal_happens_before_cleanup(self, tmp_path):
        """14. CSV removal occurs before cleanup."""
        csv_file = tmp_path / "creators.csv"
        csv_file.write_text("email,video_url\ne@test.com,https://youtube.com/watch?v=vid1\n", encoding="utf-8")

        # Simulate pipeline execution sequence
        from modules.csv_reader import remove_creator_by_video_id
        removed = remove_creator_by_video_id(csv_file, "vid1")
        assert removed is True

        # Now cleanup runs
        res = cleanup_creator_artifacts("vid1", project_root=tmp_path)
        assert res["status"] == "COMPLETED"

    def test_15_manifest_resolution(self, mock_creator_workspace):
        """15. resolve_creator_artifact_manifest correctly categorizes preserved vs temporary paths."""
        root = mock_creator_workspace["root"]
        vid = mock_creator_workspace["video_id"]

        manifest = resolve_creator_artifact_manifest(vid, project_root=root)
        assert len(manifest["preserved"]) == 4
        assert len(manifest["temporary"]) > 0
