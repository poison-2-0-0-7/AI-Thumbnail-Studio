import json
import threading
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest

from modules.control_center import server


@pytest.mark.parametrize("mode, accepted, open_prospecting, expected_headless", [
    ("VISIBLE_DESKTOP", True, True, False),
    ("BACKGROUND", True, True, True),
    ("VISIBLE_DESKTOP", True, False, None),
    ("VISIBLE_DESKTOP", False, True, None),
])
def test_start_run_opens_module0b_after_acceptance(mode, accepted, open_prospecting, expected_headless):
    from unittest.mock import Mock

    from modules.control_center.api_routes import ApiRouter

    pipeline = Mock()
    pipeline.has_session_run_started.return_value = False
    pipeline.start_new_pipeline_run.return_value = (accepted, "Fixture", {"run_id": "test-run"})
    prospecting = Mock()
    prospecting.start_prospecting.return_value = (True, "Browser starting", 42, "STARTING")
    titan = Mock()
    titan.get_account.return_value = Mock(enabled=True, is_usable=True)
    router = ApiRouter(
        pipeline_mgr=pipeline, readiness_mgr=Mock(), event_mgr=Mock(),
        log_streamer=Mock(), prospecting_mgr=prospecting, titan_mgr=titan,
        email_scraper_mgr=Mock(), desktop_mgr=Mock(), yt_pool_mgr=Mock(),
    )

    code, _, body = router.handle_post("/api/pipeline/start-new-run", json.dumps({
        "mode": mode, "titan_sender": "sender@example.com", "open_prospecting": open_prospecting,
    }).encode(), {"X-TAI-Auth-Token": router.auth_token})
    assert code == (200 if accepted else 400)
    if expected_headless is None:
        prospecting.start_prospecting.assert_not_called()
        assert json.loads(body)["prospecting"] is None
    else:
        prospecting.start_prospecting.assert_called_once_with(headless=expected_headless, fresh_session=False)
        assert json.loads(body)["prospecting"]["status"] == "STARTING"


def test_launcher_probe_and_start_center_do_not_wait_for_accounts(monkeypatch):
    started = threading.Event()
    release = threading.Event()
    app = server.ControlCenterServer(port=0)

    def hold_background_startup():
        started.set()
        release.wait(5)

    def reject_router_initialization():
        pytest.fail("First paint must be served without initializing the API router")

    monkeypatch.setattr(app, "_start_background_services", hold_background_startup)
    monkeypatch.setattr(server, "_GLOBAL_ROUTER", None)
    monkeypatch.setattr(server, "get_shared_api_router", reject_router_initialization)
    monkeypatch.setattr(server, "read_branding_logo", lambda: (200, "image/png", bytes.fromhex("89504e470d0a1a0a")))
    snapshot = {"overall": "CHECKING", "eligible_gemini_count": 0}
    readiness = SimpleNamespace(get_readiness_summary=lambda: snapshot, stop_background_monitor=lambda: None)
    monkeypatch.setattr("modules.control_center.readiness_manager.get_readiness_manager", lambda **_: readiness)

    try:
        assert app.start()
        assert started.wait(2)
        base_url = f"http://127.0.0.1:{app.httpd.server_port}"
        with urllib.request.urlopen(base_url + "/api/launcher/ready", timeout=2) as response:
            identity = json.load(response)
        assert identity == {"server_instance_id": server.SERVER_INSTANCE_ID, "server_pid": server.SERVER_PID}

        pipeline_ready_url = base_url + "/api/launcher/pipeline-ready"
        with urllib.request.urlopen(pipeline_ready_url, timeout=2) as response:
            assert json.load(response) == {"ready": False}
        monkeypatch.setattr(server, "_GLOBAL_ROUTER", object())
        with urllib.request.urlopen(pipeline_ready_url, timeout=2) as response:
            assert json.load(response) == {"ready": True}

        with urllib.request.urlopen(base_url, timeout=2) as response:
            html = response.read()
            assert response.headers["Set-Cookie"].startswith("tai_csrf=")
        assert b"Start Center" in html
        assert b"Checking readiness" in html
        start_button = html.split(b'id="btn-start-pipeline"', 1)[1].split(b">", 1)[0]
        assert b"disabled" in start_button

        with urllib.request.urlopen(base_url + "/api/readiness", timeout=2) as response:
            assert json.load(response) == snapshot
        with urllib.request.urlopen(base_url + "/api/branding/logo", timeout=2) as response:
            assert response.headers["Content-Type"] == "image/png"
            assert response.read(8) == b"\x89PNG\r\n\x1a\n"

        request = urllib.request.Request(base_url + "/api/launcher/ready", headers={"Origin": "https://example.invalid"})
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(request, timeout=2)
        assert err.value.code == 403
    finally:
        release.set()
        if app.httpd:
            app.stop()


