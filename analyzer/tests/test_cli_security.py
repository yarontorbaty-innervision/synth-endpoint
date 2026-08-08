"""CLI contracts that keep credentials out of process arguments."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from analyzer import preflight as preflight_module
from analyzer.cli import main
from analyzer.orchestrator import main as orchestrator_main
from analyzer.orchestrator.human_behavior import BEHAVIOR_PROFILES
from analyzer.preflight import (
    PreflightConfig,
    PreflightReport,
    ProbeResult,
    ProbeStatus,
    Provider,
)


def _report(*, passed: bool) -> PreflightReport:
    status = ProbeStatus.PASS if passed else ProbeStatus.FAIL
    return PreflightReport(
        (
            ProbeResult(
                name="test_probe",
                status=status,
                required=True,
                summary="controlled result",
            ),
        )
    )


def test_preflight_cli_emits_json_and_forwards_non_secret_configuration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: list[PreflightConfig] = []

    def fake_run(config: PreflightConfig) -> PreflightReport:
        captured.append(config)
        return _report(passed=True)

    monkeypatch.setattr(preflight_module, "run_preflight", fake_run)
    executable = tmp_path / "Innervision Desktop.exe"

    result = CliRunner().invoke(
        main,
        [
            "preflight",
            "--json",
            "--disk-path",
            str(tmp_path),
            "--min-free-gb",
            "25",
            "--desktop-executable",
            str(executable),
            "--target-auth-url",
            "https://stage.example.test/auth",
            "--target-auth-token-env",
            "STAGE_TOKEN",
            "--provider",
            "gemini",
            "--model",
            "gemini-3.5-flash",
        ],
    )

    assert result.exit_code == 0
    assert json.loads(result.output)["passed"] is True
    assert captured == [
        PreflightConfig(
            disk_path=tmp_path,
            minimum_free_gb=25.0,
            desktop_executable=executable,
            target_auth_url="https://stage.example.test/auth",
            target_auth_token_env="STAGE_TOKEN",
            provider=Provider.GEMINI,
            model="gemini-3.5-flash",
        )
    ]


def test_preflight_cli_exits_nonzero_after_rendering_required_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        preflight_module,
        "run_preflight",
        lambda _config: _report(passed=False),
    )

    json_result = CliRunner().invoke(main, ["preflight", "--json"])
    human_result = CliRunner().invoke(main, ["preflight"])

    assert json_result.exit_code == 1
    assert json.loads(json_result.output)["passed"] is False
    assert human_result.exit_code == 1
    assert "[FAIL] test_probe" in human_result.output
    assert "Preflight failed." in human_result.output


@pytest.mark.parametrize(
    "arguments",
    [
        ["analyze-vlm", "--api-key=argv-secret"],
        ["analyze-vlm", "-k", "argv-secret"],
        ["analyze-vlm", "-kargv-secret"],
        ["extend", "--gemini-key=argv-secret"],
        ["extend", "-k", "argv-secret"],
        ["from-prompt", "--gemini-key", "argv-secret"],
        ["from-prompt", "-k", "argv-secret"],
        ["extend-video", "--api-key", "argv-secret"],
        ["extend-video", "-k", "argv-secret"],
        ["preflight", "--api-key", "argv-secret"],
        ["preflight", "--gemini-key=argv-secret"],
    ],
)
def test_click_commands_reject_secret_argv_flags_without_echoing_values(
    arguments: list[str],
) -> None:
    result = CliRunner().invoke(main, arguments)

    assert result.exit_code == 2
    assert "No such option" in result.output
    assert "argv-secret" not in result.output


def test_click_help_exposes_no_api_key_valued_options() -> None:
    runner = CliRunner()

    for command in (
        "preflight",
        "analyze-vlm",
        "extend",
        "from-prompt",
        "extend-video",
    ):
        result = runner.invoke(main, [command, "--help"])
        assert result.exit_code == 0
        assert "--api-key" not in result.output
        assert "--gemini-key" not in result.output


@pytest.mark.parametrize(
    ("provider", "environment_name"),
    [("openai", "OPENAI_API_KEY"), ("gemini", "GEMINI_API_KEY")],
)
def test_analyze_vlm_missing_key_error_names_environment_only(
    provider: str,
    environment_name: str,
    tmp_path: Path,
) -> None:
    video = tmp_path / "recording.mp4"
    video.write_bytes(b"not-read-before-key-validation")

    result = CliRunner().invoke(
        main,
        [
            "analyze-vlm",
            "--input",
            str(video),
            "--output",
            str(tmp_path / "workflow.json"),
            "--provider",
            provider,
        ],
        env={environment_name: ""},
    )

    assert result.exit_code == 1
    assert f"Set {environment_name} in the environment." in result.output
    assert "--api-key" not in result.output


@pytest.mark.parametrize(
    "secret_arguments",
    [
        ["--api-key", "orchestrator-argv-secret"],
        ["--api-key=orchestrator-argv-secret"],
        ["--gemini-key", "orchestrator-argv-secret"],
        ["-k", "orchestrator-argv-secret"],
        ["-korchestrator-argv-secret"],
    ],
)
def test_orchestrator_parser_rejects_api_key_argv_without_echoing_value(
    secret_arguments: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(orchestrator_main, "argparse", argparse, raising=False)
    monkeypatch.setattr(
        orchestrator_main,
        "BEHAVIOR_PROFILES",
        BEHAVIOR_PROFILES,
        raising=False,
    )

    parser = orchestrator_main.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "--workflow",
                "workflow.json",
                *secret_arguments,
            ]
        )

    error_output = capsys.readouterr().err
    assert "API key arguments are not supported" in error_output
    assert "set GEMINI_API_KEY in the environment" in error_output
    assert "orchestrator-argv-secret" not in error_output


@pytest.mark.parametrize(
    ("sample_rate_arguments", "expected"),
    [
        ([], 0.10),
        (["--verify-sample-rate", "0"], 0.0),
        (["--verify-sample-rate", "0.25"], 0.25),
        (["--verify-sample-rate", "1"], 1.0),
    ],
)
def test_orchestrator_parser_defaults_and_preserves_sample_rate_overrides(
    monkeypatch: pytest.MonkeyPatch,
    sample_rate_arguments: list[str],
    expected: float,
) -> None:
    monkeypatch.setattr(orchestrator_main, "argparse", argparse, raising=False)
    monkeypatch.setattr(
        orchestrator_main,
        "BEHAVIOR_PROFILES",
        BEHAVIOR_PROFILES,
        raising=False,
    )

    args = orchestrator_main.build_parser().parse_args(
        ["--workflow", "workflow.json", *sample_rate_arguments]
    )

    assert args.verify_sample_rate == pytest.approx(expected)


@pytest.mark.parametrize(
    "sample_rate",
    ["not-a-number", "nan", "inf", "-inf", "-0.01", "1.01"],
)
def test_orchestrator_parser_rejects_invalid_sample_rates(
    monkeypatch: pytest.MonkeyPatch,
    sample_rate: str,
) -> None:
    monkeypatch.setattr(orchestrator_main, "argparse", argparse, raising=False)
    monkeypatch.setattr(
        orchestrator_main,
        "BEHAVIOR_PROFILES",
        BEHAVIOR_PROFILES,
        raising=False,
    )

    with pytest.raises(SystemExit):
        orchestrator_main.build_parser().parse_args(
            [
                "--workflow",
                "workflow.json",
                "--verify-sample-rate",
                sample_rate,
            ]
        )


def test_orchestrator_missing_gemini_environment_key_fails_before_work(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(orchestrator_main, "os", os, raising=False)
    args = SimpleNamespace(
        gemini_model="gemini-3.5-flash-lite",
        verify_sample_rate=0.1,
        llm_usage_path=None,
        verify=True,
        provider="gemini",
        smart_distractions=False,
    )

    success = asyncio.run(orchestrator_main.run(args))

    assert success is False
    assert "Set GEMINI_API_KEY in the environment." in capsys.readouterr().out


def test_orchestrator_rejects_unpriced_gemini_model_before_work(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "environment-only-key")
    monkeypatch.setattr(orchestrator_main, "os", os, raising=False)
    args = SimpleNamespace(
        gemini_model="gemini-unpriced-preview",
        verify_sample_rate=0.1,
        llm_usage_path=None,
        verify=True,
        provider="gemini",
        smart_distractions=False,
    )

    success = asyncio.run(orchestrator_main.run(args))

    assert success is False
    assert "not present in the verification price card" in capsys.readouterr().out


@pytest.mark.parametrize(
    "secret_arguments",
    [
        ["--api-key", "script-argv-secret"],
        ["--api-key=script-argv-secret"],
        ["--gemini-key=script-argv-secret"],
        ["-k", "script-argv-secret"],
        ["-kscript-argv-secret"],
    ],
)
def test_generate_app_script_rejects_secret_argv_without_echoing_value(
    secret_arguments: list[str],
) -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "generate-app.sh"

    result = subprocess.run(
        ["bash", str(script), *secret_arguments],
        check=False,
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr

    assert result.returncode == 1
    assert "set GEMINI_API_KEY in the environment" in output
    assert "script-argv-secret" not in output
