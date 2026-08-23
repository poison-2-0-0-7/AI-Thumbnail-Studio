"""
test_personalized_message.py
============================

Pytest suite for Module N.8 (Personalized Outreach Message Generation Module).

Coverage Targets:
1. PersonalizedMessageInput validation
2. PersonalizedMessageResult validation
3. Successful Ollama generation (mocked HTTP response)
4. Channel metadata passed to personalization
5. Creator personalization (uploader name used)
6. Video-title personalization (video title used)
7. Channel-context personalization
8. Transcript usage when present
9. Missing uploader fallback (neutral greeting "Hi there,")
10. Missing channel metadata handled gracefully
11. Ollama offline fallback (status="FALLBACK")
12. Malformed LLM response handling (status="FALLBACK")
13. Forbidden CTR claim rejection (triggers fallback)
14. Forbidden revenue claim rejection (triggers fallback)
15. Forbidden view guarantee rejection (triggers fallback)
16. Current-video artifact isolation
17. Before/After path preservation
18. YouTube mockup path preservation
19. Stale artifact protection
20. Deterministic fallback behavior
21. Input video_id preservation in result
22. Rejection of design process & action verbs ("I moved", "I changed", "I added", "I removed", "I placed", "I used")
23. Rejection of physical subject descriptions ("man with dark curly hair", "mustache", etc.)
24. Rejection of original thumbnail criticism ("lacked", "blends into", "was cluttered")
25. Verification of human pitch required elements (video reference, concept, attachments, soft CTA, sign-off)

All tests execute fully offline with zero external network or cloud dependencies.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.models import (
    ChannelMetadata,
    ControllerExecutionResult,
    CreativeBrief,
    PersonalizedMessageInput,
    PersonalizedMessageResult,
    SourceAnalysis,
    StoryUnderstanding,
    VideoMetadata,
    contains_forbidden_claim,
)
from modules.personalized_message import (
    FORBIDDEN_DESIGN_PATTERNS,
    generate_deterministic_fallback_message,
    generate_personalized_message,
    save_personalized_message,
    validate_outreach_message_quality,
)

VALID_VIDEO_ID = "eWzsmjA1vOo"
VALID_EMAIL = "spurthi@example.com"
VALID_URL = f"https://www.youtube.com/watch?v={VALID_VIDEO_ID}"


def _make_sample_input(**overrides: Any) -> PersonalizedMessageInput:
    """Helper to construct a complete, realistic PersonalizedMessageInput."""
    c_meta = ChannelMetadata(
        channel_id="UCHpyuZr94fqLTeLBGmEM0GA",
        channel_name="Spurthi Vlogs",
        channel_handle="@spurthivlogs3037",
        subscriber_count=175000,
        uploads_playlist_id="UUhpyuZr94fqLTeLBGmEM0GA",
    )

    v_meta = VideoMetadata(
        video_id=VALID_VIDEO_ID,
        title="Grocery Shopping Bill Shock in Nepal",
        uploader="Spurthi Vlogs",
        uploader_id="@spurthivlogs3037",
        channel_id="UCHpyuZr94fqLTeLBGmEM0GA",
        description="Shocking bill during grocery shopping in Nepal!",
        transcript="We went to the supermarket and the bill was completely unexpected...",
        channel_metadata=c_meta,
    )

    story = StoryUnderstanding(
        video_story="Surprise at supermarket cashier over grocery bill",
        core_topic="Grocery shopping price shock",
        core_hook="Unexpected high price at checkout",
        viewer_curiosity="How expensive was the bill?",
        primary_story_subject="Spurthi shocked at cashier counter",
    )

    source = SourceAnalysis(
        title="Grocery Shopping Bill Shock",
        primary_subject="Woman holding receipt",
        tier3_deemphasized_or_cropped=["blurry background aisle", "text clutter"],
    )

    brief = CreativeBrief(
        story="Supermarket grocery price shock",
        core_topic="Grocery shopping",
        core_hook="Cashier bill surprise",
        viewer_curiosity="Total price reaction",
        hero_subject="Shocked facial expression with bold pricing",
    )

    ctrl = ControllerExecutionResult(
        video_id=VALID_VIDEO_ID,
        final_status="ACCEPT",
        selected_attempt=1,
        total_attempts=1,
        final_score=92.0,
        final_qa_status="PASS",
        final_image_path=f"data/generated_thumbnails/{VALID_VIDEO_ID}.png",
        before_after_image_path=f"data/qa/{VALID_VIDEO_ID}/{VALID_VIDEO_ID}_before_after.png",
        youtube_mockup_image_path=f"data/qa/{VALID_VIDEO_ID}/{VALID_VIDEO_ID}_youtube_mockup.png",
        summary_reason="Pass QA criteria cleanly",
        completed_at="2026-08-17T00:00:00Z",
    )

    base = {
        "video_id": VALID_VIDEO_ID,
        "email": VALID_EMAIL,
        "video_url": VALID_URL,
        "video_metadata": v_meta,
        "story_understanding": story,
        "source_analysis": source,
        "creative_brief": brief,
        "controller_result": ctrl,
    }
    base.update(overrides)
    return PersonalizedMessageInput(**base)


class TestPersonalizedMessageModule:
    """Comprehensive unit test suite for Phase N.8 Personalized Message Module."""

    def test_01_input_model_validation(self) -> None:
        """1. Verify PersonalizedMessageInput model validation."""
        inp = _make_sample_input()
        assert inp.video_id == VALID_VIDEO_ID
        assert inp.email == VALID_EMAIL
        assert inp.video_metadata is not None
        assert inp.video_metadata.uploader == "Spurthi Vlogs"

    def test_01b_input_model_empty_fields_raises_error(self) -> None:
        """Verify empty required fields raise ValueError in input model."""
        with pytest.raises(ValueError, match="must not be empty"):
            PersonalizedMessageInput(video_id=" ", email=VALID_EMAIL, video_url=VALID_URL)

    def test_02_result_model_validation(self) -> None:
        """2. Verify PersonalizedMessageResult model validation."""
        res = PersonalizedMessageResult(
            video_id=VALID_VIDEO_ID,
            email=VALID_EMAIL,
            uploader="Spurthi Vlogs",
            video_title="Grocery Shopping Bill",
            status="SUCCESS",
            subject_line="A thumbnail idea for your Grocery Shopping Bill video",
            message_body="Hi Spurthi,\n\nI came across your Grocery Shopping Bill video and liked the concept, so I put together a thumbnail concept for it.\n\nI've attached the redesigned thumbnail along with a quick before/after and homepage preview so you can see how it could look on YouTube.\n\nJust wanted to share the idea — no pressure at all. If you like the direction, I'd be happy to work on thumbnails for a future upload. Would you be open to trying it out?\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
            personalization_signals_used=["creator_name", "video_title"],
            created_at="2026-08-17T00:00:00Z",
        )
        assert res.status == "SUCCESS"
        assert res.uploader == "Spurthi Vlogs"

    def test_03_successful_ollama_generation(self) -> None:
        """3. Verify successful Ollama structured JSON generation adhering to Human Outreach Philosophy."""
        inp = _make_sample_input()
        mock_response = {
            "message": {
                "content": json.dumps({
                    "subject_line": "A thumbnail idea for your Grocery Shopping Bill Shock in Nepal video",
                    "message_body": "Hi Spurthi,\n\nI came across your Grocery Shopping Bill Shock in Nepal video and liked the concept, so I put together a thumbnail concept for it.\n\nI've attached the redesigned thumbnail along with a quick before/after and homepage preview so you can see how it could look on YouTube.\n\nJust wanted to share the idea — no pressure at all. If you like the direction, I'd be happy to work on thumbnails for a future upload. Would you be open to trying it out?\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
                    "personalization_signals_used": ["creator_name", "video_title"]
                })
            }
        }

        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = mock_response

            res = generate_personalized_message(inp)

            assert res.status == "SUCCESS"
            assert res.video_id == VALID_VIDEO_ID
            assert "Grocery Shopping Bill" in res.subject_line
            assert "Spurthi" in res.message_body
            assert res.before_after_image_path == f"data/qa/{VALID_VIDEO_ID}/{VALID_VIDEO_ID}_before_after.png"

    def test_04_channel_metadata_passed_to_personalization(self) -> None:
        """4. Verify channel metadata handle/name is passed to prompt builder."""
        inp = _make_sample_input()
        from modules.personalized_message import _build_ollama_prompt
        prompt = _build_ollama_prompt(inp)
        assert "Spurthi Vlogs" in prompt
        assert "@spurthivlogs3037" in prompt

    def test_05_creator_personalization(self) -> None:
        """5. Verify creator name is included in fallback output."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        assert "Spurthi" in res.message_body

    def test_06_video_title_personalization(self) -> None:
        """6. Verify video title is included in fallback output and subject line."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        assert "Grocery Shopping Bill" in res.message_body or "Grocery Shopping Bill" in res.subject_line

    def test_08_channel_context_personalization(self) -> None:
        """8. Verify channel context is preserved when present."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        assert res.uploader == "Spurthi Vlogs"

    def test_09_transcript_usage(self) -> None:
        """9. Verify transcript text is included in Ollama prompt context."""
        inp = _make_sample_input()
        from modules.personalized_message import _build_ollama_prompt
        prompt = _build_ollama_prompt(inp)
        assert "unexpected" in prompt

    def test_10_transcript_fallback(self) -> None:
        """10. Verify missing transcript falls back cleanly to title and description."""
        v_meta_no_tx = VideoMetadata(
            video_id=VALID_VIDEO_ID,
            title="Nepal Supermarket Shopping",
            uploader="Spurthi Vlogs",
            uploader_id="@spurthivlogs3037",
            channel_id="UCHpyuZr94fqLTeLBGmEM0GA",
            transcript=None,
        )
        inp = _make_sample_input(video_metadata=v_meta_no_tx)
        res = generate_deterministic_fallback_message(inp)
        assert res.status == "FALLBACK"
        assert "Nepal Supermarket Shopping" in res.message_body

    def test_11_missing_uploader_fallback(self) -> None:
        """11. Verify missing uploader falls back to neutral greeting 'Hi there,'."""
        v_meta_no_up = VideoMetadata(
            video_id="unknown_vid_123",
            title="Nepal Supermarket Shopping",
            uploader="",
            uploader_id="",
            channel_id="UCHpyuZr94fqLTeLBGmEM0GA",
        )
        inp = _make_sample_input(video_id="unknown_vid_123", video_metadata=v_meta_no_up)
        res = generate_deterministic_fallback_message(inp)
        assert "Hi there," in res.message_body

    def test_12_missing_channel_metadata_handled_gracefully(self) -> None:
        """12. Missing channel_metadata in VideoMetadata is handled safely."""
        v_meta_no_cm = VideoMetadata(
            video_id=VALID_VIDEO_ID,
            title="Nepal Shopping",
            uploader="Spurthi Vlogs",
            uploader_id="@spurthivlogs3037",
            channel_id="UCHpyuZr94fqLTeLBGmEM0GA",
            channel_metadata=None,
        )
        inp = _make_sample_input(video_metadata=v_meta_no_cm)
        res = generate_deterministic_fallback_message(inp)
        assert res.status == "FALLBACK"
        assert res.uploader == "Spurthi Vlogs"

    def test_13_ollama_offline_fallback(self) -> None:
        """13. Verify Ollama network exception triggers status='FALLBACK'."""
        inp = _make_sample_input()
        with patch("requests.post", side_effect=Exception("Connection refused")):
            res = generate_personalized_message(inp)
            assert res.status == "FALLBACK"
            assert "Connection refused" in res.error_message

    def test_14_malformed_llm_response_handling(self) -> None:
        """14. Verify malformed LLM JSON response triggers status='FALLBACK'."""
        inp = _make_sample_input()
        mock_response = {
            "message": {
                "content": "NOT VALID JSON AT ALL"
            }
        }
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = mock_response

            res = generate_personalized_message(inp)
            assert res.status == "FALLBACK"
            assert "JSON" in res.error_message or "exception" in res.error_message.lower() or "malformed" in res.error_message.lower()

    def test_15_forbidden_ctr_claim_rejection(self) -> None:
        """15. Forbidden CTR claim in LLM response triggers fallback rejection."""
        inp = _make_sample_input()
        mock_response = {
            "message": {
                "content": json.dumps({
                    "subject_line": "This will increase your CTR by 50%",
                    "message_body": "Hi Spurthi,\n\nOur new thumbnail is guaranteed to boost your CTR!\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
                    "personalization_signals_used": ["ctr"]
                })
            }
        }
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = mock_response

            res = generate_personalized_message(inp)
            assert res.status == "FALLBACK"
            assert "Quality Gate" in res.error_message or "Forbidden" in res.error_message

    def test_16_forbidden_revenue_claim_rejection(self) -> None:
        """16. Forbidden revenue claim triggers fallback rejection."""
        inp = _make_sample_input()
        mock_response = {
            "message": {
                "content": json.dumps({
                    "subject_line": "Thumbnail idea",
                    "message_body": "Hi Spurthi,\n\nThis new thumbnail will boost your revenue!\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
                    "personalization_signals_used": ["revenue"]
                })
            }
        }
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = mock_response

            res = generate_personalized_message(inp)
            assert res.status == "FALLBACK"
            assert "Quality Gate" in res.error_message or "Forbidden" in res.error_message

    def test_17_forbidden_view_guarantee_rejection(self) -> None:
        """17. Forbidden view guarantee triggers fallback rejection."""
        inp = _make_sample_input()
        mock_response = {
            "message": {
                "content": json.dumps({
                    "subject_line": "Thumbnail idea",
                    "message_body": "Hi Spurthi,\n\nThis design guarantees 10x more views!\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
                    "personalization_signals_used": ["views"]
                })
            }
        }
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = mock_response

            res = generate_personalized_message(inp)
            assert res.status == "FALLBACK"
            assert "Quality Gate" in res.error_message or "Forbidden" in res.error_message

    def test_18_current_video_artifact_isolation(self) -> None:
        """18. Verify result preserves current video's artifact paths from ControllerExecutionResult."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        assert res.before_after_image_path == f"data/qa/{VALID_VIDEO_ID}/{VALID_VIDEO_ID}_before_after.png"
        assert res.youtube_mockup_image_path == f"data/qa/{VALID_VIDEO_ID}/{VALID_VIDEO_ID}_youtube_mockup.png"

    def test_19_before_after_path_preservation(self) -> None:
        """19. Verify before_after_image_path is preserved strictly."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        assert res.before_after_image_path is not None
        assert VALID_VIDEO_ID in res.before_after_image_path

    def test_20_youtube_mockup_path_preservation(self) -> None:
        """20. Verify youtube_mockup_image_path is preserved strictly."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        assert res.youtube_mockup_image_path is not None
        assert VALID_VIDEO_ID in res.youtube_mockup_image_path

    def test_21_stale_artifact_protection(self) -> None:
        """21. Controller result with missing artifact paths returns None for artifacts without errors."""
        ctrl_no_arts = ControllerExecutionResult(
            video_id=VALID_VIDEO_ID,
            final_status="ACCEPT",
            selected_attempt=1,
            total_attempts=1,
            final_score=90.0,
            final_qa_status="PASS",
            final_image_path=f"data/generated_thumbnails/{VALID_VIDEO_ID}.png",
            before_after_image_path=None,
            youtube_mockup_image_path=None,
            summary_reason="Clean pass",
            completed_at="2026-08-17T00:00:00Z",
        )
        inp = _make_sample_input(controller_result=ctrl_no_arts)
        res = generate_deterministic_fallback_message(inp)
        assert res.before_after_image_path is None
        assert res.youtube_mockup_image_path is None

    def test_22_deterministic_fallback_behavior(self) -> None:
        """22. Verify force_fallback=True invokes deterministic fallback generator directly."""
        inp = _make_sample_input()
        res = generate_personalized_message(inp, force_fallback=True)
        assert res.status == "FALLBACK"
        assert "force_fallback=True" in res.error_message

    def test_23_input_video_id_preservation(self) -> None:
        """23. Verify video_id, email, and uploader are strictly preserved in output result."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        assert res.video_id == VALID_VIDEO_ID
        assert res.email == VALID_EMAIL
        assert res.uploader == "Spurthi Vlogs"

    def test_24_save_personalized_message(self, tmp_path: Path) -> None:
        """Verify save_personalized_message persists JSON artifact cleanly to filesystem."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        out_path = save_personalized_message(res, output_dir=tmp_path)

        assert out_path.exists()
        saved_data = json.loads(out_path.read_text(encoding="utf-8"))
        assert saved_data["video_id"] == VALID_VIDEO_ID
        assert saved_data["status"] == "FALLBACK"

    # --- New Outreach Philosophy & Anti-Jargon Regression Tests ---

    def test_rejection_of_design_process_and_action_verbs(self) -> None:
        """Verify LLM messages containing design action verbs ('I moved', 'I changed', 'I added', 'I brought') are REJECTED."""
        inp = _make_sample_input()
        bad_messages = [
            "I brought him front and center and framed him with bold text behind him.",
            "I moved the subject to the center and changed the background color.",
            "I added rim lighting and removed the clutter from your thumbnail.",
            "I placed bold text behind the hero subject to create visual hierarchy.",
            "I used a contrast accent to highlight the facial expression.",
        ]
        for bad_msg in bad_messages:
            full_body = f"Hi Spurthi,\n\n{bad_msg}\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
            is_valid, errors = validate_outreach_message_quality(
                subject_line="A thumbnail idea for your video",
                message_body=full_body,
                video_title="Grocery Shopping Bill",
                uploader="Spurthi Vlogs",
            )
            assert is_valid is False, f"Message containing '{bad_msg}' should have been rejected by Quality Gate"
            assert any("Forbidden design-process" in err for err in errors)

    def test_rejection_of_physical_appearance_descriptions(self) -> None:
        """Verify LLM messages describing physical appearance ('man with dark curly hair', 'mustache', 'plain t-shirt') are REJECTED."""
        inp = _make_sample_input()
        bad_descriptions = [
            "I noticed that a man with dark curly hair and a mustache could anchor the scene.",
            "The woman with short dark hair in a plain t-shirt makes a great focal point.",
            "I saw the guy with a beard and plaid shirt in your thumbnail.",
        ]
        for bad_desc in bad_descriptions:
            full_body = f"Hi Spurthi,\n\n{bad_desc}\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
            is_valid, errors = validate_outreach_message_quality(
                subject_line="A thumbnail idea for your video",
                message_body=full_body,
                video_title="Grocery Shopping Bill",
                uploader="Spurthi Vlogs",
            )
            assert is_valid is False, f"Message containing physical description '{bad_desc}' should have been rejected"
            assert any("Forbidden design-process" in err for err in errors)

    def test_rejection_of_original_thumbnail_criticism(self) -> None:
        """Verify LLM messages criticizing the creator's existing thumbnail ('lacked', 'blends into', 'was cluttered') are REJECTED."""
        bad_criticisms = [
            "I noticed your thumbnail lacked clear visual hierarchy.",
            "In the original thumbnail, the subject blends into the background.",
            "Your existing thumbnail was cluttered and hard to read.",
        ]
        for bad_crit in bad_criticisms:
            full_body = f"Hi Spurthi,\n\n{bad_crit}\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
            is_valid, errors = validate_outreach_message_quality(
                subject_line="A thumbnail idea for your video",
                message_body=full_body,
                video_title="Grocery Shopping Bill",
                uploader="Spurthi Vlogs",
            )
            assert is_valid is False, f"Message containing criticism '{bad_crit}' should have been rejected"

    def test_presence_of_human_pitch_required_elements(self) -> None:
        """Verify generated outreach message contains video title reference, thumbnail concept mention, attachment mention, soft CTA, and sign-off."""
        inp = _make_sample_input()
        res = generate_deterministic_fallback_message(inp)
        body = res.message_body

        # 1. Video title reference
        assert "Grocery Shopping Bill Shock in Nepal" in body or "Grocery Shopping Bill" in body
        # 2. Thumbnail concept mention
        assert "thumbnail concept" in body.lower() or "thumbnail idea" in body.lower()
        # 3. Attachment mention
        assert "attached" in body.lower()
        # 4. Soft CTA question
        assert "no pressure at all" in body.lower() or "open to trying" in body.lower() or "happy to work on" in body.lower()
        # 5. Canonical sign-off
        assert body.endswith("Best,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1")
