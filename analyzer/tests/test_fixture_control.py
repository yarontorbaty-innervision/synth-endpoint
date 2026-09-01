from __future__ import annotations

import hashlib
import http.client
import json
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from analyzer.fixtures import control as control_module
from analyzer.fixtures.control import (
    CONTROL_CONFIG_FORMAT,
    ControlConfig,
    ControlConfigError,
    DesktopRecordingController,
    FixtureControlServer,
    FixtureCoordinator,
    RunState,
    _last_state_record,
    _regular_catalog_record,
    _worker_error_reason,
)
from analyzer.fixtures.runner import build_fixture_run_plan
from analyzer.fixtures.schema import load_fixture_registry
from analyzer.worker import CatalogEntry, WorkerError

FIXTURE_PATH = Path(__file__).parents[1] / "analyzer" / "fixtures" / "matrix.yaml"


class FakeCoordinator:
    def __init__(self) -> None:
        self.regular_started = 0
        self.regular_stopped = 0
        self.recording_started = 0
        self.recording_stopped = 0

    def cases(self) -> list[dict[str, object]]:
        return [{"id": "M1", "title": "Exact twins", "supported": True}]

    def regular_run(self) -> dict[str, object]:
        return {
            "id": "regular",
            "title": "Regular worker rotation",
            "supported": True,
            "application_count": 5,
            "variant_count": 300,
        }

    def status(self) -> dict[str, object]:
        return {"phase": "idle", "message": "Ready"}

    def recent_runs(self) -> list[dict[str, object]]:
        return []

    def run_source(self, request_id: str) -> bytes:
        if request_id != "a" * 32:
            raise control_module.FixtureRunError("fixture_run_source_missing")
        return json.dumps(
            {
                "format": control_module.RUN_SOURCE_FORMAT,
                "request_id": request_id,
                "software_sources": [],
            }
        ).encode("utf-8")

    def start(self, case_id: str, variant_ids: list[str]) -> dict[str, object]:
        return {"phase": "queued", "case_id": case_id, "variant_ids": variant_ids}

    def stop(self) -> dict[str, object]:
        return {"phase": "stopping"}

    def start_regular(self) -> dict[str, object]:
        self.regular_started += 1
        return {
            "phase": "regular",
            "mode": "regular",
            "message": "Regular rotation running: 5 applications / 300 variants",
        }

    def stop_regular(self) -> dict[str, object]:
        self.regular_stopped += 1
        return {"phase": "stopping", "mode": "regular"}

    def recording_status(self) -> dict[str, object]:
        return {
            "state": "stopped",
            "intent": "stopped",
            "active_stream_count": 0,
            "last_action": None,
            "message": "Ready",
        }

    def start_recording(self) -> dict[str, object]:
        self.recording_started += 1
        return {
            "state": "recording",
            "intent": "recording",
            "active_stream_count": 1,
            "last_action": "start",
            "message": "Recording started",
        }

    def stop_recording(self) -> dict[str, object]:
        self.recording_stopped += 1
        return {
            "state": "stopped",
            "intent": "stopped",
            "active_stream_count": 0,
            "last_action": "stop",
            "message": "Recording stopped",
        }


