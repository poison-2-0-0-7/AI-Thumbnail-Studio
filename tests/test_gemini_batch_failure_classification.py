from unittest.mock import Mock

from modules.gemini_clarification_workflow import ResponseClassification, classify_gemini_response
from modules.gemini_images_automation import verify_post_submission_dispatch


def test_public_figure_refusal_takes_precedence_over_follow_up_question():
    response = (
        "I can help with images of people, but I can't depict some public figures. "
        "Is there anyone else you'd like to try?"
    )

    refusal = classify_gemini_response({"latestResponseText": response})
    question = classify_gemini_response({"latestResponseText": "Is there anyone else you'd like to try?"})

    assert refusal.classification == ResponseClassification.POLICY_BLOCKED_PUBLIC_FIGURE
    assert question.classification == ResponseClassification.CLARIFICATION_QUESTION


def test_rate_limit_notice_is_reported_before_composer_fallback():
    page = Mock(url="https://gemini.google.com/images")
    page.is_closed.return_value = False
    page.locator.return_value.count.return_value = 0
    page.get_by_text.return_value.first.is_visible.return_value = True

    dispatched, message, evidence = verify_post_submission_dispatch(
        page, original_url=page.url, video_id="test_vid",
    )

    assert not dispatched
    assert "GEMINI_RATE_LIMIT" in message
    assert evidence["provider_rate_limit"] is True
