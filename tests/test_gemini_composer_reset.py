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


@pytest.mark.parametrize("nested", [False, True])
def test_chat_images_tool_is_activated_before_use(nested):
    active = False

    def choose_images(key, **_):
        nonlocal active
        assert key == "Enter"
        active = True

    menu = Mock()
    more = Mock()
    more.is_visible.return_value = nested
    option = Mock()
    option.is_visible.side_effect = [not nested]
    option.press.side_effect = choose_images
    option.or_.return_value.filter.return_value.first = option
    chip = Mock()
    chip.is_visible.side_effect = lambda: active

    def role(_, name, **_kwargs):
        return {
            "Deselect Create images": chip,
            "More tools": more,
            "Open input menu to select tools and upload types": menu,
        }[name]

    page = SimpleNamespace(
        url="https://gemini.google.com/app",
        get_by_role=role,
        get_by_text=Mock(return_value=SimpleNamespace(locator=lambda _: option)),
    )

    ok, _ = images.open_gemini_app_images_tool(page, 1)
    assert ok
    assert menu.press.call_args.args == ("Enter",)
    assert option.press.call_args.args == ("Enter",)
    assert more.press.call_count == int(nested)
    if nested:
        assert more.press.call_args.args == ("ArrowRight",)
    chip.wait_for.assert_called_once()

def test_chat_images_tool_disappearing_prevents_send(monkeypatch):
    send = Mock()
    send.is_visible.return_value = True
    page = SimpleNamespace(
        url="https://gemini.google.com/app",
        locator=lambda _: SimpleNamespace(first=send),
        get_by_role=lambda *args, **kwargs: SimpleNamespace(is_visible=lambda: False),
    )
    monkeypatch.setattr(images, "_visible_gemini_rate_limit", lambda _: False)
    monkeypatch.setattr(
        "modules.generation_v2.submission_stagger.get_submission_stagger_gate",
        lambda: SimpleNamespace(acquire_submission_slot=lambda **_: None),
    )

    ok, reason, timestamp = images.submit_single_generation_request(page, require_app_images_tool=True)

    assert not ok
    assert not timestamp
    assert "Create images is no longer active" in reason
    send.click.assert_not_called()


def test_router_waits_for_rate_limit_cooldown_and_preserves_other_slots(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "recover_incomplete_release_transactions", Mock())
    monkeypatch.setattr(accounts, "get_quarantined_accounts", dict)
    monkeypatch.setattr(accounts, "_load_persisted_capability_states", dict)
    monkeypatch.setattr(accounts, "_load_operator_release_metadata", lambda: (set(), {}, {}))
    monkeypatch.setattr(accounts, "check_profile_google_auth_cookies", lambda _: (True, "fixture"))
    monkeypatch.setattr(accounts, "is_account_quarantined", lambda _: (False, None))
    now = 10.0

    def wait(timeout):
        nonlocal now
        now += timeout

    monkeypatch.setattr(accounts, "time", SimpleNamespace(monotonic=lambda: now))
    router = accounts.GeminiAccountRouter(accounts=[
        accounts.GeminiAccountConfig(account_id="ACCOUNT_1", profile_path=tmp_path / "first"),
        accounts.GeminiAccountConfig(account_id="ACCOUNT_3", profile_path=tmp_path / "third"),
    ])
    monkeypatch.setattr(router._condition, "wait", wait)
    router.mark_account_rate_limited("ACCOUNT_3", "job-a")
    assert router.get_next_available_account(probe_health=False).account_id == "ACCOUNT_1"
    with pytest.raises(TimeoutError, match="ACCOUNT_1: IN_USE.*ACCOUNT_3: rate-limited"):
        router.get_next_available_account(probe_health=False, timeout=2)
    router.mark_account_rate_limited("ACCOUNT_1", "job-b")
    assert router.get_next_available_account(probe_health=False).account_id == "ACCOUNT_3"
    assert now == 10 + accounts.GEMINI_RATE_LIMIT_COOLDOWN_SECONDS