def _config(tmp_path: Path, *, bind_port: int = 0) -> ControlConfig:
    return ControlConfig(
        registry_path=tmp_path / "matrix.yaml",
        catalog_root=tmp_path / "catalog",
        output_root=tmp_path / "output",
        bundle_root=tmp_path / "bundles",
        electron_executable=tmp_path / "electron.exe",
        desktop_executable=tmp_path / "desktop.exe",
        desktop_recordings_root=(
            tmp_path / "user-data" / "innervision-capture" / "recordings"
        ),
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
    coordinator = FakeCoordinator()
    server = FixtureControlServer(_config(tmp_path), coordinator)  # type: ignore[arg-type]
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

        status, payload = _request(server, "GET", "/api/cases")
        assert status == 200
        assert json.loads(payload)["regular"] == coordinator.regular_run()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_rejected_post_closes_connection_without_leaving_body_bytes(
    tmp_path: Path,
) -> None:
    server = FixtureControlServer(_config(tmp_path), FakeCoordinator())  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection(
        "127.0.0.1",
        server.server_port,
        timeout=5,
    )
    try:
        connection.request(
            "POST",
            "/api/desktop/recording/stop",
            body="{}",
            headers={
                "Host": "fixture.example.test",
                "Content-Type": "application/json",
            },
        )
        response = connection.getresponse()
        assert response.status == 403
        assert response.getheader("Connection") == "close"
        assert json.loads(response.read()) == {"error": "csrf_invalid"}

        connection.request(
            "GET",
            "/api/desktop/recording",
            headers={"Host": "fixture.example.test"},
        )
        recovered = connection.getresponse()
        assert recovered.status == 200
        assert json.loads(recovered.read())["state"] == "stopped"
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_run_source_endpoint_is_fixed_and_does_not_accept_paths(tmp_path: Path) -> None:
    server = FixtureControlServer(_config(tmp_path), FakeCoordinator())  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, payload = _request(server, "GET", f"/api/runs/{'a' * 32}/source")
        assert status == 200
        assert json.loads(payload)["request_id"] == "a" * 32

        status, payload = _request(server, "GET", "/api/runs")
        assert status == 200
        assert json.loads(payload) == {"runs": []}

        status, _ = _request(server, "GET", "/api/runs/../../etc/passwd/source")
        assert status == 404
        status, _ = _request(server, "GET", f"/api/runs/{'z' * 32}/source")
        assert status == 404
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
            "/api/regular/start",
            body='{"command":"calc.exe"}',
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


def test_regular_catalog_endpoints_accept_only_empty_allowlisted_actions(
    tmp_path: Path,
) -> None:
    coordinator = FakeCoordinator()
    server = FixtureControlServer(_config(tmp_path), coordinator)  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, payload = _request(
            server,
            "POST",
            "/api/regular/start",
            body="{}",
            csrf=True,
        )
        assert status == 202
        assert json.loads(payload)["mode"] == "regular"
        assert coordinator.regular_started == 1

        status, payload = _request(
            server,
            "POST",
            "/api/regular/stop",
            body="{}",
            csrf=True,
        )
        assert status == 202
        assert json.loads(payload) == {"mode": "regular", "phase": "stopping"}
        assert coordinator.regular_stopped == 1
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
        "desktop_recordings_root": str(tmp_path / "desktop-recordings"),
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


def test_recording_task_config_requires_two_safe_fixed_names(tmp_path: Path) -> None:
    incomplete = replace(
        _config(tmp_path, bind_port=8765),
        desktop_recording_start_task_name="Innervision Desktop Recording Start",
    )
    with pytest.raises(
        ControlConfigError,
        match="control_desktop_recording_tasks_incomplete",
    ):
        incomplete.validate()

    unsafe = replace(
        _config(tmp_path, bind_port=8765),
        desktop_recording_start_task_name="Start & calc.exe",
        desktop_recording_stop_task_name="Innervision Desktop Recording Stop",
    )
    with pytest.raises(
        ControlConfigError,
        match="control_desktop_recording_task_invalid",
    ):
        unsafe.validate()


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
        '{"event":"preflight_passed"}\n{"event":"preflight_failed","failures":["gui_display"]}\n',
        encoding="utf-8",
    )

    assert _last_state_record(state_path) == {
        "event": "preflight_failed",
        "failures": ["gui_display"],
    }


