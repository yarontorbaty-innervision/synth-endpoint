#!/usr/bin/env python3
"""Summarize Phase 0 worker telemetry over an explicit UTC window."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SUMMARY_SCHEMA = "innervision-phase0-worker-soak-summary/v1"
QUALIFICATION_SCHEMA = "innervision-phase0-windows-qualification/v1"
MAX_JSONL_LINE_BYTES = 1024 * 1024
CRASH_MODES = frozenset({"WorkerCrash", "SynthCrash", "DesktopCrash"})
UTC = timezone.utc  # noqa: UP017 - local test runner uses Python 3.9


class SummaryError(RuntimeError):
    """Controlled summary input error."""


@dataclass(frozen=True)
class Phase0Thresholds:
    """Auditable Phase 0 acceptance thresholds."""

    min_process_availability: float = 0.99
    max_heartbeat_gap_seconds: float = 45.0
    min_rotations: int = 1
    min_action_success_rate: float = 0.95
    min_capture_success_rate: float = 0.95
    max_crash_recovery_seconds: float = 120.0
    max_fatal_events: int = 0
    max_qualification_failures: int = 0
    max_parse_errors: int = 0

    def __post_init__(self) -> None:
        for value in (
            self.min_process_availability,
            self.min_action_success_rate,
            self.min_capture_success_rate,
        ):
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError("rate thresholds must be finite and between zero and one")
        if (
            not math.isfinite(self.max_heartbeat_gap_seconds)
            or self.max_heartbeat_gap_seconds <= 0.0
            or not math.isfinite(self.max_crash_recovery_seconds)
            or self.max_crash_recovery_seconds <= 0.0
        ):
            raise ValueError("duration thresholds must be finite and positive")
        for value in (
            self.min_rotations,
            self.max_fatal_events,
            self.max_qualification_failures,
            self.max_parse_errors,
        ):
            if isinstance(value, bool) or value < 0:
                raise ValueError("count thresholds must be non-negative integers")


@dataclass(frozen=True)
class TimedRecord:
    """One JSONL record with its normalized UTC timestamp."""

    timestamp: datetime
    value: Mapping[str, Any]


def format_timestamp(value: datetime) -> str:
    """Return a canonical UTC timestamp."""

    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: object) -> datetime | None:
    """Parse an aware ISO-8601 timestamp into UTC."""

    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _record_timestamp(record: Mapping[str, Any], fields: Sequence[str]) -> datetime | None:
    for field in fields:
        parsed = parse_timestamp(record.get(field))
        if parsed is not None:
            return parsed
    return None


def read_jsonl(
    path: Path,
    *,
    timestamp_fields: Sequence[str],
) -> tuple[list[TimedRecord], int]:
    """Read bounded JSONL without following a file symlink."""

    if not path.exists():
        return ([], 0)
    if path.is_symlink() or not path.is_file():
        raise SummaryError(f"{path.name}_invalid")

    records: list[TimedRecord] = []
    parse_errors = 0
    try:
        with path.open("rb") as handle:
            for raw_line in handle:
                if len(raw_line) > MAX_JSONL_LINE_BYTES:
                    parse_errors += 1
                    continue
                try:
                    value = json.loads(raw_line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    parse_errors += 1
                    continue
                if not isinstance(value, dict):
                    parse_errors += 1
                    continue
                timestamp = _record_timestamp(value, timestamp_fields)
                if timestamp is None:
                    parse_errors += 1
                    continue
                records.append(TimedRecord(timestamp, value))
    except OSError as error:
        raise SummaryError(f"{path.name}_unreadable") from error
    records.sort(key=lambda item: item.timestamp)
    return (records, parse_errors)


def _window_records(
    records: Sequence[TimedRecord],
    start: datetime,
    end: datetime,
) -> list[TimedRecord]:
    return [record for record in records if start <= record.timestamp <= end]


def _heartbeat_metrics(
    records: Sequence[TimedRecord],
    start: datetime,
    end: datetime,
    *,
    maximum_gap_seconds: float,
) -> dict[str, object]:
    eligible = [record for record in records if record.timestamp <= end]
    before = [record for record in eligible if record.timestamp <= start]
    within = [record for record in eligible if start < record.timestamp <= end]
    relevant: list[TimedRecord] = []
    if before:
        relevant.append(before[-1])
    relevant.extend(within)

    coverage: list[tuple[datetime, datetime]] = []
    coverage_delta = timedelta(seconds=maximum_gap_seconds)
    for record in relevant:
        interval_start = max(start, record.timestamp)
        interval_end = min(end, record.timestamp + coverage_delta)
        if interval_end > interval_start:
            coverage.append((interval_start, interval_end))
    coverage.sort()

    covered_seconds = 0.0
    if coverage:
        current_start, current_end = coverage[0]
        for interval_start, interval_end in coverage[1:]:
            if interval_start <= current_end:
                current_end = max(current_end, interval_end)
            else:
                covered_seconds += (current_end - current_start).total_seconds()
                current_start, current_end = interval_start, interval_end
        covered_seconds += (current_end - current_start).total_seconds()

    window_seconds = (end - start).total_seconds()
    availability = min(1.0, covered_seconds / window_seconds) if window_seconds else 0.0

    previous = start
    if before and before[-1].timestamp + coverage_delta >= start:
        previous = before[-1].timestamp
    gaps: list[float] = []
    for record in within:
        gaps.append(max(0.0, (record.timestamp - previous).total_seconds()))
        previous = record.timestamp
    gaps.append(max(0.0, (end - max(previous, start)).total_seconds()))
    max_gap = max(gaps, default=window_seconds)

    heartbeat_window = _window_records(records, start, end)
    desktop_samples = [
        record.value.get("desktop_alive")
        for record in heartbeat_window
        if isinstance(record.value.get("desktop_alive"), bool)
    ]
    synth_samples = [
        record.value.get("synth_alive")
        for record in heartbeat_window
        if isinstance(record.value.get("synth_alive"), bool)
    ]

    def sample_rate(samples: Sequence[object]) -> float | None:
        if not samples:
            return None
        return round(sum(value is True for value in samples) / len(samples), 6)

    return {
        "heartbeat_records": len(heartbeat_window),
        "process_availability": round(availability, 6),
        "covered_seconds": round(covered_seconds, 3),
        "max_heartbeat_gap_seconds": round(max_gap, 3),
        "desktop_sample_availability": sample_rate(desktop_samples),
        "synth_sample_availability": sample_rate(synth_samples),
    }


def _non_negative_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _outcome_metrics(
    outcomes: Sequence[TimedRecord],
    states: Sequence[TimedRecord],
) -> dict[str, object]:
    terminal = [
        record
        for record in outcomes
        if record.value.get("status") in {"success", "failed", "timeout"}
    ]
    successful = [record for record in terminal if record.value.get("status") == "success"]
    action_successes = [
        record
        for record in successful
        if (_non_negative_int(record.value.get("action_count")) or 0) > 0
    ]
    capture_successes = [
        record
        for record in successful
        if (_non_negative_int(record.value.get("screenshot_count")) or 0) > 0
    ]
    denominator = len(terminal)
    action_rate = len(action_successes) / denominator if denominator else 0.0
    capture_rate = len(capture_successes) / denominator if denominator else 0.0

    rotations: set[int] = set()
    for record in states:
        if record.value.get("event") != "rotation_selected":
            continue
        rotation = _non_negative_int(record.value.get("rotation"))
        if rotation is not None:
            rotations.add(rotation)
    for record in outcomes:
        rotation = _non_negative_int(record.value.get("rotation"))
        if rotation is not None:
            rotations.add(rotation)

    total_actions = sum(
        _non_negative_int(record.value.get("action_count")) or 0 for record in successful
    )
    total_captures = sum(
        _non_negative_int(record.value.get("screenshot_count")) or 0 for record in successful
    )
    return {
        "rotations": len(rotations),
        "attempts": len(terminal),
        "successful_attempts": len(successful),
        "action_successes": len(action_successes),
        "capture_successes": len(capture_successes),
        "action_success_rate": round(action_rate, 6),
        "capture_success_rate": round(capture_rate, 6),
        "validated_actions": total_actions,
        "validated_captures": total_captures,
    }


def _safe_recovery_seconds(record: Mapping[str, Any]) -> float | None:
    fault = record.get("fault")
    if not isinstance(fault, Mapping):
        return None
    value = fault.get("recovery_seconds")
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0.0
    ):
        return float(value)
    return None


def _qualification_metrics(
    qualifications: Sequence[TimedRecord],
    *,
    maximum_recovery_seconds: float,
) -> dict[str, object]:
    supported = [
        record
        for record in qualifications
        if record.value.get("schema") == QUALIFICATION_SCHEMA
    ]
    unsupported = [
        record
        for record in qualifications
        if record.value.get("schema") != QUALIFICATION_SCHEMA
    ]
    failures = [record for record in supported if record.value.get("status") != "passed"]
    crash_records = [
        record for record in supported if record.value.get("mode") in CRASH_MODES
    ]
    recovered: list[tuple[str, float]] = []
    observed_recovery_seconds: list[float] = []
    for record in crash_records:
        recovery_seconds = _safe_recovery_seconds(record.value)
        if recovery_seconds is not None:
            observed_recovery_seconds.append(recovery_seconds)
        fault = record.value.get("fault")
        cleanup_complete = (
            isinstance(fault, Mapping) and fault.get("cleanup_complete") is True
        )
        if (
            record.value.get("status") == "passed"
            and recovery_seconds is not None
            and recovery_seconds < maximum_recovery_seconds
            and cleanup_complete
        ):
            recovered.append((str(record.value.get("mode")), recovery_seconds))
    maximum_observed = max(observed_recovery_seconds, default=None)
    return {
        "qualification_records": len(qualifications),
        "unsupported_qualification_records": len(unsupported),
        "qualification_failures": len(failures) + len(unsupported),
        "crash_recoveries_observed": len(crash_records),
        "crash_recoveries_passed": len(recovered),
        "crash_recovery_modes_passed": sorted({mode for mode, _ in recovered}),
        "max_crash_recovery_seconds": (
            round(maximum_observed, 3) if maximum_observed is not None else None
        ),
    }


def _check(
    *,
    passed: bool,
    actual: object,
    operator: str,
    threshold: object,
    evaluated: bool = True,
) -> dict[str, object]:
    return {
        "passed": passed,
        "evaluated": evaluated,
        "actual": actual,
        "operator": operator,
        "threshold": threshold,
    }


def _required_int_metric(metrics: Mapping[str, object], name: str) -> int:
    value = metrics.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise SummaryError("summary_metric_invalid")
    return value


def _required_float_metric(metrics: Mapping[str, object], name: str) -> float:
    value = metrics.get(name)
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
    ):
        raise SummaryError("summary_metric_invalid")
    return float(value)


def summarize_worker_soak(
    output_root: Path,
    *,
    start: datetime,
    end: datetime,
    thresholds: Phase0Thresholds | None = None,
) -> dict[str, object]:
    """Compute a fail-closed Phase 0 summary for ``start <= timestamp <= end``."""

    limits = thresholds or Phase0Thresholds()
    start = start.astimezone(UTC)
    end = end.astimezone(UTC)
    if end <= start:
        raise ValueError("summary window end must be after start")
    if output_root.is_symlink() or not output_root.is_dir():
        raise SummaryError("output_root_invalid")

    heartbeat, heartbeat_errors = read_jsonl(
        output_root / "heartbeat.jsonl",
        timestamp_fields=("timestamp",),
    )
    outcomes, outcome_errors = read_jsonl(
        output_root / "outcomes.jsonl",
        timestamp_fields=("timestamp", "ended_at"),
    )
    states, state_errors = read_jsonl(
        output_root / "state.jsonl",
        timestamp_fields=("timestamp",),
    )
    qualifications, qualification_errors = read_jsonl(
        output_root / "qualification.jsonl",
        timestamp_fields=("ended_at_utc", "timestamp"),
    )

    window_outcomes = _window_records(outcomes, start, end)
    window_states = _window_records(states, start, end)
    window_qualifications = _window_records(qualifications, start, end)
    heartbeat_metrics = _heartbeat_metrics(
        heartbeat,
        start,
        end,
        maximum_gap_seconds=limits.max_heartbeat_gap_seconds,
    )
    outcome_metrics = _outcome_metrics(window_outcomes, window_states)
    qualification_metrics = _qualification_metrics(
        window_qualifications,
        maximum_recovery_seconds=limits.max_crash_recovery_seconds,
    )
    fatal_events = sum(
        record.value.get("event") == "fatal_error" for record in window_states
    )
    parse_errors = {
        "heartbeat": heartbeat_errors,
        "outcomes": outcome_errors,
        "state": state_errors,
        "qualification": qualification_errors,
    }
    parse_error_total = sum(parse_errors.values())
    metrics: dict[str, object] = {
        **heartbeat_metrics,
        **outcome_metrics,
        **qualification_metrics,
        "fatal_events": fatal_events,
        "parse_errors": parse_errors,
        "parse_error_total": parse_error_total,
    }

    crash_observed = _required_int_metric(
        qualification_metrics, "crash_recoveries_observed"
    )
    crash_passed = _required_int_metric(
        qualification_metrics, "crash_recoveries_passed"
    )
    max_recovery_value = qualification_metrics["max_crash_recovery_seconds"]
    max_recovery = (
        None
        if max_recovery_value is None
        else _required_float_metric(
            qualification_metrics, "max_crash_recovery_seconds"
        )
    )
    process_availability = _required_float_metric(
        heartbeat_metrics, "process_availability"
    )
    max_heartbeat_gap = _required_float_metric(
        heartbeat_metrics, "max_heartbeat_gap_seconds"
    )
    rotations = _required_int_metric(outcome_metrics, "rotations")
    action_success_rate = _required_float_metric(
        outcome_metrics, "action_success_rate"
    )
    capture_success_rate = _required_float_metric(
        outcome_metrics, "capture_success_rate"
    )
    qualification_failures = _required_int_metric(
        qualification_metrics, "qualification_failures"
    )
    crash_check_passed = crash_passed == crash_observed and (
        max_recovery is None or max_recovery < limits.max_crash_recovery_seconds
    )
    checks = {
        "process_availability": _check(
            passed=process_availability >= limits.min_process_availability,
            actual=process_availability,
            operator=">=",
            threshold=limits.min_process_availability,
        ),
        "max_heartbeat_gap_seconds": _check(
            passed=max_heartbeat_gap <= limits.max_heartbeat_gap_seconds,
            actual=max_heartbeat_gap,
            operator="<=",
            threshold=limits.max_heartbeat_gap_seconds,
        ),
        "rotations": _check(
            passed=rotations >= limits.min_rotations,
            actual=rotations,
            operator=">=",
            threshold=limits.min_rotations,
        ),
        "action_success_rate": _check(
            passed=action_success_rate >= limits.min_action_success_rate,
            actual=action_success_rate,
            operator=">=",
            threshold=limits.min_action_success_rate,
        ),
        "capture_success_rate": _check(
            passed=capture_success_rate >= limits.min_capture_success_rate,
            actual=capture_success_rate,
            operator=">=",
            threshold=limits.min_capture_success_rate,
        ),
        "crash_recovery": _check(
            passed=crash_check_passed,
            actual={
                "observed": crash_observed,
                "passed": crash_passed,
                "max_seconds": max_recovery,
            },
            operator="all <",
            threshold=limits.max_crash_recovery_seconds,
            evaluated=crash_observed > 0,
        ),
        "fatal_events": _check(
            passed=fatal_events <= limits.max_fatal_events,
            actual=fatal_events,
            operator="<=",
            threshold=limits.max_fatal_events,
        ),
        "qualification_failures": _check(
            passed=qualification_failures <= limits.max_qualification_failures,
            actual=qualification_failures,
            operator="<=",
            threshold=limits.max_qualification_failures,
        ),
        "parse_errors": _check(
            passed=parse_error_total <= limits.max_parse_errors,
            actual=parse_error_total,
            operator="<=",
            threshold=limits.max_parse_errors,
        ),
    }
    passed = all(bool(check["passed"]) for check in checks.values())
    return {
        "schema": SUMMARY_SCHEMA,
        "generated_at_utc": format_timestamp(datetime.now(UTC)),
        "status": "pass" if passed else "fail",
        "window": {
            "start_utc": format_timestamp(start),
            "end_utc": format_timestamp(end),
            "seconds": round((end - start).total_seconds(), 3),
        },
        "thresholds": asdict(limits),
        "metrics": metrics,
        "checks": checks,
    }


def _utc_argument(value: str) -> datetime:
    parsed = parse_timestamp(value)
    if parsed is None:
        raise argparse.ArgumentTypeError("expected an ISO-8601 timestamp with a UTC offset")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""

    parser = argparse.ArgumentParser(
        description="Summarize worker heartbeat, outcomes, state, and qualification JSONL."
    )
    parser.add_argument("--output-root", type=Path, required=True)
    window = parser.add_mutually_exclusive_group(required=True)
    window.add_argument("--start", "--since", dest="start", type=_utc_argument)
    window.add_argument(
        "--window-hours",
        "--hours",
        dest="window_hours",
        type=float,
        help="Window duration ending at --end (or now).",
    )
    parser.add_argument("--end", "--until", dest="end", type=_utc_argument)
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the summary CLI and return a process exit status."""

    parser = build_parser()
    args = parser.parse_args(argv)
    end = args.end or datetime.now(UTC)
    if args.window_hours is not None:
        if not math.isfinite(args.window_hours) or args.window_hours <= 0.0:
            parser.error("--window-hours must be finite and positive")
        start = end - timedelta(hours=args.window_hours)
    else:
        start = args.start
    assert isinstance(start, datetime)
    try:
        summary = summarize_worker_soak(args.output_root, start=start, end=end)
    except (OSError, SummaryError, ValueError) as error:
        parser.error(str(error))
    print(
        json.dumps(
            summary,
            indent=2 if args.pretty else None,
            sort_keys=True,
            separators=None if args.pretty else (",", ":"),
        )
    )
    return 0 if summary["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
