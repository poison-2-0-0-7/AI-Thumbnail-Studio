from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from modules.gemini_clarification_workflow import ResponseClassification, classify_gemini_response
from modules.gemini_images_automation import submit_single_generation_request, verify_post_submission_dispatch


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


@pytest.mark.parametrize("throttled", [False, True])
def test_generation_click_is_paced_and_skipped_if_throttled(monkeypatch, throttled):
    calls = []
    button = SimpleNamespace(is_visible=lambda **_: True, click=lambda: calls.append("click"))
    page = SimpleNamespace(url="https://gemini.google.com/images", locator=lambda _: SimpleNamespace(first=button))
    gate = SimpleNamespace(acquire_submission_slot=lambda **_: calls.append("slot"))
    monkeypatch.setattr("modules.generation_v2.submission_stagger.get_submission_stagger_gate", lambda: gate)
    monkeypatch.setattr("modules.gemini_images_automation._visible_gemini_rate_limit", lambda _: throttled)
    monkeypatch.setattr("modules.gemini_images_automation.verify_post_submission_dispatch", lambda **_: (True, "accepted", {}))

    ok, message, timestamp = submit_single_generation_request(page)

    assert ok is not throttled
    assert calls == (["slot"] if throttled else ["slot", "click"])
    assert bool(timestamp) is not throttled
    if throttled:
        assert "GEMINI_RATE_LIMIT" in message