def test_regular_catalog_summary_exposes_only_counts(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "count": 300,
                "entries": [
                    {
                        "business_profile": f"application-{index % 5}",
                        "secret": "not returned",
                    }
                    for index in range(300)
                ],
            }
        ),
        encoding="utf-8",
    )

    assert _regular_catalog_record(manifest) == {
        "id": "regular",
        "title": "Regular worker rotation",
        "supported": True,
        "application_count": 5,
        "variant_count": 300,
        "support_reason": "Ready for continuous catalog rotation",
    }


def test_regular_catalog_summary_fails_closed_for_invalid_metadata(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "count": 300,
                "entries": [{"business_profile": "../../arbitrary"}],
            }
        ),
        encoding="utf-8",
    )

    result = _regular_catalog_record(manifest)

    assert result["supported"] is False
    assert result["application_count"] is None
    assert result["variant_count"] is None


def test_regular_mode_starts_and_stops_only_the_configured_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coordinator = object.__new__(FixtureCoordinator)
    coordinator.config = SimpleNamespace(
        output_root=tmp_path,
        resolved_regular_stop_marker=tmp_path / "REGULAR_STOP",
    )
    coordinator.worker_config = SimpleNamespace(resolved_stop_marker=tmp_path / "FIXTURE_STOP")
    coordinator._regular_run = {
        "supported": True,
        "application_count": 5,
        "variant_count": 300,
    }
    coordinator._lock = threading.Lock()
    coordinator._state = RunState()
    coordinator._thread = None
    resumed: list[bool] = []
    paused: list[bool] = []
    monkeypatch.setattr(
        coordinator,
        "_resume_continuous_worker",
        lambda: resumed.append(True),
    )
    monkeypatch.setattr(
        coordinator,
        "_pause_continuous_worker",
        lambda: paused.append(True),
    )

    started = coordinator.start_regular()

    assert resumed == [True]
    assert started["phase"] == "regular"
    assert started["mode"] == "regular"
    assert started["message"] == ("Regular rotation running: 5 applications / 300 variants")

    stopping = coordinator.stop_regular()
    assert stopping["phase"] == "stopping"
    assert stopping["mode"] == "regular"
    coordinator._thread.join(timeout=5)
    assert paused == [True]
    assert coordinator.status()["phase"] == "stopped"


def test_regular_mode_can_use_a_separate_catalog_task_and_stop_marker(
    tmp_path: Path,
) -> None:
    registry = tmp_path / "matrix.yaml"
    electron = tmp_path / "electron.exe"
    desktop = tmp_path / "desktop.exe"
    for path in (registry, electron, desktop):
        path.write_text("placeholder", encoding="utf-8")
    fixture_catalog = tmp_path / "fixture-catalog"
    regular_catalog = tmp_path / "regular-catalog"
    fixture_catalog.mkdir()
    regular_catalog.mkdir()
    config = ControlConfig(
        registry_path=registry,
        catalog_root=fixture_catalog,
        output_root=tmp_path / "fixture-output",
        bundle_root=tmp_path / "bundles",
        electron_executable=electron,
        desktop_executable=desktop,
        desktop_recordings_root=tmp_path / "desktop-recordings",
        target_environment="stage",
        public_origin="https://fixture.example.test",
        regular_catalog_root=regular_catalog,
        regular_output_root=tmp_path / "regular-output",
        regular_stop_marker=tmp_path / "regular-output" / "STOP",
        regular_worker_task_name="InnervisionSynth24x7",
    )

    config.validate()

    assert config.resolved_regular_catalog_root == regular_catalog
    assert config.resolved_regular_output_root == tmp_path / "regular-output"
    assert config.resolved_regular_stop_marker == tmp_path / "regular-output" / "STOP"
    assert config.resolved_regular_worker_task_name == "InnervisionSynth24x7"


