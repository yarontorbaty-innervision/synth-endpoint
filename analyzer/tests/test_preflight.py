"""Security and viability contracts for fail-closed preflight probes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace

import pytest

from analyzer.preflight import (
    GIBIBYTE,
    DisplayInfo,
    PreflightConfig,
    PreflightDependencies,
    ProbeStatus,
    Provider,
    _windows_session_is_interactive,
    default_desktop_executable,
    format_human_report,
    probe_desktop_executable,
    probe_free_disk,
    probe_gemini_model,
    probe_gui_display,
    probe_ollama_model,
    probe_openai_model,
    probe_provider_model,
    probe_target_auth,
    run_preflight,
)


class StubResponse:
    def __init__(self, status_code: int, payload: object) -> None:
        self.status_code = status_code
        self.payload = payload

    def json(self) -> object:
        return self.payload


class RecordingGet:
    def __init__(
        self,
        response: StubResponse | None = None,
        error: Exception | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.calls: list[tuple[str, Mapping[str, str], float]] = []

    def __call__(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
    ) -> StubResponse:
        self.calls.append((url, dict(headers), timeout))
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


@pytest.mark.parametrize(
    ("session_id", "visible", "desktop", "session_name", "expected"),
    [
        (1, True, True, "", True),
        (1, True, True, "RDP-Tcp#1", True),
        (0, True, True, "Services", False),
        (1, False, True, "", False),
        (1, True, False, "", False),
    ],
)
def test_windows_interactivity_uses_own_visible_desktop_not_global_input(
    session_id: int,
    visible: bool,
    desktop: bool,
    session_name: str,
    expected: bool,
) -> None:
    assert (
        _windows_session_is_interactive(
            session_id=session_id,
            window_station_visible=visible,
            thread_desktop_present=desktop,
            session_name=session_name,
        )
        is expected
    )


def test_free_disk_serializes_non_secret_measurements() -> None:
    result = probe_free_disk(
        Path("/worker"),
        10.0,
        disk_usage=lambda _path: SimpleNamespace(
            total=100 * GIBIBYTE,
            free=12 * GIBIBYTE,
        ),
    )

    assert result.status is ProbeStatus.PASS
    assert json.loads(result.to_json())["details"]["free_gb"] == 12.0


def test_free_disk_fails_closed_on_pressure_and_measurement_error() -> None:
    pressured = probe_free_disk(
        Path("/worker"),
        10.0,
        disk_usage=lambda _path: SimpleNamespace(
            total=100 * GIBIBYTE,
            free=9 * GIBIBYTE,
        ),
    )

    secret = "disk-exception-secret"

    def broken_usage(_path: Path) -> object:
        raise RuntimeError(secret)

    broken = probe_free_disk(Path("/worker"), disk_usage=broken_usage)  # type: ignore[arg-type]

    assert pressured.blocking
    assert broken.blocking
    assert secret not in broken.to_json()


@pytest.mark.parametrize(
    ("display", "expected_status"),
    [
        (DisplayInfo("Windows", True, 1920, 1080, 96), ProbeStatus.PASS),
        (DisplayInfo("Windows", False, 1920, 1080, 96), ProbeStatus.FAIL),
        (DisplayInfo("macOS", True, 1440, 900), ProbeStatus.FAIL),
    ],
)
def test_gui_display_requires_interactive_minimum_dimensions(
    display: DisplayInfo,
    expected_status: ProbeStatus,
) -> None:
    result = probe_gui_display(display_reader=lambda: display)

    assert result.status is expected_status
    assert result.details["width"] == display.width
    assert result.details["height"] == display.height


def test_gui_display_sanitizes_system_errors() -> None:
    secret = "display-exception-secret"

    def broken_display() -> DisplayInfo:
        raise RuntimeError(secret)

    result = probe_gui_display(display_reader=broken_display)

    assert result.blocking
    assert secret not in result.to_json()


def test_desktop_executable_is_required_and_injectable(tmp_path: Path) -> None:
    executable = tmp_path / "Innervision Desktop.exe"

    missing = probe_desktop_executable(executable, path_is_file=lambda _path: False)
    present = probe_desktop_executable(executable, path_is_file=lambda _path: True)
    unconfigured = probe_desktop_executable(None)

    assert missing.blocking
    assert present.passed
    assert unconfigured.blocking


def test_default_desktop_paths_cover_windows_and_macos() -> None:
    windows = default_desktop_executable(
        "Windows",
        environ={"LOCALAPPDATA": r"C:\Users\worker\AppData\Local"},
    )
    macos = default_desktop_executable("Darwin", environ={})

    assert windows is not None and windows.name == "Innervision Desktop.exe"
    assert macos is not None and macos.name == "Innervision Desktop"
    assert default_desktop_executable("Linux", environ={}) is None


def test_target_auth_uses_environment_bearer_header_only() -> None:
    secret = "target-secret-value"
    request = RecordingGet(StubResponse(204, {}))

    result = probe_target_auth(
        "https://stage.example.test/api/auth/check",
        "STAGE_AUTH_TOKEN",
        environ={"STAGE_AUTH_TOKEN": secret},
        http_get=request,
    )

    assert result.passed
    assert len(request.calls) == 1
    url, headers, _timeout = request.calls[0]
    assert secret not in url
    assert headers["Authorization"] == f"Bearer {secret}"
    assert secret not in result.to_json()
    assert "stage.example.test" not in result.to_json()


@pytest.mark.parametrize(
    "url",
    [
        "http://stage.example.test/auth",
        "https://user:password@stage.example.test/auth",
        "https://stage.example.test/auth?token=secret",
        "not-a-url",
    ],
)
def test_target_auth_rejects_unsafe_urls_without_requesting(url: str) -> None:
    request = RecordingGet(StubResponse(200, {}))

    result = probe_target_auth(
        url,
        environ={"SYNTH_TARGET_AUTH_TOKEN": "secret"},
        http_get=request,
    )

    assert result.blocking
    assert request.calls == []
    assert "secret" not in result.to_json()


@pytest.mark.parametrize(
    "token_env",
    [
        "GEMINI_API_KEY",
        "openai_api_key",
        "AWS_SECRET_ACCESS_KEY",
        "PATH",
        "pythonutf8",
    ],
)
def test_target_auth_rejects_provider_and_child_reserved_environment_names(
    token_env: str,
) -> None:
    request = RecordingGet(StubResponse(200, {}))

    result = probe_target_auth(
        "https://stage.example.test/auth",
        token_env,
        environ={token_env: "reserved-name-secret"},
        http_get=request,
    )

    assert result.blocking
    assert result.summary.endswith("name is reserved.")
    assert request.calls == []
    assert "reserved-name-secret" not in result.to_json()


def test_target_auth_fails_closed_without_credential_and_redacts_errors() -> None:
    missing = probe_target_auth("https://stage.example.test/auth", environ={})
    secret = "network-exception-secret"
    request = RecordingGet(error=RuntimeError(secret))
    failed = probe_target_auth(
        "https://stage.example.test/auth",
        environ={"SYNTH_TARGET_AUTH_TOKEN": secret},
        http_get=request,
    )

    assert missing.blocking
    assert failed.blocking
    assert secret not in failed.to_json()


def test_target_auth_rejects_environment_secret_embedded_in_url() -> None:
    secret = "environment-secret-in-path"
    request = RecordingGet(StubResponse(200, {}))

    result = probe_target_auth(
        f"https://stage.example.test/auth/{secret}",
        environ={"SYNTH_TARGET_AUTH_TOKEN": secret},
        http_get=request,
    )

    assert result.blocking
    assert request.calls == []
    assert secret not in result.to_json()


def test_target_auth_is_optional_only_when_not_requested() -> None:
    result = probe_target_auth(None, environ={})

    assert result.status is ProbeStatus.SKIP
    assert not result.required
    assert not result.blocking


def test_ollama_probe_lists_models_without_inference() -> None:
    request = RecordingGet(
        StubResponse(
            200,
            {"models": [{"name": "moondream:latest"}, {"name": "llava:13b"}]},
        )
    )

    result = probe_ollama_model("moondream", http_get=request)

    assert result.passed
    assert request.calls[0][0] == "http://localhost:11434/api/tags"
    assert "/api/generate" not in request.calls[0][0]


def test_openai_probe_lists_models_with_environment_header_only() -> None:
    secret = "openai-secret-value"
    request = RecordingGet(StubResponse(200, {"data": [{"id": "gpt-4o"}]}))

    result = probe_openai_model(
        "gpt-4o",
        environ={"OPENAI_API_KEY": secret},
        http_get=request,
    )

    assert result.passed
    url, headers, _timeout = request.calls[0]
    assert url == "https://api.openai.com/v1/models"
    assert "/chat/completions" not in url
    assert secret not in url
    assert headers["Authorization"] == f"Bearer {secret}"
    assert secret not in result.to_json()


def test_gemini_probe_reads_metadata_with_environment_header_only() -> None:
    secret = "gemini-secret-value"
    request = RecordingGet(
        StubResponse(200, {"name": "models/gemini-3.5-flash-lite"})
    )

    result = probe_gemini_model(
        "gemini-3.5-flash-lite",
        environ={"GEMINI_API_KEY": secret},
        http_get=request,
    )

    assert result.passed
    url, headers, _timeout = request.calls[0]
    assert url.endswith("/v1beta/models/gemini-3.5-flash-lite")
    assert ":generateContent" not in url
    assert secret not in url
    assert headers["X-goog-api-key"] == secret
    assert secret not in result.to_json()


@pytest.mark.parametrize(
    ("provider", "environment"),
    [
        (Provider.OPENAI, {}),
        (Provider.GEMINI, {}),
    ],
)
def test_cloud_provider_probe_fails_without_environment_credential(
    provider: Provider,
    environment: Mapping[str, str],
) -> None:
    request = RecordingGet(StubResponse(200, {}))

    result = probe_provider_model(
        provider,
        environ=environment,
        http_get=request,
    )

    assert result.blocking
    assert request.calls == []


@pytest.mark.parametrize(
    ("probe", "environment"),
    [
        (probe_openai_model, {"OPENAI_API_KEY": "provider-exception-secret"}),
        (probe_gemini_model, {"GEMINI_API_KEY": "provider-exception-secret"}),
    ],
)
def test_cloud_provider_network_errors_are_redacted(
    probe: object,
    environment: Mapping[str, str],
) -> None:
    secret = "provider-exception-secret"
    request = RecordingGet(error=RuntimeError(secret))
    probe_function = probe
    assert callable(probe_function)

    result = probe_function(  # type: ignore[operator]
        "missing-model",
        environ=environment,
        http_get=request,
    )

    assert result.blocking
    assert secret not in result.to_json()


def test_requested_provider_model_absence_blocks_startup() -> None:
    request = RecordingGet(StubResponse(200, {"data": [{"id": "other-model"}]}))

    result = probe_provider_model(
        Provider.OPENAI,
        "gpt-4o",
        environ={"OPENAI_API_KEY": "secret"},
        http_get=request,
    )

    assert result.blocking


def test_run_preflight_serializes_all_probes_and_fails_closed(tmp_path: Path) -> None:
    executable = tmp_path / "desktop"
    dependencies = PreflightDependencies(
        disk_usage=lambda _path: SimpleNamespace(
            total=100 * GIBIBYTE,
            free=50 * GIBIBYTE,
        ),
        display_reader=lambda: DisplayInfo("Windows", True, 1920, 1080, 96),
        path_is_file=lambda path: path == executable,
        http_get=RecordingGet(StubResponse(200, {})),
    )

    report = run_preflight(
        PreflightConfig(desktop_executable=executable),
        dependencies=dependencies,
        environ={},
    )
    serialized = json.loads(report.to_json())

    assert report.passed
    assert serialized["passed"] is True
    assert [result["name"] for result in serialized["results"]] == [
        "free_disk",
        "gui_display",
        "desktop_executable",
        "target_auth",
        "provider_model",
    ]
    assert "Preflight passed." in format_human_report(report)

    failed = run_preflight(
        PreflightConfig(desktop_executable=executable, minimum_free_gb=60.0),
        dependencies=dependencies,
        environ={},
    )
    assert not failed.passed
    assert [result.name for result in failed.failures] == ["free_disk"]
    assert "Preflight failed." in format_human_report(failed)
