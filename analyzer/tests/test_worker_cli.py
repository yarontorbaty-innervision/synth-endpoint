"""Public CLI contracts for the self-healing worker."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from analyzer import worker as worker_module
from analyzer.cli import main
from analyzer.preflight import PreflightConfig
from analyzer.worker import OutcomeStatus, WorkerConfig, WorkerError


def _required_arguments(tmp_path: Path) -> list[str]:
    return [
        "worker",
        "run",
        "--catalog-root",
        str(tmp_path / "catalog"),
        "--output-root",
        str(tmp_path / "worker-output"),
        "--electron-executable",
        str(tmp_path / "electron"),
        "--desktop-executable",
        str(tmp_path / "Innervision Desktop"),
        "--target-environment",
        "stage",
    ]


def test_worker_cli_forwards_exact_non_secret_config_and_emits_json_summary(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: list[WorkerConfig] = []

    class FakeWorker:
        def __init__(self, config: WorkerConfig):
            captured.append(config)

        def run(self) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(rotation=41, status=OutcomeStatus.SUCCESS),
                SimpleNamespace(rotation=42, status=OutcomeStatus.FAILED),
                SimpleNamespace(rotation=42, status=OutcomeStatus.TIMEOUT),
            ]

    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    catalog_root = tmp_path / "catalog"
    output_root = tmp_path / "worker-output"
    electron = tmp_path / "electron"
    desktop = tmp_path / "Innervision Desktop"
    stop_marker = tmp_path / "operator-stop"
    result = CliRunner().invoke(
        main,
        [
            "worker",
            "run",
            "--catalog-root",
            str(catalog_root),
            "--output-root",
            str(output_root),
            "--manifest",
            "manifests/stage.json",
            "--electron-executable",
            str(electron),
            "--desktop-executable",
            str(desktop),
            "--target-environment",
            "stage-blue",
            "--playback-mode",
            "verified",
            "--gemini-model",
            "gemini-3.5-flash-lite",
            "--verify-sample-rate",
            "0.25",
            "--random-seed",
            "77",
            "--recent-history-count",
            "5",
            "--max-attempts-per-scenario",
            "4",
            "--retry-backoff-initial-seconds",
            "2",
            "--retry-backoff-max-seconds",
            "8",
            "--quarantine-after-failures",
            "2",
            "--quarantine-seconds",
            "45",
            "--completion-timeout-multiplier",
            "1.5",
            "--completion-grace-seconds",
            "12",
            "--max-completion-seconds",
            "600",
            "--poll-interval-seconds",
            "0.25",
            "--heartbeat-interval-seconds",
            "3",
            "--cooldown-min-seconds",
            "4",
            "--cooldown-max-seconds",
            "9",
            "--process-termination-grace-seconds",
            "2",
            "--desktop-startup-stability-seconds",
            "6",
            "--retention-max-age-seconds",
            "86400",
            "--retention-max-bytes",
            "123456",
            "--playback-speed",
            "1.25",
            "--behavior-profile",
            "careful",
            "--max-rotations",
            "2",
            "--stop-marker",
            str(stop_marker),
            "--min-free-gb",
            "7.5",
            "--min-display-width",
            "1600",
            "--min-display-height",
            "900",
            "--target-auth-url",
            "https://stage.example.test/api/synthetic/health",
            "--target-auth-token-env",
            "STAGE_SYNTH_TOKEN",
            "--preflight-timeout-seconds",
            "4.5",
            "--json",
        ],
    )

    assert result.exit_code == 1, result.output
    expected_preflight = PreflightConfig(
        disk_path=output_root,
        minimum_free_gb=7.5,
        minimum_display_width=1600,
        minimum_display_height=900,
        desktop_executable=desktop,
        target_auth_url="https://stage.example.test/api/synthetic/health",
        target_auth_token_env="STAGE_SYNTH_TOKEN",
        timeout_seconds=4.5,
    )
    assert captured == [
        WorkerConfig(
            catalog_root=catalog_root,
            output_root=output_root,
            manifest_path=Path("manifests/stage.json"),
            electron_executable=electron,
            desktop_executable=desktop,
            target_environment="stage-blue",
            preflight_config=expected_preflight,
            stop_marker=stop_marker,
            playback_mode="verified",
            gemini_model="gemini-3.5-flash-lite",
            random_seed=77,
            recent_history_count=5,
            max_attempts_per_scenario=4,
            retry_backoff_initial_seconds=2.0,
            retry_backoff_max_seconds=8.0,
            quarantine_after_failures=2,
            quarantine_seconds=45.0,
            completion_timeout_multiplier=1.5,
            completion_grace_seconds=12.0,
            max_completion_seconds=600.0,
            poll_interval_seconds=0.25,
            heartbeat_interval_seconds=3.0,
            cooldown_min_seconds=4.0,
            cooldown_max_seconds=9.0,
            process_termination_grace_seconds=2.0,
            desktop_startup_stability_seconds=6.0,
            retention_max_age_seconds=86400.0,
            retention_max_bytes=123456,
            playback_speed=1.25,
            behavior_profile="careful",
            verify_sample_rate=0.25,
            max_rotations=2,
        )
    ]
    assert json.loads(result.output) == {
        "attempts": 3,
        "failed": 1,
        "max_rotations": 2,
        "output_root": str(output_root),
        "rotations": 2,
        "status": "failed",
        "stop_marker": str(stop_marker),
        "stopped": 0,
        "success": 1,
        "timeout": 1,
    }


def test_worker_cli_prints_concise_human_summary_for_bounded_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeWorker:
        def __init__(self, _config: WorkerConfig):
            pass

        def run(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(rotation=1, status=OutcomeStatus.SUCCESS)]

    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    result = CliRunner().invoke(
        main,
        [*_required_arguments(tmp_path), "--max-rotations", "1"],
    )

    assert result.exit_code == 0, result.output
    assert "Worker run completed: 1/1 rotations, 1 attempts." in result.output
    assert "Outcomes: success=1, failed=0, timeout=0, stopped=0" in result.output
    assert str(tmp_path / "worker-output" / "STOP") in result.output


def test_worker_cli_indefinite_mode_uses_jsonl_without_terminal_summary(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: list[WorkerConfig] = []

    class FakeWorker:
        def __init__(self, config: WorkerConfig):
            captured.append(config)

        def run(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(rotation=1, status=OutcomeStatus.STOPPED)]

    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    result = CliRunner().invoke(main, _required_arguments(tmp_path))

    assert result.exit_code == 0
    assert result.output == ""
    assert captured[0].max_rotations is None
    assert captured[0].playback_mode == "deterministic"
    assert captured[0].gemini_model is None
    assert captured[0].verify_sample_rate == pytest.approx(0.10)


@pytest.mark.parametrize("sample_rate", [0.0, 1.0])
def test_worker_cli_preserves_explicit_sample_rate_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    sample_rate: float,
) -> None:
    captured: list[WorkerConfig] = []

    class FakeWorker:
        def __init__(self, config: WorkerConfig):
            captured.append(config)

        def run(self) -> list[SimpleNamespace]:
            return []

    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    result = CliRunner().invoke(
        main,
        [
            *_required_arguments(tmp_path),
            "--playback-mode",
            "verified",
            "--gemini-model",
            "gemini-3.5-flash-lite",
            "--verify-sample-rate",
            str(sample_rate),
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured[0].verify_sample_rate == sample_rate


def test_worker_cli_exposes_only_controlled_worker_error_reason(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeWorker:
        def __init__(self, _config: WorkerConfig):
            pass

        def run(self) -> list[SimpleNamespace]:
            raise WorkerError("catalog_hash_mismatch", "Bearer worker-error-secret")

    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    result = CliRunner().invoke(
        main,
        [*_required_arguments(tmp_path), "--max-rotations", "1"],
    )

    assert result.exit_code == 1
    assert "Error: catalog_hash_mismatch" in result.output
    assert "worker-error-secret" not in result.output
    assert "Bearer" not in result.output


@pytest.mark.parametrize(
    "secret_arguments",
    [
        ["--api-key", "worker-argv-secret"],
        ["--api-key=worker-argv-secret"],
        ["--gemini-key", "worker-argv-secret"],
        ["--gemini-key=worker-argv-secret"],
        ["--target-auth-token", "worker-argv-secret"],
        ["--cloud-credentials=worker-argv-secret"],
        ["-kworker-argv-secret"],
    ],
)
def test_worker_cli_rejects_secret_value_options_without_echoing_values(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    secret_arguments: list[str],
) -> None:
    called = False

    class FakeWorker:
        def __init__(self, _config: WorkerConfig):
            nonlocal called
            called = True

    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    result = CliRunner().invoke(
        main,
        [*_required_arguments(tmp_path), *secret_arguments],
    )

    assert result.exit_code == 2
    assert "No such option" in result.output
    assert "worker-argv-secret" not in result.output
    assert called is False


def test_worker_cli_help_documents_environment_only_credentials() -> None:
    result = CliRunner().invoke(main, ["worker", "run", "--help"])

    assert result.exit_code == 0
    assert "--target-auth-token-env" in result.output
    assert "GEMINI_API_KEY stays environment-only" in result.output
    assert "--api-key" not in result.output
    assert "--gemini-key" not in result.output


def test_worker_cli_rejects_gemini_model_in_deterministic_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    called = False

    class FakeWorker:
        def __init__(self, _config: WorkerConfig):
            nonlocal called
            called = True

    monkeypatch.setattr(worker_module, "Worker", FakeWorker)
    result = CliRunner().invoke(
        main,
        [
            *_required_arguments(tmp_path),
            "--gemini-model",
            "gemini-3.5-flash-lite",
        ],
    )

    assert result.exit_code == 1
    assert "--gemini-model requires --playback-mode verified." in result.output
    assert called is False
