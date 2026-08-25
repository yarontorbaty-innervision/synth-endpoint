from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

import pytest

from analyzer.fixtures.control import (
    CONTROL_CONFIG_FORMAT,
    ControlConfig,
    ControlConfigError,
    FixtureControlServer,
    _last_state_record,
    _worker_error_reason,
)
from analyzer.worker import WorkerError


class FakeCoordinator:
    def cases(self) -> list[dict[str, object]]:
        return [{"id": "M1", "title": "Exact twins", "supported": True}]

    def status(self) -> dict[str, object]:
        return {"phase": "idle", "message": "Ready"}

    def start(self, case_id: str, variant_ids: list[str]) -> dict[str, object]:
        return {"phase": "queued", "case_id": case_id, "variant_ids": variant_ids}

    def stop(self) -> dict[str, object]:
        return {"phase": "stopping"}


def _config(tmp_path: Path, *, bind_port: int = 0) -> ControlConfig:
    return ControlConfig(
        registry_path=tmp_path / "matrix.yaml",
        catalog_root=tmp_path / "catalog",
        output_root=tmp_path / "output",
        bundle_root=tmp_path / "bundles",
        electron_executable=tmp_path / "electron.exe",
        desktop_executable=tmp_path / "desktop.exe",
        target_environment="stage",
        public_origin="https://fixture.example.test",
        bind_port=bind_port,
    )


def _request(
    server: FixtureControlServer,
    method: str,
    path: str,
    *,
    body: str | None = None,
    csrf: bool = False,
) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    headers = {"Host": "fixture.example.test"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if csrf:
        headers["Origin"] = "https://fixture.example.test"
        headers["X-CSRF-Token"] = server.csrf_token
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    payload = response.read()
    connection.close()
    return response.status, payload


def test_server_is_loopback_only_and_rejects_post_without_csrf(tmp_path: Path) -> None:
    server = FixtureControlServer(_config(tmp_path), FakeCoordinator())  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, html = _request(server, "GET", "/")
        assert status == 200
        assert server.csrf_token.encode() in html

        status, payload = _request(server, "POST", "/api/runs", body='{"case_id":"M1"}')
        assert status == 403
        assert json.loads(payload) == {"error": "csrf_invalid"}

        status, payload = _request(
            server,
            "POST",
            "/api/runs",
            body='{"case_id":"M1"}',
            csrf=True,
        )
        assert status == 202
        assert json.loads(payload)["case_id"] == "M1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_unknown_or_arbitrary_request_inputs_fail_closed(tmp_path: Path) -> None:
    server = FixtureControlServer(_config(tmp_path), FakeCoordinator())  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _ = _request(
            server,
            "POST",
            "/api/runs",
            body='{"case_id":"M1","command":"calc.exe"}',
            csrf=True,
        )
        assert status == 400
        status, _ = _request(
            server,
            "POST",
            "/api/runs",
            body='{"case_id":"../../etc/passwd"}',
            csrf=True,
        )
        assert status == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_config_loader_rejects_non_loopback_and_unknown_keys(tmp_path: Path) -> None:
    registry = tmp_path / "matrix.yaml"
    electron = tmp_path / "electron.exe"
    desktop = tmp_path / "desktop.exe"
    for path in (registry, electron, desktop):
        path.write_text("placeholder", encoding="utf-8")
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    payload = {
        "format": CONTROL_CONFIG_FORMAT,
        "registry_path": str(registry),
        "catalog_root": str(catalog),
        "output_root": str(tmp_path / "output"),
        "bundle_root": str(tmp_path / "bundles"),
        "electron_executable": str(electron),
        "desktop_executable": str(desktop),
        "target_environment": "stage",
        "public_origin": "https://fixture.example.test",
        "bind_host": "0.0.0.0",
    }
    config_path = tmp_path / "control.json"
    config_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ControlConfigError, match="control_bind_must_be_loopback"):
        ControlConfig.load(config_path)

    payload["bind_host"] = "127.0.0.1"
    payload["shell_command"] = "calc.exe"
    config_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ControlConfigError, match="control_config_unknown_key"):
        ControlConfig.load(config_path)


def test_preflight_failure_reports_only_allowlisted_probe_names(tmp_path: Path) -> None:
    state_path = tmp_path / "state.jsonl"
    state_path.write_text(
        json.dumps(
            {
                "state": "preflight_failed",
                "failures": ["gui_display", "free_disk", "bad:detail"],
                "detail": "must never be returned",
            }
        ),
        encoding="utf-8",
    )

    reason = _worker_error_reason(WorkerError("preflight_failed"), state_path)

    assert reason == "preflight_failed:free_disk,gui_display"

    reason = _worker_error_reason(
        WorkerError("preflight_failed", "gui_display,free_disk"),
        tmp_path / "missing.jsonl",
    )
    assert reason == "preflight_failed:free_disk,gui_display"


def test_last_state_record_uses_latest_complete_jsonl_record(tmp_path: Path) -> None:
    state_path = tmp_path / "state.jsonl"
    state_path.write_text(
        '{"event":"preflight_passed"}\n'
        '{"event":"preflight_failed","failures":["gui_display"]}\n',
        encoding="utf-8",
    )

    assert _last_state_record(state_path) == {
        "event": "preflight_failed",
        "failures": ["gui_display"],
    }