@pytest.mark.parametrize("active,expected_elapsed", [(True, 6), (False, 2)])
def test_generation_grace_requires_live_stop_control(monkeypatch, active, expected_elapsed):
    now = 0.0

    def sleep(seconds):
        nonlocal now
        now += seconds

    empty = SimpleNamespace(is_visible=lambda **_: False, count=lambda: 0)
    page = SimpleNamespace(
        url="https://gemini.google.com/app/conversation",
        locator=lambda _: SimpleNamespace(first=empty, count=empty.count),
    )
    monkeypatch.setattr(images, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    monkeypatch.setattr(images, "_visible_gemini_rate_limit", lambda _: False)
    monkeypatch.setattr(images, "detect_gemini_image_card", lambda _: (False, None, None, {}))
    monkeypatch.setattr(images, "_inspect_composer_dispatch_dom", lambda _: {"stopGeneratingActive": active})

    status, _, _, _ = images.wait_for_gemini_images_generation(
        page, timeout_seconds=2, poll_interval=1, active_generation_grace=4,
    )
    assert status == images.GeminiImagesStatus.GENERATION_TIMEOUT
    assert now == expected_elapsed


def test_localized_youtube_title_uses_the_full_authoritative_title(tmp_path):
    import json

    from modules.identity_binding_validator import validate_identity_binding
    from modules.title_context_assembler import validate_video_title

    video_id = "hYPd-WQK2x4"
    localized = "Our Wedding Shopping Vlog | Nusrat Jahan Ontora | Rakib Hossain"
    full_title = "\u0986\u09ae\u09be\u09a6\u09c7\u09b0 \u09ac\u09bf\u09af\u09bc\u09c7\u09b0 \u09b6\u09aa\u09bf\u0982 \u0995\u09b0\u09b2\u09be\u09ae \u0964 " + localized
    metadata = {
        "video_id": video_id, "uploader": "Nusrat Jahan Ontora",
        "uploader_id": "@examplecreator", "channel_id": "UCexample", "title": full_title,
    }
    (tmp_path / f"{video_id}.json").write_text(json.dumps(metadata), encoding="utf-8")
    candidate = {
        "video_id": video_id, "creator_name": metadata["uploader"],
        "channel_id": metadata["channel_id"], "video_title": localized,
    }

    assert validate_identity_binding(candidate, metadata=metadata).is_valid
    assert not validate_identity_binding({**candidate, "channel_id": "UCwrong"}, metadata=metadata).is_valid
    assert not validate_identity_binding({**candidate, "video_title": "Shopping Vlog"}, metadata=metadata).is_valid
    assert validate_video_title(
        video_id, localized, creator_name=metadata["uploader"], metadata_dir=tmp_path,
        candidate_channel_id=metadata["channel_id"],
    ) == (True, full_title, "")


def test_diagnostic_account_pool_exports_four_masked_profiles(tmp_path, monkeypatch):
    from modules.control_center.diagnostic_export.collector import DiagnosticCollector

    monkeypatch.setattr(accounts, "get_gemini_account_release_status", lambda _: {"operator_released": True})
    monkeypatch.setattr(accounts, "get_account_persisted_capability", lambda _: None)
    monkeypatch.setattr(accounts, "is_account_quarantined", lambda _: (False, None))
    monkeypatch.setattr(accounts, "resolve_masked_account_identity", lambda *_: "a***@example.test")
    monkeypatch.setattr(accounts, "check_profile_google_auth_cookies", lambda _: (False, "offline"))
    diagnostics = DiagnosticCollector(project_root=tmp_path)._collect_system_diagnostics(False)
    pool = diagnostics["services"]["gemini_pool"]
    assert [row["account_id"] for row in pool] == ["ACCOUNT_1", "ACCOUNT_2", "ACCOUNT_3", "ACCOUNT_4"]
    assert all("error" not in row for row in pool)
    assert all(row["account_identity"] == "a***@example.test" for row in pool)


def test_chat_images_dispatch_clicks_send_and_never_the_tool_chip(monkeypatch):
    chip = Mock()
    chip.is_visible.return_value = True
    send = Mock()
    send.is_visible.return_value = True
    send.evaluate.side_effect = [False, True]
    selectors = []

    def locate(selector):
        selectors.append(selector)
        button = send if selector == images.APP_IMAGES_SEND_SELECTOR else chip
        return SimpleNamespace(first=button, count=lambda: 1, nth=lambda _: button)

    page = SimpleNamespace(
        url="https://gemini.google.com/app",
        content=lambda: "<html></html>",
        locator=locate,
        get_by_role=lambda *args, **kwargs: chip,
    )
    monkeypatch.setattr(images, "_visible_gemini_rate_limit", lambda _: False)
    monkeypatch.setattr(images, "verify_post_submission_dispatch", Mock(return_value=(True, "conversation confirmed", {})))
    monkeypatch.setattr(
        "modules.generation_v2.submission_stagger.get_submission_stagger_gate",
        lambda: SimpleNamespace(acquire_submission_slot=lambda **_: None),
    )

    ok, _, _ = images.submit_single_generation_request(page, require_app_images_tool=True)

    assert ok
    assert selectors == [images.APP_IMAGES_SEND_SELECTOR] * 2
    assert 'type="submit"' in selectors[0]
    send.click.assert_called_once_with()
    chip.click.assert_not_called()



@pytest.mark.parametrize(
    ("chat_image_size", "blank_capture", "expected_method"),
    [
        ([1024, 572], False, "direct"),
        ([2720, 1530], False, "reject"),
        ([1024, 572], True, "reject"),
        (None, False, "native"),
    ],
)
def test_image_download_skips_native_chrome_download_for_full_size_chat_capture(
    monkeypatch, tmp_path, chat_image_size, blank_capture, expected_method,
):
    page = Mock()
    image_locator = Mock()
    image_locator.evaluate.return_value = chat_image_size
    download = Mock()
    download.failure.return_value = None
    page.expect_download.return_value.__enter__ = Mock(return_value=SimpleNamespace(value=download))
    page.expect_download.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(images.time, "sleep", lambda _: None)

    image_bytes = images.Image.effect_noise((1024, 572), 32)
    if blank_capture:
        image_bytes.paste(0, (0, 0, 1024, 572))

    def capture(**kwargs):
        path = kwargs["destination_path"]
        image_bytes.save(path, compress_level=0)
        return True, path, ""

    def save_native(path):
        image_bytes.save(path)

    download.save_as.side_effect = save_native
    monkeypatch.setattr(images, "extract_authenticated_dom_blob_image", capture)
    destination = tmp_path / "generated.png"

    ok, saved, message, _, _ = images.download_and_validate_generated_image(
        page, image_locator, destination, video_id="existing-image",
    )

    if expected_method == "reject":
        assert not ok and saved is None
        assert "Could not verify a full-size Gemini chat image" in message
        assert list(tmp_path.iterdir()) == []
        page.expect_download.assert_not_called()
        return

    assert ok and saved == destination
    with images.Image.open(destination) as artifact:
        assert artifact.size == (1024, 572)
        artifact.verify()
    assert list(tmp_path.iterdir()) == [destination]
    if expected_method == "direct":
        assert "authenticated Gemini chat image capture" in message
        page.expect_download.assert_not_called()
    else:
        assert "native expect_download" in message
        page.expect_download.assert_called_once()



@pytest.mark.parametrize("allowed_asset_host", [True, False])
def test_gemini_chat_image_request_restricts_redirect_hosts(allowed_asset_host):
    page = Mock(url="https://gemini.google.com/app/test")
    host = "lh3.googleusercontent.com" if allowed_asset_host else "external.example"
    destination = f"https://{host}/image"
    redirect = Mock(ok=False, status=302, headers={"location": destination})
    asset = Mock(ok=True, status=200, headers={"content-type": "image/webp"})
    asset.body.return_value = b"image bytes"
    page.context.request.get.side_effect = [redirect, asset]

    result = images._fetch_gemini_chat_image(page, "https://lh3.google.com/test")

    redirect.dispose.assert_called_once()
    if allowed_asset_host:
        assert result == b"image bytes"
        assert page.context.request.get.call_count == 2
        assert page.context.request.get.call_args.args == (destination,)
        asset.dispose.assert_called_once()
    else:
        assert result is None
        page.context.request.get.assert_called_once()
        asset.body.assert_not_called()



@pytest.mark.parametrize(
    ("initial_outcome", "retry_outcome", "canary", "redirected", "expected_submissions"),
    [
        ("service", "success", False, False, 2),
        ("service_alt", "success", False, False, 2),
        ("service_fulfillment", "success", False, False, 2),
        ("service_fulfillment", "service_fulfillment", False, False, 2),
        ("fulfillment_with_refusal", None, False, False, 1),
        ("service", "service", False, False, 2),
        ("service", "refusal", False, False, 2),
        ("rate_limit", None, False, False, 1),
        ("mixed_refusal", None, False, False, 1),
        ("service", None, True, False, 1),
        ("changed_thumbnail", None, False, False, 1),
        ("service", None, False, True, 1),
    ],
)
def test_generation_retries_only_confirmed_service_error_with_same_inputs(
    monkeypatch, tmp_path, initial_outcome, retry_outcome, canary, redirected, expected_submissions,
):
    from hashlib import sha256
    from unittest.mock import MagicMock

    video_id = "SRVRetry001"
    title = "Wedding day | Our family reunion"
    source = tmp_path / "source.jpg"
    original_image = b"the same source thumbnail"
    source.write_bytes(original_image)
    output = tmp_path / "generated.png"
    ledger = images.get_submission_ledger(video_id, tmp_path)
    page = MagicMock(url="https://gemini.google.com/images")
    page.is_closed.return_value = False

    def open_fresh_chat(url, **_):
        assert url == "https://gemini.google.com/app"
        if initial_outcome == "changed_thumbnail":
            source.write_bytes(b"new source contents")
        page.url = "https://gemini.google.com/app/old-thread" if redirected else url

    page.goto.side_effect = open_fresh_chat
    status = images.GeminiImagesStatus
    timestamp_1 = "2026-12-12T06:00:00Z"
    timestamp_2 = "2026-12-12T06:01:00Z"
    service_note = (
        f"{images.GEMINI_MODEL_SERVICE_ERROR_PREFIX}: "
        "Diagnostic snippet: 'I encountered an error doing what you asked. Could you try again?'"
    )
    fulfillment_note = service_note.replace(
        "I encountered an error doing what you asked. Could you try again?",
        "I'm having a hard time fulfilling your request. Can I help you with something else instead?",
    )
    outcomes = {
        "service": (status.PROMPT_SUBMISSION_FAILED, None, service_note, timestamp_1),
        "changed_thumbnail": (status.PROMPT_SUBMISSION_FAILED, None, service_note, timestamp_1),
        "service_fulfillment": (status.PROMPT_SUBMISSION_FAILED, None, fulfillment_note, timestamp_1),
        "fulfillment_with_refusal": (
            status.PROMPT_SUBMISSION_FAILED, None,
            fulfillment_note[:-1] + " I can't depict public figures.'", timestamp_1,
        ),
        "service_alt": (
            status.PROMPT_SUBMISSION_FAILED, None,
            service_note.replace(
                "I encountered an error doing what you asked. Could you try again?",
                "I seem to be encountering an error. Can I try something else for you?",
            ),
            timestamp_1,
        ),
        "mixed_refusal": (
            status.PROMPT_SUBMISSION_FAILED, None,
            service_note[:-1] + " I can't depict public figures.'", timestamp_1,
        ),
        "rate_limit": (
            status.PROMPT_SUBMISSION_FAILED, None,
            "TRANSIENT_SERVICE_ERROR: GEMINI_RATE_LIMIT (Too many requests. Try again later.)",
            timestamp_1,
        ),
        "success": (status.GENERATION_SUCCESS, object(), "OK", timestamp_2),
        "refusal": (status.POLICY_BLOCKED_PUBLIC_FIGURE, None, "I can't depict public figures.", timestamp_2),
    }
    wait_results = [outcomes[initial_outcome]]
    if retry_outcome:
        wait_results.append(outcomes[retry_outcome])
    monkeypatch.setattr(images, "wait_for_gemini_images_generation", Mock(side_effect=wait_results))
    monkeypatch.setattr(
        "modules.generation_canary_policy.is_canary_mode_active", lambda: canary,
    )
    monkeypatch.setattr("modules.youtube_metadata.load_cached_metadata", lambda _: None)
    monkeypatch.setattr(images, "navigate_to_gemini_images", Mock(return_value=(True, "OK")))
    monkeypatch.setattr(images, "ensure_neon_high_quality", Mock(return_value=(True, "OK")))
    upload = Mock(return_value=(True, "OK"))
    insert = Mock(return_value=(True, "OK"))
    monkeypatch.setattr(images, "upload_single_original_thumbnail", upload)
    monkeypatch.setattr(images, "insert_universal_master_prompt", insert)
    monkeypatch.setattr(images, "hold_manual_inspection", Mock(return_value={}))

    submitted = []

    def submit(_page, **kwargs):
        intent = ledger.load()
        assert intent.state == images.SubmissionState.SUBMISSION_INTENT
        submitted.append(intent)
        return True, "OK", (timestamp_1, timestamp_2)[len(submitted) - 1]

    monkeypatch.setattr(images, "submit_single_generation_request", submit)

    def download(**_):
        output.write_bytes(b"the downloaded artifact")
        return True, output, "OK", timestamp_2, timestamp_2

    fetch = Mock(side_effect=download)
    monkeypatch.setattr(images, "download_and_validate_generated_image", fetch)

    result = images.run_gemini_images_generation(
        page, source, output, video_id, account_id="ACCOUNT_4", video_title=title, qa_dir=tmp_path,
    )

    assert len(submitted) == expected_submissions, result.status_message
    assert upload.call_count == expected_submissions
    assert all(call.kwargs["thumbnail_path"] == source for call in upload.call_args_list)
    assert all(intent.video_title == title for intent in submitted)
    assert all(intent.original_thumbnail_sha256 == sha256(original_image).hexdigest() for intent in submitted)
    if expected_submissions == 2:
        original, retry = (call.kwargs["prompt_text"] for call in insert.call_args_list)
        assert title in retry and len(retry) < len(original)
        assert submitted[1].submitted_payload_sha256 == sha256(retry.encode()).hexdigest()
        assert submitted[1].submission_timestamp is None
        assert submitted[1].recovery_history[-1]["first_submission_timestamp"] == timestamp_1
        assert submitted[1].recovery_history[-1]["first_payload_sha256"] == submitted[0].submitted_payload_sha256
        assert result.metadata["service_retry_attempted"] is True
        assert not ledger.can_submit(retry_from_submission=timestamp_2)[0]
    elif initial_outcome == "changed_thumbnail":
        assert "title or source thumbnail changed" in result.status_message
    else:
        assert "service_retry_attempted" not in result.metadata
    assert result.success is (retry_outcome == "success")
    assert fetch.call_count == int(result.success)
    if retry_outcome == "refusal" or initial_outcome == "fulfillment_with_refusal":
        assert ledger.load().state == images.SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE
    elif not result.success:
        assert ledger.load().state == images.SubmissionState.REVIEW_REQUIRED



def test_closed_gemini_chat_retries_only_the_original_route():
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    from modules.gemini_browser_automation import _restore_gemini_conversation_route

    home = "https://gemini.google.com/app"
    chat = f"{home}/0123456789abcdef"
    page = Mock(url=home)

    def restore(url, **kwargs):
        assert url == chat
        if page.goto.call_count == 2:
            page.url = chat

    page.goto.side_effect = restore
    page.wait_for_url.side_effect = [PlaywrightTimeoutError("history not ready"), None]
    assert _restore_gemini_conversation_route(page, chat)
    assert page.goto.call_count == 2

    page = Mock(url=home)
    page.wait_for_url.side_effect = PlaywrightTimeoutError("history unavailable")
    assert not _restore_gemini_conversation_route(page, chat)
    assert page.goto.call_count == 3

    page = Mock(url="https://accounts.google.com/")
    assert not _restore_gemini_conversation_route(page, chat)
    page.goto.assert_not_called()


def test_standalone_images_uses_photo_input_instead_of_document_chooser(tmp_path, monkeypatch):
    source = tmp_path / "thumbnail.jpg"
    source.write_bytes(b"thumbnail")
    photo_input = Mock()
    photo_input.count.return_value = 1
    preview = Mock()
    preview.count.return_value = 1
    locate = Mock(side_effect={
        'fieldset.input-area-fieldset uploader input[type="file"][accept="image/*"]': photo_input,
        "uploader-file-preview": preview,
    }.__getitem__)
    page = SimpleNamespace(
        url="https://gemini.google.com/image",
        get_by_role=lambda *_args, **_kwargs: SimpleNamespace(is_visible=lambda: True),
        locator=locate,
    )
    monkeypatch.setattr(images, "_detect_blocking_overlays", lambda _: (False, [], {}))
    monkeypatch.setattr(images, "_extract_dom_overlay_and_composer_probe", lambda _: None)

    ok, _ = images.upload_single_original_thumbnail(page, source)

    assert ok
    photo_input.set_input_files.assert_called_once_with(str(source.resolve()), timeout=3000)
    assert locate.call_count == 2


def test_standalone_images_activates_send_with_one_keypress(monkeypatch):
    send = Mock()
    send.get_attribute.return_value = "Send message"
    button = SimpleNamespace(
        first=send, count=lambda: 1, nth=lambda _: send,
    )
    role = Mock(return_value=SimpleNamespace(is_visible=lambda: True))
    page = SimpleNamespace(
        url="https://gemini.google.com/image",
        get_by_role=role,
        locator=lambda _: button,
    )
    monkeypatch.setattr(images, "_is_scoped_dom_element_acceptable", lambda *_a, **_kw: True)
    monkeypatch.setattr(images, "_visible_gemini_rate_limit", lambda _: False)
    monkeypatch.setattr(images, "verify_post_submission_dispatch", lambda **_: (True, "new chat", {}))
    monkeypatch.setattr(
        "modules.generation_v2.submission_stagger.get_submission_stagger_gate",
        lambda: SimpleNamespace(acquire_submission_slot=lambda **_: None),
    )

    ok, _, _ = images.submit_single_generation_request(page)

    assert ok
    send.press.assert_called_once_with("Enter", timeout=6000)
    send.click.assert_not_called()
    role.assert_called_once_with("button", name="Deselect Images", exact=True)