def test_regular_mode_resumes_only_the_separate_allowlisted_task(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coordinator = object.__new__(FixtureCoordinator)
    stop_marker = tmp_path / "regular" / "STOP"
    stop_marker.parent.mkdir()
    stop_marker.touch()
    coordinator.config = SimpleNamespace(
        resolved_regular_stop_marker=stop_marker,
        resolved_regular_worker_task_name="InnervisionSynth24x7",
    )
    commands: list[list[str]] = []
    monkeypatch.setattr(control_module.os, "name", "nt")
    monkeypatch.setattr(
        control_module,
        "_run_task",
        lambda command: commands.append(list(command)) or SimpleNamespace(returncode=0),
    )

    coordinator._resume_continuous_worker()

    assert not stop_marker.exists()
    assert commands == [
        ["schtasks.exe", "/Run", "/TN", "InnervisionSynth24x7"]
    ]


def test_regular_mode_waits_for_the_separate_task_to_stop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coordinator = object.__new__(FixtureCoordinator)
    regular_output = tmp_path / "regular"
    regular_output.mkdir()
    coordinator.config = SimpleNamespace(
        output_root=tmp_path / "fixtures",
        worker_task_name="Innervision Synth Worker",
        pause_timeout_seconds=5.0,
        resolved_regular_output_root=regular_output,
        resolved_regular_stop_marker=regular_output / "STOP",
        resolved_regular_worker_task_name="InnervisionSynth24x7",
    )
    states = iter((True, False))
    queried: list[str] = []
    monkeypatch.setattr(control_module.os, "name", "nt")
    monkeypatch.setattr(control_module.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        control_module,
        "_scheduled_task_running",
        lambda task_name: queried.append(task_name) or next(states),
    )

    coordinator._pause_continuous_worker()

    assert coordinator.config.resolved_regular_stop_marker.exists()
    assert queried == ["InnervisionSynth24x7", "InnervisionSynth24x7"]


def test_ui_exposes_regular_mode_without_accepting_operator_commands(
    tmp_path: Path,
) -> None:
    server = FixtureControlServer(_config(tmp_path), FakeCoordinator())  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, html = _request(server, "GET", "/")
        assert status == 200
        assert b"Worker modes" in html
        assert b"original Worker 02 rotation" in html
        assert b"/api/regular/start" in html
        assert b"/api/regular/stop" in html
        assert b"/api/desktop/recording/start" in html
        assert b"/api/desktop/recording/stop" in html
        assert b"Recent matrix runs" in html
        assert b"View exact Synth source JSON" in html
        assert b"Desktop stream" in html
        assert b"shell_command" not in html
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_recording_endpoints_are_fixed_empty_actions(tmp_path: Path) -> None:
    coordinator = FakeCoordinator()
    server = FixtureControlServer(_config(tmp_path), coordinator)  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, payload = _request(server, "GET", "/api/desktop/recording")
        assert status == 200
        assert json.loads(payload)["state"] == "stopped"

        status, payload = _request(
            server,
            "POST",
            "/api/desktop/recording/start",
            body="{}",
            csrf=True,
        )
        assert status == 200
        assert json.loads(payload)["state"] == "recording"
        assert coordinator.recording_started == 1

        status, payload = _request(
            server,
            "POST",
            "/api/desktop/recording/stop",
            body='{"command":"calc.exe"}',
            csrf=True,
        )
        assert status == 400
        assert coordinator.recording_stopped == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_recording_controller_invokes_only_fixed_desktop_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(tmp_path)
    config.desktop_recordings_root.mkdir(parents=True)
    active_stream = config.desktop_recordings_root / "active" / "stream-existing"
    active_stream.mkdir(parents=True)
    capture_state_path = config.desktop_capture_state_path
    capture_state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "lastKnownState": "STOPPED",
                "lastUserIntent": "STOPPED",
            }
        ),
        encoding="utf-8",
    )
    commands: list[list[str]] = []

    def run(command: list[str]) -> SimpleNamespace:
        commands.append(command)
        if command[-1] == "--stop-recording":
            active_stream.rmdir()
        capture_state_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "lastKnownState": (
                        "RECORDING" if command[-1] == "--start-recording" else "STOPPED"
                    ),
                    "lastUserIntent": (
                        "RECORDING" if command[-1] == "--start-recording" else "STOPPED"
                    ),
                }
            ),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0)

    controller = DesktopRecordingController(config)
    monkeypatch.setattr(control_module, "_run_task", run)

    assert controller.status()["state"] == "stopped"
    assert controller.status()["intent"] == "stopped"
    assert controller.status()["active_stream_count"] == 1
    assert controller.set_recording(recording=True)["state"] == "recording"
    assert controller.set_recording(recording=False)["state"] == "stopped"
    assert commands == [
        [str(config.desktop_executable), "--start-recording"],
        [str(config.desktop_executable), "--stop-recording"],
    ]


