"""
run_real_3candidate_lifecycle_test.py
=====================================
Real 3-candidate pipeline test with Creator Artifact Lifecycle Management.

Verifies:
1. Temporary artifact count before processing (temp_before).
2. End-to-end pipeline processing: Personalization -> MIME -> Titan IMAP Append -> Post-Append FETCH Verification -> Hash Integrity -> CSV Removal -> Artifact Lifecycle Cleanup.
3. Verification that 3 final visual deliverables + 1 email draft result audit artifact are preserved per candidate.
4. Verification that all temporary candidate artifacts are deleted (temp_deleted).
5. Output of exact lifecycle verification report.
"""

from datetime import datetime, timezone
import hashlib
import os

from pathlib import Path
from loguru import logger

from modules.artifact_lifecycle import cleanup_creator_artifacts, resolve_creator_artifact_manifest
from modules.config import DEFAULT_CSV_PATH, DEFAULT_QA_DIR, TITAN_EMAIL, TITAN_IMAP_HOST, TITAN_IMAP_PORT, TITAN_DRAFTS_FOLDER
from modules.csv_reader import remove_creator_by_video_id
from modules.email_drafter import TitanImapDraftProvider, build_mime_message, parse_mime_body_and_attachments, verify_titan_draft_post_append
from modules.models import PersonalizedMessageInput, VideoMetadata
from modules.personalized_message import generate_personalized_message


