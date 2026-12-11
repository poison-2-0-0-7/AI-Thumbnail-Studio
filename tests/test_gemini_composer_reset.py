from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from modules import gemini_account_router as accounts
from modules import gemini_images_automation as images


@pytest.mark.parametrize(
    ("final_dom", "reset_detected"),
    [
        ({"isEmpty": True, "textLen": 0, "chipCount": 0, "composerScoped": True}, True),
        ({"isEmpty": True, "textLen": 0, "chipCount": 0, "composerScoped": False}, False),
        ({"isEmpty": False, "textLen": 140, "chipCount": 1, "composerScoped": True}, False),
    ],
)
def test_send_reset_requires_a_real_empty_landing_composer(monkeypatch, final_dom, reset_detected):
    page = SimpleNamespace(url="https://gemini.google.com/images")
    listeners = {}
    page.on = listeners.__setitem__

    def remove_listener(event, listener):
        assert listeners.pop(event) is listener

    page.remove_listener = remove_listener

    def click_send():
        page.url = "https://gemini.google.com/app"
        post = SimpleNamespace(method="POST", resource_type="fetch")
        listeners["response"](SimpleNamespace(
            request=post, url="https://gemini.google.com/example?private=query", status=403,
        ))
        listeners["response"](SimpleNamespace(
            request=post, url="https://other.example/example", status=200,
        ))

    click = Mock(side_effect=click_send)
    button = SimpleNamespace(is_visible=lambda **_: True, click=click, count=lambda: 0)
    page.locator = lambda _: SimpleNamespace(first=button, count=button.count)
    monkeypatch.setattr(images, "inspect_composer_readiness", lambda *_args, **_kw: (
        True, "", {"domEvaluated": True},
    ))
    monkeypatch.setattr(images, "_inspect_composer_dispatch_dom", lambda _: {
        **final_dom, "domEvaluated": True,
    })
    monkeypatch.setattr(images, "_visible_gemini_rate_limit", lambda _: False)
    monkeypatch.setattr(
        "modules.generation_v2.submission_stagger.get_submission_stagger_gate",
        lambda: SimpleNamespace(acquire_submission_slot=lambda **_: None),
    )

    evidence = {}
    ok, _, _ = images.submit_single_generation_request(
        page, require_attachment=True, verification_timeout_seconds=0, outcome_evidence=evidence,
    )

    click.assert_called_once_with()
    assert not ok
    assert evidence["composer_ready_before_send"]
    assert evidence["send_response_statuses"] == [("POST", 403)]
    assert not listeners
    assert bool(evidence.get("empty_composer_reset")) is reset_detected


def test_send_reset_holds_profile_for_the_current_batch_only(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "recover_incomplete_release_transactions", Mock())
    monkeypatch.setattr(accounts, "get_quarantined_accounts", dict)
    monkeypatch.setattr(accounts, "_load_persisted_capability_states", dict)
    monkeypatch.setattr(accounts, "_load_operator_release_metadata", lambda: (set(), {}, {}))
    monkeypatch.setattr(accounts, "check_profile_google_auth_cookies", lambda _: (True, "fixture"))
    monkeypatch.setattr(accounts, "is_account_quarantined", lambda _: (False, None))
    peersha = accounts.GeminiAccountConfig(
        account_id="ACCOUNT_4", profile_path=tmp_path / "account_4",
        health_state=accounts.AccountHealthState.HEALTHY,
    )
    other = accounts.GeminiAccountConfig(
        account_id="ACCOUNT_2", profile_path=tmp_path / "account_2",
        health_state=accounts.AccountHealthState.HEALTHY,
    )
    router = accounts.GeminiAccountRouter(accounts=[peersha, other])

    first = accounts.CreatorAccountSession("first", router=router, run_id="batch-a")
    assert first.acquire_initial()[0] == "ACCOUNT_4"
    router.hold_account_after_composer_reset("ACCOUNT_4", "batch-a", "first")
    assert peersha.runtime_state == accounts.AccountRuntimeState.IN_USE
    first.release_all()

    for account_id in (None, "ACCOUNT_4"):
        following = accounts.CreatorAccountSession("following", router=router, run_id="batch-a")
        assert following.acquire_initial(account_id=account_id)[0] == "ACCOUNT_2"
        following.release_all()

    pinned = accounts.CreatorAccountSession("pinned", router=router, run_id="batch-a")
    with pytest.raises(accounts.NoHealthyGeminiAccountsError, match="empty-composer reset"):
        pinned.acquire_initial(account_id="ACCOUNT_4", allow_failover=False)
    with pytest.raises(accounts.NoHealthyGeminiAccountsError, match="empty-composer reset"):
        pinned.acquire_initial(browser_profile_dir=peersha.profile_path, allow_failover=False)

    fresh = accounts.CreatorAccountSession("fresh", router=router, run_id="batch-b")
    assert fresh.acquire_initial(account_id="ACCOUNT_4", allow_failover=False)[0] == "ACCOUNT_4"
    fresh.release_all()


def test_app_probe_waits_for_mode_picker_before_composer_mounts(monkeypatch):
    page = SimpleNamespace(url="https://gemini.google.com/app", content=Mock(return_value="<html></html>"))
    composer = SimpleNamespace(
        status=images.ComposerReadinessStatus.READY,
        diagnostics={},
        mode_picker_visible=False,
        ready=False,
        upload_visible=False,
    )
    monkeypatch.setattr(images, "inspect_composer_readiness_state", lambda _: composer)

    def mount_picker(*_args, **_kwargs):
        page.content.assert_not_called()
        composer.mode_picker_visible = True
        composer.ready = True

    wait_for_picker = Mock(side_effect=mount_picker)
    monkeypatch.setattr(images, "_find_scoped_visible_mode_trigger", wait_for_picker)
    images.inspect_gemini_app_mode_capability(page, timeout_seconds=3, select_neon_if_available=False)

    wait_for_picker.assert_called_once_with(page, images.QUALITY_TRIGGER_SELECTORS, timeout_seconds=3, poll_interval=0.15)
    page.content.assert_called_once_with()