def test_recording_controller_uses_only_fixed_interactive_tasks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = replace(
        _config(tmp_path),
        desktop_recording_start_task_name="Innervision Desktop Recording Start",
        desktop_recording_stop_task_name="Innervision Desktop Recording Stop",
    )
    config.desktop_recordings_root.mkdir(parents=True)
    capture_state_path = config.desktop_capture_state_path
    capture_state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "lastKnownState": "DISCONNECTED",
                "lastUserIntent": "RECORDING",
            }
        ),
        encoding="utf-8",
    )
    commands: list[list[str]] = []

    def run(command: list[str]) -> SimpleNamespace:
        commands.append(command)
        starting = command[-1].endswith("Start")
        capture_state_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "lastKnownState": "RECORDING" if starting else "STOPPED",
                    "lastUserIntent": "RECORDING" if starting else "STOPPED",
                }
            ),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0)

    controller = DesktopRecordingController(config)
    monkeypatch.setattr(control_module, "_run_task", run)

    assert controller.status()["state"] == "disconnected"
    assert controller.status()["intent"] == "recording"
    assert controller.set_recording(recording=False)["state"] == "stopped"
    assert controller.set_recording(recording=True)["state"] == "recording"
    assert commands == [
        [
            "schtasks.exe",
            "/Run",
            "/TN",
            "Innervision Desktop Recording Stop",
        ],
        [
            "schtasks.exe",
            "/Run",
            "/TN",
            "Innervision Desktop Recording Start",
        ],
    ]


def test_recording_controller_accepts_durable_stop_intent_when_agent_state_lags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = replace(
        _config(tmp_path),
        desktop_recording_start_task_name="Innervision Desktop Recording Start",
        desktop_recording_stop_task_name="Innervision Desktop Recording Stop",
    )
    config.desktop_recordings_root.mkdir(parents=True)
    capture_state_path = config.desktop_capture_state_path
    capture_state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "lastKnownState": "RECORDING",
                "lastUserIntent": "RECORDING",
            }
        ),
        encoding="utf-8",
    )
    commands: list[list[str]] = []

    def run(command: list[str]) -> SimpleNamespace:
        commands.append(command)
        starting = command[-1].endswith("Start")
        capture_state_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "lastKnownState": "RECORDING",
                    "lastUserIntent": "RECORDING" if starting else "STOPPED",
                }
            ),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0)

    controller = DesktopRecordingController(config)
    monkeypatch.setattr(control_module, "_run_task", run)

    stopped = controller.set_recording(recording=False)
    assert stopped["state"] == "stopped"
    assert stopped["agent_state"] == "recording"
    assert stopped["intent"] == "stopped"
    assert controller.set_recording(recording=True)["state"] == "recording"
    assert commands == [
        [
            "schtasks.exe",
            "/Run",
            "/TN",
            "Innervision Desktop Recording Stop",
        ],
        [
            "schtasks.exe",
            "/Run",
            "/TN",
            "Innervision Desktop Recording Start",
        ],
    ]