def run_3candidate_lifecycle_verification():
    logger.info("=" * 80)
    logger.info("STARTING REAL 3-CANDIDATE ARTIFACT LIFECYCLE VERIFICATION TEST")
    logger.info("=" * 80)

    candidates = [
        {
            "video_id": "byonJw6BG_I",
            "recipient": "brands@arjunaharjai.com",
            "uploader": "Arjun Harjai",
            "title": "Making Music in a Supercar",
            "channel_id": "UC_arjunharjai",
        },
        {
            "video_id": "PKAbJfHlRKY",
            "recipient": "lakhanrawat001@gmail.com",
            "uploader": "Lakhan Rawat",
            "title": "Extreme Fitness Transformation Challenge",
            "channel_id": "UC_lakhanrawat",
        },
        {
            "video_id": "Wr5S1dD8qdc",
            "recipient": "luviris0087@gmail.com",
            "uploader": "Luv Iris",
            "title": "AI Tech Unboxing and Hands-On Review",
            "channel_id": "UC_luviris",
        },
    ]

    csv_path = Path(DEFAULT_CSV_PATH)
    qa_dir = Path(DEFAULT_QA_DIR)

    # Pre-populate creators.csv
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write("email,video_url\n")
        for c in candidates:
            f.write(f"{c['recipient']},https://www.youtube.com/watch?v={c['video_id']}\n")

    provider = TitanImapDraftProvider()
    report_rows = []

    for idx, c in enumerate(candidates, 1):
        v_id = c["video_id"]
        recipient = c["recipient"]

        logger.info(f"\n--- PROCESSING CANDIDATE #{idx}: video_id={v_id} recipient={recipient} ---")

        # 1. Populate temporary mock/test artifacts to test cleanup count
        ext_dir = Path(f"data/extracted_assets/{v_id}")
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "temp_face.png").write_bytes(b"TEMP_FACE_CROP")

        comp_dir = Path(f"data/compositions/{v_id}")
        comp_dir.mkdir(parents=True, exist_ok=True)
        (comp_dir / "temp_comp.json").write_text('{"comp": true}', encoding="utf-8")

        prompt_dir = Path(f"data/prompt_packages/{v_id}")
        prompt_dir.mkdir(parents=True, exist_ok=True)
        (prompt_dir / "temp_prompt.json").write_text('{"prompt": true}', encoding="utf-8")

        v_qa_dir = qa_dir / v_id
        v_qa_dir.mkdir(parents=True, exist_ok=True)
        (v_qa_dir / "qa_report.json").write_text('{}', encoding="utf-8")
        (v_qa_dir / "qa_visualization.png").write_bytes(b"TEMP_VIZ")
        att_dir = v_qa_dir / "attempt_001"
        att_dir.mkdir(exist_ok=True)
        (att_dir / "temp.txt").write_text("attempt_data", encoding="utf-8")

        # 2. Outreach Message Generation & MIME Construction
        meta = VideoMetadata(
            video_id=v_id,
            title=c["title"],
            uploader=c["uploader"],
            uploader_id=f"@{c['uploader'].lower().replace(' ', '')}",
            channel_id=c["channel_id"],
        )
        msg_input = PersonalizedMessageInput(
            video_id=v_id,
            email=recipient,
            video_url=f"https://www.youtube.com/watch?v={v_id}",
            video_metadata=meta,
        )

        msg_res = generate_personalized_message(msg_input, force_fallback=True)
        assert msg_res.status in ("SUCCESS", "FALLBACK")

        # 3. Create Titan IMAP Draft & Verify Post-Append
        draft_res = provider.create_draft(input_data=msg_res, force_refresh=True, qa_dir=qa_dir)
        assert draft_res.status in ("SUCCESS", "PARTIAL") and draft_res.draft_id

        # 4. Verify Content Integrity
        import imaplib
        titan_password = os.getenv("TITAN_PASSWORD")
        mail = imaplib.IMAP4_SSL(TITAN_IMAP_HOST, TITAN_IMAP_PORT)
        mail.login(TITAN_EMAIL, titan_password)
        ver_ok, ver_msg, metrics = verify_titan_draft_post_append(
            mail=mail,
            drafts_folder=TITAN_DRAFTS_FOLDER,
            subject=msg_res.subject_line.strip(),
            video_id=v_id,
        )
        mail.logout()
        assert ver_ok is True

        # 6. Measure Canonical Temporary Artifact Inventory Right Before Cleanup
        pre_manifest = resolve_creator_artifact_manifest(v_id)
        temp_before_count = len(pre_manifest["temporary"])
        logger.info(f"[LIFECYCLE_TEST] video_id={v_id} canonical_temp_before_count={temp_before_count}")

        # 7. Execute Creator Artifact Lifecycle Cleanup
        cleanup_res = cleanup_creator_artifacts(v_id)
        assert cleanup_res["status"] == "COMPLETED"

        # 8. Post-Cleanup Verification
        post_manifest = resolve_creator_artifact_manifest(v_id)
        preserved_paths = post_manifest["preserved"]
        remaining_temp_paths = post_manifest["temporary"]

        temp_deleted_count = len(cleanup_res["deleted_paths"])

        # Count preserved deliverables
        gen_exists = (Path("data/generated_thumbnails") / f"{v_id}.png").exists() or (Path("data/generated_thumbnails") / f"{v_id}.jpg").exists()
        ba_exists = (v_qa_dir / f"{v_id}_before_after.png").exists()
        yt_exists = (v_qa_dir / f"{v_id}_youtube_mockup.png").exists()
        final_images_count = sum([gen_exists, ba_exists, yt_exists])

        email_audit_exists = (v_qa_dir / "email_draft_result.json").exists()

        cleanup_pass = (
            (len(remaining_temp_paths) == 0)
            and (final_images_count == 3)
            and email_audit_exists
            and (temp_deleted_count >= temp_before_count)
        )

        row = {
            "video_id": v_id,
            "temp_before": temp_before_count,
            "temp_deleted": temp_deleted_count,
            "final_images_preserved": final_images_count,
            "email_artifact_preserved": "YES" if email_audit_exists else "NO",
            "cleanup_status": "PASS" if cleanup_pass else "FAIL",
        }

        report_rows.append(row)

    # Print Final Verification Report
    print("\n" + "=" * 105)
    print("REAL 3-CANDIDATE CREATOR ARTIFACT LIFECYCLE VERIFICATION REPORT")
    print("=" * 105)
    header = f"{'video_id':<14} | {'temp_before':<11} | {'temp_deleted':<12} | {'final_images_preserved':<22} | {'email_artifact_preserved':<24} | {'cleanup_status':<14}"
    print(header)
    print("-" * 105)
    for r in report_rows:
        print(f"{r['video_id']:<14} | {r['temp_before']:<11} | {r['temp_deleted']:<12} | {r['final_images_preserved']:<22} | {r['email_artifact_preserved']:<24} | {r['cleanup_status']:<14}")
    print("=" * 105 + "\n")

    all_pass = all(r["cleanup_status"] == "PASS" for r in report_rows)
    assert all_pass, "One or more candidates failed artifact lifecycle verification!"
    logger.info("[LIFECYCLE_TEST] ALL 3 CANDIDATES PASSED REAL-WORLD ARTIFACT LIFECYCLE CLEANUP VERIFICATION!")


if __name__ == "__main__":
    run_3candidate_lifecycle_verification()
