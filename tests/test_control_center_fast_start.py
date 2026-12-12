import json
import threading
import urllib.error
import urllib.request

import pytest

from modules.control_center import server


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
    monkeypatch.setattr(server, "get_shared_api_router", reject_router_initialization)
    monkeypatch.setattr("modules.control_center.readiness_manager.get_readiness_manager", lambda: None)

    try:
        assert app.start()
        assert started.wait(2)
        base_url = f"http://127.0.0.1:{app.httpd.server_port}"
        with urllib.request.urlopen(base_url + "/api/launcher/ready", timeout=2) as response:
            identity = json.load(response)
        assert identity == {"server_instance_id": server.SERVER_INSTANCE_ID, "server_pid": server.SERVER_PID}

        with urllib.request.urlopen(base_url, timeout=2) as response:
            html = response.read()
            assert response.headers["Set-Cookie"].startswith("tai_csrf=")
        assert b"Start Center" in html
        assert b"Checking readiness" in html
        start_button = html.split(b'id="btn-start-pipeline"', 1)[1].split(b">", 1)[0]
        assert b"disabled" in start_button

        request = urllib.request.Request(base_url + "/api/launcher/ready", headers={"Origin": "https://example.invalid"})
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(request, timeout=2)
        assert err.value.code == 403
    finally:
        release.set()
        if app.httpd:
            app.stop()