def test_recording_controller_fails_closed_for_invalid_capture_state(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    config.desktop_recordings_root.mkdir(parents=True)
    config.desktop_capture_state_path.write_text(
        json.dumps({"lastKnownState": "../../RECORDING"}),
        encoding="utf-8",
    )

    status = DesktopRecordingController(config).status()

    assert status["state"] == "unknown"
    assert status["active_stream_count"] == 0


def test_recording_controller_returns_the_agent_stream_directory_id(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    stream = config.desktop_recordings_root / "active" / "01K4EVALSTREAM517"
    stream.mkdir(parents=True)
    controller = DesktopRecordingController(config)

    assert controller.active_stream_ids() == ("01K4EVALSTREAM517",)
    assert controller.wait_for_single_stream_id(timeout_seconds=0.01) == (
        "01K4EVALSTREAM517"
    )

    stream.rename(stream.parent / "..invalid")
    with pytest.raises(control_module.FixtureRunError, match="stream_id_invalid"):
        controller.wait_for_single_stream_id(timeout_seconds=0.01)


def test_run_source_contains_exact_verified_workflow_json(tmp_path: Path) -> None:
    workflow = {
        "name": "Exact source",
        "actions": [{"id": "action_001", "type": "click"}],
    }
    workflow_path = tmp_path / "workflow.json"
    raw = (json.dumps(workflow, sort_keys=True) + "\n").encode("utf-8")
    workflow_path.write_bytes(raw)
    entry = CatalogEntry(
        id="entry-0",
        index=0,
        name="Entry 0",
        workflow_path=workflow_path,
        app_path=tmp_path / "app",
        workflow_sha256=hashlib.sha256(raw).hexdigest(),
        app_sha256="1" * 64,
        expected_duration_seconds=1.0,
        weight=1.0,
        target_environments=("stage",),
        logical_action_ids=("action_001",),
        logical_action_count=1,
        workflow_iterations=1,
    )
    plan = build_fixture_run_plan(
        load_fixture_registry(FIXTURE_PATH),
        (entry,),
        "M1",
        variant_ids=("twin-a",),
    )

    payload = control_module._run_source_payload(
        request_id="a" * 32,
        plan=plan,
        entries=(entry,),
        code_revision="revision-1",
    )
    value = json.loads(payload)

    assert value["format"] == control_module.RUN_SOURCE_FORMAT
    assert value["request_id"] == "a" * 32
    assert value["software_sources"] == [
        {
            "catalog_entry_id": "entry-0",
            "name": "Entry 0",
            "workflow_sha256": entry.workflow_sha256,
            "workflow": workflow,
        }
    ]
    assert len(value["execution_plan"]) == 2


def test_published_run_source_is_hash_verified_on_read(tmp_path: Path) -> None:
    request_id = "a" * 32
    source = json.dumps(
        {
            "format": control_module.RUN_SOURCE_FORMAT,
            "request_id": request_id,
            "software_sources": [],
        }
    ).encode("utf-8")
    coordinator = object.__new__(FixtureCoordinator)
    coordinator.config = SimpleNamespace(bundle_root=tmp_path / "bundles")
    coordinator._state = RunState(
        mode="fixture",
        request_id=request_id,
        source_url=f"/api/runs/{request_id}/source",
        source_sha256=hashlib.sha256(source).hexdigest(),
    )
    run_root = coordinator.config.bundle_root / "control-runs" / request_id
    run_root.mkdir(parents=True)
    (run_root / "source.json").write_bytes(source)
    coordinator._persist_run_state(coordinator._state.public())

    assert coordinator.run_source(request_id) == source

    (run_root / "source.json").write_bytes(source + b" ")
    with pytest.raises(control_module.FixtureRunError, match="source_hash_mismatch"):
        coordinator.run_source(request_id)


class _FakeDesktopRecording:
    def __init__(self, *, prior_intent: str) -> None:
        self.prior_intent = prior_intent
        self.actions: list[bool] = []
        self.start_count = 0
        self.current_stream: str | None = "stream-before" if prior_intent == "recording" else None

    def status(self) -> dict[str, object]:
        return {"intent": self.prior_intent}

    def set_recording(self, *, recording: bool) -> dict[str, object]:
        self.actions.append(recording)
        if recording:
            self.start_count += 1
            self.current_stream = (
                "stream-eval" if self.start_count == 1 else "stream-restored"
            )
        else:
            self.current_stream = None
        return {"state": "recording" if recording else "stopped"}

    def wait_for_single_stream_id(self) -> str:
        assert self.current_stream is not None
        return self.current_stream


class _FakeFixtureRunner:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.prepared = 0

    def run_and_bundle(self, _case_id: str, **kwargs: object) -> SimpleNamespace:
        callback = kwargs["on_prepared"]
        assert callable(callback)
        callback(SimpleNamespace(), ())
        self.prepared += 1
        if self.fail:
            raise control_module.FixtureRunError("fixture_execution_failed")
        return SimpleNamespace(
            outcomes=(SimpleNamespace(successful=True),),
            bundle=SimpleNamespace(path=Path("bundle"), sha256="b" * 64),
        )


def _coordinator_for_execute(
    tmp_path: Path,
    *,
    prior_intent: str,
    fail: bool = False,
) -> tuple[FixtureCoordinator, _FakeDesktopRecording, list[str]]:
    coordinator = object.__new__(FixtureCoordinator)
    coordinator.config = SimpleNamespace(
        bundle_root=tmp_path / "bundles",
        output_root=tmp_path / "output",
        code_revision="revision-1",
        agent_version="agent-1",
    )
    coordinator.worker_config = SimpleNamespace(
        resolved_stop_marker=tmp_path / "FIXTURE_STOP",
    )
    coordinator.desktop_recording = _FakeDesktopRecording(prior_intent=prior_intent)
    coordinator.runner = _FakeFixtureRunner(fail=fail)
    coordinator._lock = threading.Lock()
    coordinator._thread = None
    coordinator._state = RunState(
        phase="queued",
        mode="fixture",
        request_id="a" * 32,
        case_id="M1",
        started_at="2026-09-01T00:00:00+00:00",
        total_executions=1,
    )
    resumed: list[str] = []
    coordinator._pause_continuous_worker = lambda: None  # type: ignore[method-assign]
    coordinator._resume_continuous_worker = lambda: resumed.append("resumed")  # type: ignore[method-assign]
    coordinator._publish_source_truth = (  # type: ignore[method-assign]
        lambda request_id, _plan, _entries: coordinator._set_state(
            source_url=f"/api/runs/{request_id}/source",
            source_sha256="c" * 64,
        )
    )
    return coordinator, coordinator.desktop_recording, resumed


def test_fixture_run_uses_dedicated_stream_and_restores_prior_recording(
    tmp_path: Path,
) -> None:
    coordinator, desktop, resumed = _coordinator_for_execute(
        tmp_path,
        prior_intent="recording",
    )

    coordinator._execute("a" * 32, "M1", ())

    status = coordinator.status()
    assert desktop.actions == [False, True, False, True]
    assert status["phase"] == "completed"
    assert status["stream_id"] == "stream-eval"
    assert status["source_url"] == f"/api/runs/{'a' * 32}/source"
    assert resumed == ["resumed"]
    assert coordinator.recent_runs()[0]["stream_id"] == "stream-eval"


def test_fixture_failure_still_stops_stream_and_resumes_worker(tmp_path: Path) -> None:
    coordinator, desktop, resumed = _coordinator_for_execute(
        tmp_path,
        prior_intent="stopped",
        fail=True,
    )

    coordinator._execute("a" * 32, "M1", ())

    status = coordinator.status()
    assert desktop.actions == [False, True, False]
    assert status["phase"] == "failed"
    assert status["message"] == "fixture_execution_failed"
    assert status["stream_id"] == "stream-eval"
    assert resumed == ["resumed"]
