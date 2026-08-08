"""Tests for the standalone Phase 0 soak summary."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest


def _load_summary_module() -> ModuleType:
    script = Path(__file__).parents[2] / "scripts" / "summarize-worker-soak.py"
    spec = importlib.util.spec_from_file_location("_worker_soak_summary", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


summary_module = _load_summary_module()
UTC = timezone.utc  # noqa: UP017 - local test runner uses Python 3.9


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(record, sort_keys=True) + "\n" for record in records),
        encoding="utf-8",
    )


def _passing_output(root: Path, start: datetime, end: datetime) -> None:
    heartbeats = [
        {
            "timestamp": _timestamp(start + timedelta(seconds=offset)),
            "phase": "attempt_running",
            "desktop_alive": True,
            "synth_alive": True,
        }
        for offset in range(0, int((end - start).total_seconds()) + 1, 15)
    ]
    outcomes = [
        {
            "timestamp": _timestamp(start + timedelta(seconds=45 + index * 45)),
            "rotation": index + 1,
            "status": "success",
            "action_count": 3,
            "screenshot_count": 3,
        }
        for index in range(2)
    ]
    states = [
        {
            "timestamp": _timestamp(start + timedelta(seconds=5 + index * 45)),
            "event": "rotation_selected",
            "rotation": index + 1,
        }
        for index in range(2)
    ]
    qualifications = [
        {
            "schema": summary_module.QUALIFICATION_SCHEMA,
            "ended_at_utc": _timestamp(start + timedelta(seconds=20 + index)),
            "mode": mode,
            "status": "passed",
            "fault": {
                "recovery_seconds": 10.0 + index,
                "cleanup_complete": True,
            },
        }
        for index, mode in enumerate(("WorkerCrash", "SynthCrash", "DesktopCrash"))
    ]
    _write_jsonl(root / "heartbeat.jsonl", heartbeats)
    _write_jsonl(root / "outcomes.jsonl", outcomes)
    _write_jsonl(root / "state.jsonl", states)
    _write_jsonl(root / "qualification.jsonl", qualifications)


def test_summary_passes_healthy_window_and_reports_all_metrics(tmp_path: Path) -> None:
    start = datetime(2026, 8, 7, tzinfo=UTC)
    end = start + timedelta(minutes=2)
    _passing_output(tmp_path, start, end)

    summary = summary_module.summarize_worker_soak(
        tmp_path,
        start=start,
        end=end,
    )

    assert summary["schema"] == summary_module.SUMMARY_SCHEMA
    assert summary["status"] == "pass"
    metrics = summary["metrics"]
    assert metrics["process_availability"] == pytest.approx(1.0)
    assert metrics["max_heartbeat_gap_seconds"] == pytest.approx(15.0)
    assert metrics["rotations"] == 2
    assert metrics["action_success_rate"] == pytest.approx(1.0)
    assert metrics["capture_success_rate"] == pytest.approx(1.0)
    assert metrics["crash_recoveries_observed"] == 3
    assert metrics["crash_recoveries_passed"] == 3
    assert metrics["fatal_events"] == 0
    assert all(check["passed"] for check in summary["checks"].values())


def test_summary_fails_gaps_quality_recovery_fatals_and_malformed_jsonl(
    tmp_path: Path,
) -> None:
    start = datetime(2026, 8, 7, tzinfo=UTC)
    end = start + timedelta(minutes=3)
    _write_jsonl(
        tmp_path / "heartbeat.jsonl",
        [
            {"timestamp": _timestamp(start), "desktop_alive": True, "synth_alive": True},
            {
                "timestamp": _timestamp(start + timedelta(minutes=2)),
                "desktop_alive": True,
                "synth_alive": True,
            },
        ],
    )
    with (tmp_path / "heartbeat.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("{not-json}\n")
    _write_jsonl(
        tmp_path / "outcomes.jsonl",
        [
            {
                "timestamp": _timestamp(start + timedelta(seconds=30)),
                "rotation": 1,
                "status": "success",
                "action_count": 2,
                "screenshot_count": 2,
            },
            {
                "timestamp": _timestamp(start + timedelta(seconds=90)),
                "rotation": 2,
                "status": "failed",
                "action_count": 0,
                "screenshot_count": 0,
            },
        ],
    )
    _write_jsonl(
        tmp_path / "state.jsonl",
        [
            {
                "timestamp": _timestamp(start + timedelta(seconds=100)),
                "event": "fatal_error",
            }
        ],
    )
    _write_jsonl(
        tmp_path / "qualification.jsonl",
        [
            {
                "schema": summary_module.QUALIFICATION_SCHEMA,
                "ended_at_utc": _timestamp(start + timedelta(seconds=110)),
                "mode": "WorkerCrash",
                "status": "failed",
                "fault": {"recovery_seconds": 120.0, "cleanup_complete": True},
            }
        ],
    )

    summary = summary_module.summarize_worker_soak(
        tmp_path,
        start=start,
        end=end,
    )

    assert summary["status"] == "fail"
    checks = summary["checks"]
    assert checks["process_availability"]["passed"] is False
    assert checks["max_heartbeat_gap_seconds"]["passed"] is False
    assert checks["action_success_rate"]["passed"] is False
    assert checks["capture_success_rate"]["passed"] is False
    assert checks["crash_recovery"]["passed"] is False
    assert checks["fatal_events"]["passed"] is False
    assert checks["qualification_failures"]["passed"] is False
    assert checks["parse_errors"]["passed"] is False


def test_summary_filters_out_of_window_outcomes_state_and_qualification(
    tmp_path: Path,
) -> None:
    start = datetime(2026, 8, 7, 1, tzinfo=UTC)
    end = start + timedelta(minutes=1)
    _passing_output(tmp_path, start, end)
    with (tmp_path / "state.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "timestamp": _timestamp(start - timedelta(hours=1)),
                    "event": "fatal_error",
                }
            )
            + "\n"
        )
    with (tmp_path / "qualification.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "schema": summary_module.QUALIFICATION_SCHEMA,
                    "ended_at_utc": _timestamp(end + timedelta(hours=1)),
                    "mode": "NetworkOutage",
                    "status": "failed",
                    "fault": {"cleanup_complete": False},
                }
            )
            + "\n"
        )

    summary = summary_module.summarize_worker_soak(
        tmp_path,
        start=start,
        end=end,
    )

    assert summary["status"] == "pass"
    assert summary["metrics"]["fatal_events"] == 0
    assert summary["metrics"]["qualification_failures"] == 0


def test_summary_rejects_unknown_qualification_schema(tmp_path: Path) -> None:
    start = datetime(2026, 8, 7, tzinfo=UTC)
    end = start + timedelta(minutes=2)
    _passing_output(tmp_path, start, end)
    with (tmp_path / "qualification.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "schema": "innervision-phase0-windows-qualification/v999",
                    "ended_at_utc": _timestamp(start + timedelta(seconds=100)),
                    "mode": "Snapshot",
                    "status": "passed",
                }
            )
            + "\n"
        )

    summary = summary_module.summarize_worker_soak(
        tmp_path,
        start=start,
        end=end,
    )

    assert summary["status"] == "fail"
    assert summary["metrics"]["unsupported_qualification_records"] == 1
    assert summary["checks"]["qualification_failures"]["passed"] is False


def test_max_gap_includes_a_fresh_pre_window_heartbeat() -> None:
    start = datetime(2026, 8, 7, tzinfo=UTC)
    records = [
        summary_module.TimedRecord(start - timedelta(seconds=10), {}),
        summary_module.TimedRecord(start + timedelta(seconds=40), {}),
    ]

    metrics = summary_module._heartbeat_metrics(
        records,
        start,
        start + timedelta(seconds=45),
        maximum_gap_seconds=45.0,
    )

    assert metrics["max_heartbeat_gap_seconds"] == pytest.approx(50.0)


def test_cli_accepts_requested_start_and_end_window(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    start = datetime(2026, 8, 7, tzinfo=UTC)
    end = start + timedelta(minutes=2)
    _passing_output(tmp_path, start, end)

    exit_code = summary_module.main(
        [
            "--output-root",
            str(tmp_path),
            "--since",
            _timestamp(start),
            "--until",
            _timestamp(end),
        ]
    )

    assert exit_code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "pass"
    assert output["window"]["seconds"] == pytest.approx(120.0)


def test_crash_recovery_check_is_explicitly_unevaluated_when_absent(
    tmp_path: Path,
) -> None:
    start = datetime(2026, 8, 7, tzinfo=UTC)
    end = start + timedelta(minutes=2)
    _passing_output(tmp_path, start, end)
    (tmp_path / "qualification.jsonl").unlink()

    summary = summary_module.summarize_worker_soak(
        tmp_path,
        start=start,
        end=end,
    )

    assert summary["status"] == "pass"
    assert summary["checks"]["crash_recovery"] == {
        "passed": True,
        "evaluated": False,
        "actual": {"observed": 0, "passed": 0, "max_seconds": None},
        "operator": "all <",
        "threshold": 120.0,
    }


@pytest.mark.parametrize(
    "value",
    ["2026-08-07T00:00:00", "not-a-timestamp", "", None],
)
def test_parse_timestamp_rejects_missing_or_naive_values(value: object) -> None:
    assert summary_module.parse_timestamp(value) is None
