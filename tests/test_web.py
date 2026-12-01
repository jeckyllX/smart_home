"""
Integration tests for the embedded Smart Home Web Server and REST API.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from smarthome.app import SmartHomeApplication
from smarthome.config.schema import SmartHomeConfig
from smarthome.drivers.virtual.mock_climate import VirtualClimateSensor, VirtualDehumidifier
from smarthome.web.server import SmartHomeWebServer


def _setup_test_app(tmp_path: Path) -> SmartHomeApplication:
    config_file = tmp_path / "config.json"
    history_file = tmp_path / "history.db"
    payload = {
        "location": {"latitude": 0.0, "longitude": 0.0, "city": "Test City"},
        "devices": [
            {
                "type": "tuya",
                "ip": "127.0.0.1",
                "dev_id": "test_dh",
                "local_key": "secret1234567890",
                "room": "bedroom",
                "name": "Bedroom Dehumidifier",
            }
        ],
        "condensation": {"enabled": True, "target_dew_point_c": 11.0},
        "quiet_schedule": {"enabled": True},
        "web": {"enabled": True, "port": 0},
        "history_db_path": str(history_file),
    }
    cfg = SmartHomeConfig.from_dict(payload)
    cfg.save(config_file)

    app = SmartHomeApplication(cfg, refresh_on_init=False)

    # Register virtual test devices into registry for deterministic test control
    outdoor = VirtualClimateSensor(
        device_id="weather_outdoor",
        name="Virtual Outdoor",
        room="outdoor",
        initial_temp=8.0,
        initial_rh=80.0,
    )
    dehum = VirtualDehumidifier(
        device_id="test_dh",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    sensor = VirtualClimateSensor(
        device_id="test_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=21.0,
        initial_rh=58.0,
    )
    living_sensor = VirtualClimateSensor(
        device_id="living_sensor",
        name="Living Room Sensor",
        room="living_room",
        initial_temp=20.5,
        initial_rh=54.0,
    )
    app.registry.register(outdoor)
    app.registry.register(dehum)
    app.registry.register(sensor)
    app.registry.register(living_sensor)

    return app


def test_web_server_endpoints(tmp_path: Path):
    app = _setup_test_app(tmp_path)
    # Bind to ephemeral port (port 0) on localhost
    server = SmartHomeWebServer(app, host="127.0.0.1", port=0)
    server.start_background()

    try:
        # Determine allocated port
        assert server._server is not None
        assigned_port = server._server.server_port
        base_url = f"http://127.0.0.1:{assigned_port}"

        # 1. Test GET / (HTML dashboard)
        req = urllib.request.Request(f"{base_url}/")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            content = resp.read().decode("utf-8")
            assert "SmartHome Climate" in content
            assert "Live" in content

        # 2. Test GET /api/state
        req = urllib.request.Request(f"{base_url}/api/state")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert "rooms" in data
            assert "bedroom" in data["rooms"]
            assert "living_room" in data["rooms"]
            bedroom_dehum = next(
                d for d in data["rooms"]["bedroom"] if d["category"] == "dehumidifier"
            )
            assert bedroom_dehum["filter_life"] is not None
            assert bedroom_dehum["filter_life"]["remaining_percent"] == 100.0
            assert "psychrometrics" in data
            assert "bedroom" in data["psychrometrics"]
            assert "living_room" in data["psychrometrics"]
            assert data["psychrometrics"]["living_room"]["indoor_temp_c"] == 20.5
            assert data["psychrometrics"]["living_room"]["indoor_rh_percent"] == 54.0

        # 3. Test GET /api/config (local_key must be redacted)
        req = urllib.request.Request(f"{base_url}/api/config")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            cfg_data = json.loads(resp.read().decode("utf-8"))
            assert "devices" in cfg_data
            assert cfg_data["devices"][0]["local_key"] == "********"

        # 4. Test POST /api/devices/<id>/command
        cmd_payload = json.dumps({"action": "set_target", "humidity": 50}).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/devices/test_dh/command",
            data=cmd_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            cmd_resp = json.loads(resp.read().decode("utf-8"))
            assert cmd_resp["success"] is True

        dehum = app.registry.get("test_dh")
        assert dehum is not None
        assert dehum.target_humidity_percent == 50
        is_held, rem_sec = app.is_device_overridden("test_dh")
        assert is_held is True
        assert rem_sec > 0

        # Clear manual override via API
        clear_payload = json.dumps({"action": "clear_override"}).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/devices/test_dh/command",
            data=clear_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
        assert app.is_device_overridden("test_dh")[0] is False

        # Protected reset_filter: must reject without confirm=True, succeed with confirm=True
        unconfirmed = json.dumps({"action": "reset_filter"}).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/devices/test_dh/command",
            data=unconfirmed,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req)
            raise AssertionError("Expected HTTPError 400 for unconfirmed reset_filter")
        except urllib.error.HTTPError as err:
            assert err.code == 400

        confirmed = json.dumps({"action": "reset_filter", "confirm": True}).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/devices/test_dh/command",
            data=confirmed,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            reset_resp = json.loads(resp.read().decode("utf-8"))
            assert reset_resp["success"] is True
        # Resetting filter must NOT trigger a manual override hold
        assert app.is_device_overridden("test_dh")[0] is False

        # 5. Test PUT /api/config
        update_payload = json.dumps(
            {
                "condensation": {"min_target_rh": 45, "max_target_rh": 65},
                "quiet_schedule": {"all_day_sleep_days": ["sat"]},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/config",
            data=update_payload,
            headers={"Content-Type": "application/json"},
            method="PUT",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            put_resp = json.loads(resp.read().decode("utf-8"))
            assert put_resp["success"] is True

        assert app.config.condensation.min_target_rh == 45
        assert app.config.condensation.max_target_rh == 65
        assert app.config.quiet_schedule.all_day_sleep_days == ["sat"]

        # 6. Test POST /api/evaluate
        req = urllib.request.Request(f"{base_url}/api/evaluate", data=b"{}", method="POST")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            eval_resp = json.loads(resp.read().decode("utf-8"))
            assert eval_resp["success"] is True
            assert isinstance(eval_resp["logs"], list)

        # 7. Test GET /api/history (specific room and all rooms)
        req = urllib.request.Request(f"{base_url}/api/history?room=bedroom&hours=24")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            hist_resp = json.loads(resp.read().decode("utf-8"))
            assert hist_resp["room"] == "bedroom"
            assert len(hist_resp["points"]) >= 1

        req = urllib.request.Request(f"{base_url}/api/history?room=living_room&hours=24")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            hist_resp = json.loads(resp.read().decode("utf-8"))
            assert hist_resp["room"] == "living_room"
            assert len(hist_resp["points"]) >= 1
            assert hist_resp["points"][-1]["indoor_temp_c"] == 20.5
            assert hist_resp["points"][-1]["indoor_rh_percent"] == 54.0

        req = urllib.request.Request(f"{base_url}/api/history?hours=24")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            all_hist = json.loads(resp.read().decode("utf-8"))
        assert "rooms" in all_hist
        assert "bedroom" in all_hist["rooms"]
        assert "living_room" in all_hist["rooms"]

        # 8. Test HEAD returns 200 with empty body and Content-Length header
        req = urllib.request.Request(f"{base_url}/api/state", method="HEAD")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            assert resp.read() == b""
            assert int(resp.headers.get("Content-Length", "0")) > 0
            assert resp.headers.get("Access-Control-Allow-Origin") is None

        req = urllib.request.Request(f"{base_url}/", method="HEAD")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            assert resp.read() == b""

        # 9. PUT /api/config must reject read-only sections (devices) and invalid values
        bad_devices_payload = json.dumps(
            {
                "devices": [
                    {
                        "type": "tuya",
                        "ip": "127.0.0.1",
                        "dev_id": "test_dh",
                        "local_key": "********",
                    }
                ]
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/config",
            data=bad_devices_payload,
            headers={"Content-Type": "application/json"},
            method="PUT",
        )
        try:
            urllib.request.urlopen(req)
            raise AssertionError("Expected HTTPError 400 when updating read-only 'devices'")
        except urllib.error.HTTPError as err:
            assert err.code == 400

        bad_time_payload = json.dumps({"quiet_schedule": {"start_time": "99:99"}}).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/config",
            data=bad_time_payload,
            headers={"Content-Type": "application/json"},
            method="PUT",
        )
        try:
            urllib.request.urlopen(req)
            raise AssertionError("Expected HTTPError 400 for invalid HH:MM")
        except urllib.error.HTTPError as err:
            assert err.code == 400

        # Original local_key must remain intact on disk
        reloaded = SmartHomeConfig.from_file(tmp_path / "config.json")
        assert reloaded.tuya_devices[0]["local_key"] == "secret1234567890"

        # 10. Static CSS & JS assets served cleanly and path traversal rejected
        for asset_path, expected_ctype, snippet in [
            ("/static/styles.css", "text/css", "--primary"),
            ("/static/app.js", "application/javascript", "renderRooms"),
        ]:
            req = urllib.request.Request(f"{base_url}{asset_path}")
            with urllib.request.urlopen(req) as resp:
                assert resp.status == 200
                assert expected_ctype in (resp.headers.get("Content-Type") or "")
                body_text = resp.read().decode("utf-8")
                assert snippet in body_text

        req = urllib.request.Request(f"{base_url}/static/app.js", method="HEAD")
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            assert resp.read() == b""
            assert int(resp.headers.get("Content-Length", "0")) > 0

        for bad_static in ("/static/nonexistent.js", "/static/../server.py"):
            req = urllib.request.Request(f"{base_url}{bad_static}")
            try:
                urllib.request.urlopen(req)
                raise AssertionError(f"Expected HTTPError 404 for {bad_static}")
            except urllib.error.HTTPError as err:
                assert err.code == 404

    finally:
        server.stop()
        app.history_store.close()


def _check_balanced_delimiters(source: str, *, allow_regex: bool = False) -> None:
    """Verify balanced {}, (), [] after skipping comments and quoted/template strings."""
    pairs = {"{": "}", "(": ")", "[": "]"}
    closing = set(pairs.values())
    stack: list[str] = []
    template_expr_depths: list[int] = []
    i = 0
    n = len(source)
    prev_non_ws = ""

    def scan_template_literal(start: int) -> int:
        nonlocal prev_non_ws
        pos = start
        while pos < n:
            cur = source[pos]
            if cur == "\\":
                pos += 2
                continue
            if cur == "$" and pos + 1 < n and source[pos + 1] == "{":
                template_expr_depths.append(len(stack))
                stack.append("{")
                prev_non_ws = "{"
                return pos + 2
            if cur == "`":
                prev_non_ws = "`"
                return pos + 1
            pos += 1
        raise AssertionError("Unterminated template literal")

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if ch == "/" and nxt == "*":
            end = source.find("*/", i + 2)
            assert end != -1, "Unterminated block comment"
            i = end + 2
            continue
        if allow_regex and ch == "/" and nxt == "/":
            end = source.find("\n", i + 2)
            i = n if end == -1 else end + 1
            continue
        if ch in ('"', "'"):
            quote = ch
            i += 1
            while i < n:
                cur = source[i]
                if cur == "\\":
                    i += 2
                    continue
                if cur == quote:
                    prev_non_ws = quote
                    i += 1
                    break
                i += 1
            else:
                raise AssertionError(f"Unterminated string literal starting with {quote}")
            continue
        if allow_regex and ch == "`":
            i = scan_template_literal(i + 1)
            continue
        if (
            allow_regex
            and ch == "/"
            and prev_non_ws in ("", "(", "[", "{", ",", "=", ":", "!", "?")
        ):
            i += 1
            in_class = False
            while i < n:
                cur = source[i]
                if cur == "\\":
                    i += 2
                    continue
                if cur == "[":
                    in_class = True
                elif cur == "]":
                    in_class = False
                elif cur == "/" and not in_class:
                    prev_non_ws = "/"
                    i += 1
                    break
                i += 1
            continue

        if ch in pairs:
            stack.append(ch)
        elif ch in closing:
            assert stack and pairs[stack[-1]] == ch, f"Unbalanced delimiter {ch!r} at index {i}"
            stack.pop()
            if ch == "}" and template_expr_depths and len(stack) == template_expr_depths[-1]:
                template_expr_depths.pop()
                i = scan_template_literal(i + 1)
                continue
        if not ch.isspace():
            prev_non_ws = ch
        i += 1

    assert not stack, f"Unclosed delimiters remaining: {stack}"


def test_static_frontend_dom_ids_and_api_contract():
    import re
    import shutil
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "src" / "smarthome" / "web" / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")

    html_ids = set(re.findall(r'id=["\']([A-Za-z0-9_-]+)["\']', index_html))
    js_ids = set(
        re.findall(r'document\.getElementById\(\s*["\']([A-Za-z0-9_-]+)["\']\s*\)', app_js)
    )
    js_ids.update({"night-days", "all-day-sleep-days"})
    missing_ids = sorted(js_ids - html_ids)
    assert not missing_ids, f"IDs referenced in app.js missing from index.html: {missing_ids}"

    label_targets = set(re.findall(r'<label\s+for=["\']([A-Za-z0-9_-]+)["\']', index_html))
    dangling_labels = sorted(label_targets - html_ids)
    assert not dangling_labels, (
        f"<label for=...> targets missing from index.html: {dangling_labels}"
    )

    api_paths = re.findall(r'["\'`](/api/[A-Za-z0-9_/${}-]*)', app_js)
    allowed_prefixes = (
        "/api/state",
        "/api/history",
        "/api/config",
        "/api/evaluate",
        "/api/devices/",
    )
    assert api_paths, "Expected /api/... calls in app.js"
    for api_path in api_paths:
        assert api_path.startswith(allowed_prefixes), f"Unexpected API path in app.js: {api_path}"

    _check_balanced_delimiters(styles_css, allow_regex=False)
    _check_balanced_delimiters(app_js, allow_regex=True)

    emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
    assert not emoji_re.search(index_html), "index.html must not contain emojis"
    assert not emoji_re.search(app_js), "app.js must not contain emojis"
    assert '[data-theme="dark"]' in styles_css
    assert 'id="btn-theme"' in index_html

    node_bin = shutil.which("node")
    if node_bin:
        proc = subprocess.run([node_bin, "--check", str(static_dir / "app.js")], check=False)
        assert proc.returncode == 0
