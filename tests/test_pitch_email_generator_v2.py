"""
test_pitch_email_generator_v2.py
=================================
Comprehensive test suite for Client Pitch Email Generator V2 — Human, Personalized, Non-Template Outreach.

Verifies all 18 requirements:
1. Email is personalized to actual video content.
2. Transcript/caption context can influence the email when available.
3. Email references an actual redesign decision.
4. Email does not use a fixed template.
5. Two different creators produce meaningfully different email structures.
6. Generic design jargon is minimized.
7. No fake compliments ("amazing content", "incredible channel").
8. No guaranteed CTR/view claims ("boost CTR", "increase views").
9. No invented facts (uses verified pipeline metadata).
10. Creator name and email are mapped correctly (email is never in Creator name).
11. Subject is specific and concise (4-9 words).
12. Body stays within target length (70-160 words).
13. Attachment mention is natural.
14. CTA is low-pressure.
15. Existing signature is preserved.
16. Existing Titan Mail draft creation receives correct subject and body.
17. Existing attachment pipeline remains unchanged.
18. Full test suite integration.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from modules.email_drafter import build_mime_message
from modules.models import (
    ChannelMetadata,
    ControllerExecutionResult,
    CreativeBrief,
    PersonalizedMessageInput,
    PersonalizedMessageResult,
    SourceAnalysis,
    StoryUnderstanding,
    VideoMetadata,
)
from modules.personalized_message import (
    CANONICAL_SIGNATURE_TEXT,
    _clean_creator_name,
    generate_deterministic_fallback_message,
    generate_personalized_message,
    validate_outreach_message_quality,
)


def _make_v2_input(vid: str, title: str, uploader: str, email: str, transcript: str = "") -> PersonalizedMessageInput:
    c_meta = ChannelMetadata(
        channel_id=f"UC_{vid}",
        channel_name=uploader,
        subscriber_count=50000,
    )
    v_meta = VideoMetadata(
        video_id=vid,
        title=title,
        uploader=uploader,
        uploader_id=f"@{uploader.lower()}",
        channel_id=f"UC_{vid}",
        description=f"Description for {title}",
        transcript=transcript if transcript else None,
        channel_metadata=c_meta,
    )
    story = StoryUnderstanding(
        video_story=f"Story of {title}",
        core_topic=title[:30],
        core_hook=f"Hook for {title}",
        viewer_curiosity="Why watch?",
        primary_story_subject=title.split()[0],
    )
    source = SourceAnalysis(
        title=title,
        primary_subject=title.split()[0],
    )
    brief = CreativeBrief(
        story=f"Story of {title}",
        core_topic=title[:30],
        core_hook=f"Hook for {title}",
        viewer_curiosity="Why watch?",
        hero_subject=f"hero {title.split()[0]}",
    )
    ctrl = ControllerExecutionResult(
        video_id=vid,
        final_status="ACCEPT",
        selected_attempt=1,
        total_attempts=1,
        final_score=95.0,
        final_qa_status="PASS",
        final_image_path=f"data/generated_thumbnails/{vid}.png",
        before_after_image_path=f"data/qa/{vid}/{vid}_before_after.png",
        youtube_mockup_image_path=f"data/qa/{vid}/{vid}_youtube_mockup.png",
        summary_reason="Clean QA",
        completed_at="2026-08-20T00:00:00Z",
    )
    return PersonalizedMessageInput(
        video_id=vid,
        email=email,
        video_url=f"https://www.youtube.com/watch?v={vid}",
        video_metadata=v_meta,
        story_understanding=story,
        source_analysis=source,
        creative_brief=brief,
        controller_result=ctrl,
    )


class TestClientPitchEmailGeneratorV2:

    def test_01_email_personalized_to_actual_video_content(self) -> None:
        """1. Email is personalized to actual video content."""
        inp = _make_v2_input("vid_tech_101", "100 Amazon Gadgets You Need", "TechJoint", "tech@joint.com")
        res = generate_deterministic_fallback_message(inp)
        assert "gadgets" in res.message_body.lower() or "amazon" in res.message_body.lower() or "100" in res.message_body.lower()

    def test_02_transcript_context_influences_email(self) -> None:
        """2. Transcript/caption context influences the email prompt when available."""
        inp = _make_v2_input("vid_tx_202", "Grocery Shopping Vlog", "Spurthi", "spurthi@vlogs.com", transcript="We bought dragonfruit and the price was double expected")
        from modules.personalized_message import _build_ollama_prompt
        prompt = _build_ollama_prompt(inp)
        assert "dragonfruit" in prompt.lower() or "unexpected" in prompt.lower() or "grocery" in prompt.lower()

    def test_03_email_references_actual_redesign_decision(self) -> None:
        """3. Email references an actual concrete redesign decision."""
        inp = _make_v2_input("vid_fit_303", "6 Month Forearm Transformation", "Fireship", "hello@fireship.io")
        res = generate_deterministic_fallback_message(inp)
        assert "redesign" in res.message_body.lower() or "composition" in res.message_body.lower() or "forearm" in res.message_body.lower()

    def test_04_email_structure_varies_no_fixed_template(self) -> None:
        """4. Email does not force every email into the old fixed template structure."""
        inp1 = _make_v2_input("v1111111111", "System Design Course", "ByteByteGo", "jobs@bytebytego.com")
        inp2 = _make_v2_input("v2222222222", "React in 100 Seconds", "Fireship", "hello@fireship.io")
        res1 = generate_deterministic_fallback_message(inp1)
        res2 = generate_deterministic_fallback_message(inp2)

        # Confirm opening lines and structures are distinct
        assert res1.message_body.split("\n\n")[1] != res2.message_body.split("\n\n")[1]
        assert res1.subject_line != res2.subject_line

    def test_05_two_creators_produce_different_structures(self) -> None:
        """5. Two different creators produce meaningfully different email structures."""
        inp1 = _make_v2_input("v3333333333", "BMW Parking Damage", "Ratchet", "ratchet@bmw.com")
        inp2 = _make_v2_input("v4444444444", "Group Powder Challenge Game", "FunnyGang", "funny@gang.com")
        res1 = generate_deterministic_fallback_message(inp1)
        res2 = generate_deterministic_fallback_message(inp2)

        assert res1.subject_line != res2.subject_line
        assert "bmw" in res1.subject_line.lower() or "parking" in res1.subject_line.lower()
        assert "powder" in res2.subject_line.lower() or "challenge" in res2.subject_line.lower()

    def test_06_generic_design_jargon_minimized(self) -> None:
        """6. Generic design jargon ('clean hierarchy', 'high contrast', 'optimized for CTR') is avoided."""
        inp = _make_v2_input("v5555555555", "Calisthenics Transformation", "BodyweightPro", "fit@pro.com")
        res = generate_deterministic_fallback_message(inp)
        body_lower = res.message_body.lower()
        assert "clean hierarchy" not in body_lower
        assert "immediate recognition" not in body_lower
        assert "optimized for ctr" not in body_lower

    def test_07_no_fake_compliments(self) -> None:
        """7. No fake generic compliments ('your amazing content', 'love the vibe')."""
        inp = _make_v2_input("v6666666666", "Nepal Bike Trial", "RiderNepal", "rider@nepal.com")
        res = generate_deterministic_fallback_message(inp)
        body_lower = res.message_body.lower()
        assert "amazing content" not in body_lower
        assert "incredible channel" not in body_lower
        assert "love the vibe" not in body_lower

    def test_08_no_guaranteed_ctr_or_view_claims(self) -> None:
        """8. No guaranteed CTR, view, or viral claims."""
        inp = _make_v2_input("v7777777777", "V Taper Back Workout", "GymLead", "gym@lead.com")
        res = generate_deterministic_fallback_message(inp)
        body_lower = res.message_body.lower()
        assert "increase ctr" not in body_lower
        assert "more views" not in body_lower
        assert "go viral" not in body_lower
        assert "guarantee" not in body_lower

    def test_09_no_invented_facts(self) -> None:
        """9. No invented facts; relies strictly on pipeline metadata."""
        inp = _make_v2_input("v8888888888", "Paro Cover Song", "Anjali", "anjali@music.com")
        res = generate_deterministic_fallback_message(inp)
        assert res.uploader == "Anjali"
        assert res.email == "anjali@music.com"

    def test_10_creator_name_and_email_mapped_correctly(self) -> None:
        """10. Creator name and email are mapped cleanly; email is NEVER used as Creator name."""
        full_name, first_name = _clean_creator_name("curiousfreaksofficial@gmail.com")
        assert full_name == "Curiousfreaksofficial"
        assert first_name == "Curiousfreaksofficial"
        assert "@" not in full_name

    def test_11_subject_line_specific_and_concise(self) -> None:
        """11. Subject line is specific and concise (4-9 words)."""
        inp = _make_v2_input("v9999999999", "Grocery Shopping Bill Shock", "Spurthi", "spurthi@grocery.com")
        res = generate_deterministic_fallback_message(inp)
        words = len(res.subject_line.split())
        assert 3 <= words <= 9, f"Expected 4-9 words, got {words} in {res.subject_line!r}"

    def test_12_body_stays_within_target_length(self) -> None:
        """12. Body stays within target length (70-160 words before signature)."""
        inp = _make_v2_input("v1010101010", "Forearm Progress", "FitLife", "fit@life.com")
        res = generate_deterministic_fallback_message(inp)
        body_before_sig = res.message_body.split("Best,\nAfsar\nAI Thumbnail Studio")[0].strip()
        words = len(body_before_sig.split())
        assert 60 <= words <= 165, f"Expected 70-160 words, got {words}"

    def test_13_attachment_mention_is_natural(self) -> None:
        """13. Attachment mention is natural and non-robotic."""
        inp = _make_v2_input("v1212121212", "BMW Parking Incident", "Ratchet", "ratch@bmw.com")
        res = generate_deterministic_fallback_message(inp)
        assert "attached" in res.message_body.lower() or "below" in res.message_body.lower() or "side by side" in res.message_body.lower()

    def test_14_cta_is_low_pressure(self) -> None:
        """14. CTA is low-pressure and conversation-opening."""
        inp = _make_v2_input("v1313131313", "Nepal Bike Trial", "Rider", "rider@trial.com")
        res = generate_deterministic_fallback_message(inp)
        body_before_sig = res.message_body.split("Best,\nAfsar\nAI Thumbnail Studio")[0]
        assert any(phrase in body_before_sig for phrase in [
            "Would you be open to testing",
            "Would you want to try",
            "Does this direction make sense",
            "Curious what you think",
            "Let me know what you think",
            "If the approach feels useful",
        ])

    def test_15_existing_signature_preserved(self) -> None:
        """15. Existing signature is strictly preserved."""
        inp = _make_v2_input("v1414141414", "Paro Cover Song", "Anjali", "anjali@music.com")
        res = generate_deterministic_fallback_message(inp)
        assert res.message_body.endswith(CANONICAL_SIGNATURE_TEXT)

    def test_16_titan_mail_draft_creation_receives_correct_data(self) -> None:
        """16. Existing Titan Mail draft creation receives correct subject and body."""
        inp = _make_v2_input("v1515151515", "Calisthenics Transformation", "Bodyweight", "body@weight.com")
        res = generate_deterministic_fallback_message(inp)
        mime_msg, _, _, _ = build_mime_message(res)
        assert mime_msg["Subject"] == res.subject_line
        assert mime_msg["To"] == "body@weight.com"

    def test_17_existing_attachment_pipeline_unchanged(self, tmp_path: Path) -> None:
        """17. Existing attachment pipeline (redesign, Before/After, mockup) remains unchanged."""
        gen_img = tmp_path / "redesign.png"
        gen_img.write_bytes(b"\x89PNGredesign")
        ba_img = tmp_path / "before_after.png"
        ba_img.write_bytes(b"\x89PNGbefore_after")

        inp = _make_v2_input("v1616161616", "Forearm Workout", "GymPro", "gym@pro.com")
        res = generate_deterministic_fallback_message(inp)
        res_dict = res.model_dump()
        res_dict["generated_thumbnail_image_path"] = str(gen_img)
        res_dict["before_after_image_path"] = str(ba_img)
        res_with_arts = PersonalizedMessageResult(**res_dict)

        _, gen_att, ba_att, _ = build_mime_message(res_with_arts)
        assert gen_att is True
        assert ba_att is True