def test_titan_sender_options_are_available_during_router_startup(monkeypatch):
    from types import SimpleNamespace

    from modules.titan_account_manager import TitanAccount, TitanAccountStatus

    accounts = [
        TitanAccount(
            id=email, email=email, display_name=label, status=TitanAccountStatus.READY,
            auth_reference="private-vault-reference",
        )
        for email, label in (("first@example.com", "First"), ("second@example.com", "Second"))
    ]
    manager = SimpleNamespace(
        list_accounts=lambda: accounts,
        get_selected_sender_account=lambda: accounts[0],
    )
    monkeypatch.setattr("modules.titan_account_manager.get_titan_account_manager", lambda: manager)
    monkeypatch.setattr(server, "get_shared_api_router", lambda: pytest.fail("Titan options must skip the pipeline router"))
    monkeypatch.setattr(server.ControlCenterServer, "_start_background_services", lambda self: None)

    app = server.ControlCenterServer(port=0)
    try:
        assert app.start()
        url = f"http://127.0.0.1:{app.httpd.server_port}/api/titan/senders"
        with urllib.request.urlopen(url, timeout=2) as response:
            payload = json.load(response)
        assert [account["email"] for account in payload["accounts"]] == [account.email for account in accounts]
        assert payload["selected_sender"] == accounts[0].email
        assert all(account["is_usable"] for account in payload["accounts"])
        assert "private-vault-reference" not in json.dumps(payload)
    finally:
        if app.httpd:
            app.stop()



def test_titan_verification_does_not_wait_for_router_and_requires_auth(monkeypatch):
    from unittest.mock import Mock

    from modules.titan_account_manager import TitanAccount, TitanAccountStatus

    account = TitanAccount(
        id="saved", email="sender@example.com", display_name="Sender",
        status=TitanAccountStatus.READY,
    )
    manager = Mock()
    manager.get_account.return_value = account
    manager.get_selected_sender_account.return_value = None
    manager.test_account.return_value = (True, TitanAccountStatus.READY, "Drafts verified")
    monkeypatch.setattr("modules.titan_account_manager.get_titan_account_manager", lambda: manager)
    monkeypatch.setattr(server, "_GLOBAL_ROUTER", None)
    monkeypatch.setattr(server, "get_shared_api_router", lambda: pytest.fail("Titan verification must skip startup router"))
    monkeypatch.setattr(server.ControlCenterServer, "_start_background_services", lambda self: None)

    app = server.ControlCenterServer(port=0)
    try:
        assert app.start()
        url = f"http://127.0.0.1:{app.httpd.server_port}/api/titan/verify-sender"
        body = json.dumps({"sender": account.email, "correlation_id": "startup"}).encode()
        with pytest.raises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=2)
        assert denied.value.code == 401
        manager.test_account.assert_not_called()

        request = urllib.request.Request(url, data=body, headers={"X-TAI-Auth-Token": server.CONTROL_CENTER_AUTH_TOKEN})
        with urllib.request.urlopen(request, timeout=2) as response:
            result = json.load(response)
        assert result["verified"] and result["correlation_id"] == "startup"
        manager.test_account.assert_called_once_with("saved", timeout=12, correlation_id="startup")
    finally:
        if app.httpd:
            app.stop()


def test_completed_results_view_reads_matching_saved_run(tmp_path, monkeypatch):
    from modules.control_center import pipeline_manager

    manager = pipeline_manager.PipelineManager.__new__(pipeline_manager.PipelineManager)
    manager._lock = threading.RLock()
    manager._current_run_id = "TAI-fixture"
    manager._session_run_started = False
    manager._all_selected_candidates = [{"video_id": "live-row"}]
    manager._video_jobs = {}
    monkeypatch.setattr(manager, "get_current_run_id", lambda: "TAI-fixture")
    monkeypatch.setattr(manager, "get_pipeline_run_state", lambda: "COMPLETED")
    monkeypatch.setattr(pipeline_manager, "PROJECT_ROOT", tmp_path)
    history = tmp_path / "data" / "run_history"
    history.mkdir(parents=True)
    (history / "TAI-fixture.json").write_text(json.dumps({
        "run_id": "TAI-fixture", "total_jobs": 1, "titan_drafts_created": 1,
        "creators": [{"video_id": "saved-row"}],
    }), encoding="utf-8")

    results = manager.get_run_results(prefer_saved=True)
    assert results["run_id"] == "TAI-fixture"
    assert results["creators"] == [{"video_id": "saved-row"}]
    assert results["titan_drafts_created"] == 1


def test_generation_counts_do_not_count_draft_work_as_generation():
    from modules.control_center.pipeline_manager import PipelineManager

    manager = PipelineManager.__new__(PipelineManager)
    manager._generation_worker_thread = None
    counts = manager._generation_counts([
        {"status": "RUNNING", "thumbnail_generation_status": "COMPLETED"},
        {"status": "RUNNING", "generation_status": "RUNNING"},
        {"status": "POLICY_BLOCKED_PUBLIC_FIGURE", "generation_status": "QUEUED"},
        {"status": "FAILED", "failure_stage": "Titan Draft", "has_generated_thumbnail": True},
        {"status": "FAILED", "generation_status": "FAILED"},
    ])

    assert counts["total"] == 5
    assert counts["successful_generations"] == 2
    assert counts["running"] == 1
    assert counts["failed"] == 1
    assert counts["review_required"] == 1
    assert counts["queued"] == 0
