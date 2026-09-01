"""Loopback-only operator control plane for workflow-matching fixture runs."""

from __future__ import annotations

import argparse
import csv
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from analyzer.preflight import PreflightConfig
from analyzer.worker import FileInstanceLock, WorkerConfig, WorkerError

from .control_ui import CONTROL_UI
from .runner import ExactFixtureRunner, FixtureRunError
from .schema import CapturePrimitive, FixtureCase, load_fixture_registry

CONTROL_CONFIG_FORMAT = "innervision-synth-fixture-control/v1"
MAX_REQUEST_BYTES = 4096
MAX_STATE_BYTES = 1024 * 1024
MAX_CATALOG_SUMMARY_BYTES = 8 * 1024 * 1024
MAX_DESKTOP_CAPTURE_STATE_BYTES = 16 * 1024
_SAFE_TASK = re.compile(r"^[A-Za-z0-9 _.-]{1,128}$")
_SAFE_REVISION = re.compile(r"^[A-Za-z0-9._/-]{1,128}$")
_DESKTOP_CAPTURE_STATES = {
    "STOPPED",
    "STARTING",
    "PAUSED",
    "RECORDING",
    "NEEDS_PERMISSION",
    "DISCONNECTED",
    "ERROR",
}
_DESKTOP_CAPTURE_INTENTS = {"RECORDING", "PAUSED", "STOPPED"}
_SUPPORTED_PRIMITIVES = {
    CapturePrimitive.SINGLE_APP,
    CapturePrimitive.RECORD_ONLY,
}


class ControlConfigError(ValueError):
    """Raised when the immutable deployment configuration is unsafe."""


@dataclass(frozen=True)
class ControlConfig:
    registry_path: Path
    catalog_root: Path
    output_root: Path
    bundle_root: Path
    electron_executable: Path
    desktop_executable: Path
    desktop_recordings_root: Path
    target_environment: str
    public_origin: str
    worker_task_name: str = "Innervision Synth Worker"
    regular_catalog_root: Path | None = None
    regular_output_root: Path | None = None
    regular_stop_marker: Path | None = None
    regular_worker_task_name: str | None = None
    desktop_recording_start_task_name: str | None = None
    desktop_recording_stop_task_name: str | None = None
    code_revision: str = "unknown"
    agent_version: str = "unknown"
    bind_host: str = "127.0.0.1"
    bind_port: int = 8765
    pause_timeout_seconds: float = 45.0
    min_free_gb: float = 5.0
    min_display_width: int = 1920
    min_display_height: int = 1080

    @classmethod
    def load(cls, path: Path) -> ControlConfig:
        source = Path(path)
        if source.is_symlink() or not source.is_file():
            raise ControlConfigError("control_config_file_invalid")
        if source.stat().st_size > MAX_STATE_BYTES:
            raise ControlConfigError("control_config_too_large")
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise ControlConfigError("control_config_json_invalid") from None
        if not isinstance(payload, dict) or payload.get("format") != CONTROL_CONFIG_FORMAT:
            raise ControlConfigError("control_config_format_invalid")
        allowed = {
            "format",
            "registry_path",
            "catalog_root",
            "output_root",
            "bundle_root",
            "electron_executable",
            "desktop_executable",
            "desktop_recordings_root",
            "target_environment",
            "public_origin",
            "worker_task_name",
            "regular_catalog_root",
            "regular_output_root",
            "regular_stop_marker",
            "regular_worker_task_name",
            "desktop_recording_start_task_name",
            "desktop_recording_stop_task_name",
            "code_revision",
            "agent_version",
            "bind_host",
            "bind_port",
            "pause_timeout_seconds",
            "min_free_gb",
            "min_display_width",
            "min_display_height",
        }
        if set(payload) - allowed:
            raise ControlConfigError("control_config_unknown_key")
        required = allowed - {
            "worker_task_name",
            "regular_catalog_root",
            "regular_output_root",
            "regular_stop_marker",
            "regular_worker_task_name",
            "desktop_recording_start_task_name",
            "desktop_recording_stop_task_name",
            "code_revision",
            "agent_version",
            "bind_host",
            "bind_port",
            "pause_timeout_seconds",
            "min_free_gb",
            "min_display_width",
            "min_display_height",
        }
        if required - set(payload):
            raise ControlConfigError("control_config_required_key_missing")
        values = dict(payload)
        values.pop("format")
        for key in (
            "registry_path",
            "catalog_root",
            "output_root",
            "bundle_root",
            "electron_executable",
            "desktop_executable",
            "desktop_recordings_root",
        ):
            value = values.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ControlConfigError(f"control_config_{key}_invalid")
            values[key] = Path(value).expanduser().resolve()
        for key in (
            "regular_catalog_root",
            "regular_output_root",
            "regular_stop_marker",
        ):
            value = values.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                raise ControlConfigError(f"control_config_{key}_invalid")
            values[key] = Path(value).expanduser().resolve()
        try:
            config = cls(**values)
        except TypeError:
            raise ControlConfigError("control_config_value_invalid") from None
        config.validate()
        return config

    def validate(self) -> None:
        try:
            bind_address = ip_address(self.bind_host)
        except ValueError:
            raise ControlConfigError("control_bind_host_invalid") from None
        if not bind_address.is_loopback:
            raise ControlConfigError("control_bind_must_be_loopback")
        if not isinstance(self.bind_port, int) or not 1024 <= self.bind_port <= 65535:
            raise ControlConfigError("control_bind_port_invalid")
        parsed = urlsplit(self.public_origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ControlConfigError("control_public_origin_invalid")
        if not _SAFE_TASK.fullmatch(self.worker_task_name):
            raise ControlConfigError("control_worker_task_invalid")
        if self.regular_worker_task_name is not None and not _SAFE_TASK.fullmatch(
            self.regular_worker_task_name
        ):
            raise ControlConfigError("control_regular_worker_task_invalid")
        recording_tasks = (
            self.desktop_recording_start_task_name,
            self.desktop_recording_stop_task_name,
        )
        if (recording_tasks[0] is None) != (recording_tasks[1] is None):
            raise ControlConfigError("control_desktop_recording_tasks_incomplete")
        if any(task is not None and not _SAFE_TASK.fullmatch(task) for task in recording_tasks):
            raise ControlConfigError("control_desktop_recording_task_invalid")
        if not _SAFE_REVISION.fullmatch(self.code_revision):
            raise ControlConfigError("control_code_revision_invalid")
        if not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$", self.target_environment):
            raise ControlConfigError("control_target_environment_invalid")
        if not 1.0 <= float(self.pause_timeout_seconds) <= 300.0:
            raise ControlConfigError("control_pause_timeout_invalid")
        for path in (self.registry_path, self.electron_executable, self.desktop_executable):
            if path.is_symlink() or not path.is_file():
                raise ControlConfigError("control_required_file_missing")
        if self.desktop_recordings_root.is_symlink():
            raise ControlConfigError("control_desktop_recordings_link_forbidden")
        self.desktop_recordings_root.mkdir(parents=True, exist_ok=True)
        if self.catalog_root.is_symlink() or not self.catalog_root.is_dir():
            raise ControlConfigError("control_catalog_missing")
        if (
            self.resolved_regular_catalog_root.is_symlink()
            or not self.resolved_regular_catalog_root.is_dir()
        ):
            raise ControlConfigError("control_regular_catalog_missing")
        for path in (self.output_root, self.bundle_root, self.resolved_regular_output_root):
            if path.is_symlink():
                raise ControlConfigError("control_output_link_forbidden")
            path.mkdir(parents=True, exist_ok=True)
        try:
            self.resolved_regular_stop_marker.relative_to(
                self.resolved_regular_output_root
            )
        except ValueError:
            raise ControlConfigError("control_regular_stop_marker_invalid") from None

    @property
    def expected_host(self) -> str:
        parsed = urlsplit(self.public_origin)
        host = parsed.hostname or ""
        return f"{host}:{parsed.port}" if parsed.port else host

    @property
    def resolved_regular_catalog_root(self) -> Path:
        return self.regular_catalog_root or self.catalog_root

    @property
    def resolved_regular_output_root(self) -> Path:
        return self.regular_output_root or self.output_root

    @property
    def resolved_regular_stop_marker(self) -> Path:
        return self.regular_stop_marker or self.resolved_regular_output_root / "STOP"

    @property
    def resolved_regular_worker_task_name(self) -> str:
        return self.regular_worker_task_name or self.worker_task_name

    @property
    def desktop_capture_state_path(self) -> Path:
        # Desktop Agent stores capture-state.json in Electron's userData
        # directory. The configured recordings root is
        # <userData>/innervision-capture/recordings.
        return self.desktop_recordings_root.parent.parent / "capture-state.json"

    def worker_config(self) -> WorkerConfig:
        exact_stop = self.output_root / "FIXTURE_STOP"
        return WorkerConfig(
            catalog_root=self.catalog_root,
            output_root=self.output_root,
            electron_executable=self.electron_executable,
            desktop_executable=self.desktop_executable,
            target_environment=self.target_environment,
            stop_marker=exact_stop,
            preflight_config=PreflightConfig(
                disk_path=self.output_root,
                minimum_free_gb=float(self.min_free_gb),
                minimum_display_width=self.min_display_width,
                minimum_display_height=self.min_display_height,
                desktop_executable=self.desktop_executable,
            ),
            random_seed=517,
            recent_history_count=0,
            max_attempts_per_scenario=2,
            retry_backoff_initial_seconds=1.0,
            retry_backoff_max_seconds=5.0,
            cooldown_min_seconds=0.0,
            cooldown_max_seconds=0.0,
            desktop_startup_stability_seconds=2.0,
        )


@dataclass
class RunState:
    phase: str = "idle"
    mode: str | None = None
    request_id: str | None = None
    case_id: str | None = None
    message: str = "Ready"
    started_at: str | None = None
    ended_at: str | None = None
    stop_requested: bool = False
    bundle_path: str | None = None
    bundle_sha256: str | None = None
    successful_executions: int = 0
    total_executions: int = 0

    def public(self) -> dict[str, object]:
        return dict(self.__dict__)


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()


def _last_state_record(state_path: Path) -> dict[str, object] | None:
    """Read the newest bounded JSONL state record without loading unbounded history."""

    source = Path(state_path)
    if source.is_symlink() or not source.is_file():
        return None
    try:
        size = source.stat().st_size
        with source.open("rb") as handle:
            offset = max(0, size - MAX_STATE_BYTES)
            handle.seek(offset)
            payload = handle.read(MAX_STATE_BYTES)
        if offset:
            _, separator, payload = payload.partition(b"\n")
            if not separator:
                return None
        for raw_line in reversed(payload.splitlines()):
            if not raw_line:
                continue
            value = json.loads(raw_line.decode("utf-8"))
            return value if isinstance(value, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return None


def _regular_catalog_record(manifest_path: Path) -> dict[str, object]:
    """Return the bounded, non-sensitive catalog summary exposed to operators."""

    source = Path(manifest_path)
    record: dict[str, object] = {
        "id": "regular",
        "title": "Regular worker rotation",
        "supported": False,
        "application_count": None,
        "variant_count": None,
        "support_reason": "Regular catalog metadata is unavailable",
    }
    if source.is_symlink() or not source.is_file():
        return record
    try:
        size = source.stat().st_size
        if size < 2 or size > MAX_CATALOG_SUMMARY_BYTES:
            return record
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return record
    if not isinstance(payload, dict):
        return record
    entries = payload.get("entries")
    variant_count = payload.get("count")
    if (
        not isinstance(entries, list)
        or isinstance(variant_count, bool)
        or not isinstance(variant_count, int)
        or not 1 <= variant_count <= 100_000
        or len(entries) != variant_count
    ):
        return record
    application_ids = {
        entry.get("business_profile")
        for entry in entries
        if isinstance(entry, dict)
        and isinstance(entry.get("business_profile"), str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", entry["business_profile"])
    }
    if not 1 <= len(application_ids) <= 100 or any(
        not isinstance(entry, dict) or entry.get("business_profile") not in application_ids
        for entry in entries
    ):
        return record
    return {
        **record,
        "supported": True,
        "application_count": len(application_ids),
        "variant_count": variant_count,
        "support_reason": "Ready for continuous catalog rotation",
    }


def _worker_error_reason(error: WorkerError, state_path: Path) -> str:
    """Add allowlisted preflight names without exposing arbitrary probe details."""

    if error.reason != "preflight_failed":
        return error.reason
    if error.detail is not None:
        supplied = error.detail.split(",")
        if supplied and all(re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", failure) for failure in supplied):
            return f"{error.reason}:{','.join(sorted(set(supplied)))}"
    payload = _last_state_record(state_path)
    failures = payload.get("failures") if isinstance(payload, dict) else None
    if not isinstance(failures, list):
        return error.reason
    safe = sorted(
        {
            failure
            for failure in failures
            if isinstance(failure, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", failure)
        }
    )
    return f"{error.reason}:{','.join(safe)}" if safe else error.reason


def _run_task(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        check=False,
        capture_output=True,
        text=True,
        timeout=20.0,
        creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
    )


def _scheduled_task_running(task_name: str) -> bool | None:
    result = _run_task(
        ["schtasks.exe", "/Query", "/TN", task_name, "/FO", "CSV", "/NH"]
    )
    if result.returncode != 0:
        return None
    try:
        rows = list(csv.reader(result.stdout.splitlines()))
    except csv.Error:
        return None
    if len(rows) != 1 or len(rows[0]) < 3:
        return None
    return rows[0][2].strip().casefold() == "running"


class DesktopRecordingController:
    """Invoke the Desktop Agent's fixed singleton CLI and verify agent truth."""

    def __init__(self, config: ControlConfig):
        self.config = config
        self._lock = threading.Lock()
        self._last_action: str | None = None
        self._last_message = "Ready"

    def _active_stream_count(self) -> int:
        active_root = self.config.desktop_recordings_root / "active"
        if active_root.is_symlink() or not active_root.is_dir():
            return 0
        try:
            entries = list(active_root.iterdir())
        except OSError:
            return 0
        return sum(1 for entry in entries[:100] if entry.is_dir() and not entry.is_symlink())

    def _capture_truth(self) -> tuple[str | None, str | None]:
        state_path = self.config.desktop_capture_state_path
        if state_path.is_symlink() or not state_path.is_file():
            return None, None
        try:
            if state_path.stat().st_size > MAX_DESKTOP_CAPTURE_STATE_BYTES:
                return None, None
            payload = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None, None
        if not isinstance(payload, dict):
            return None, None
        state = payload.get("lastKnownState")
        if not isinstance(state, str) or state not in _DESKTOP_CAPTURE_STATES:
            state = None
        intent = payload.get("lastUserIntent")
        if not isinstance(intent, str) or intent not in _DESKTOP_CAPTURE_INTENTS:
            intent = None
        return state, intent

    def _capture_state(self) -> str | None:
        return self._capture_truth()[0]

    def _matches_requested_state(self, *, recording: bool) -> bool:
        capture_state, capture_intent = self._capture_truth()
        if recording:
            return capture_state == "RECORDING" and capture_intent == "RECORDING"
        return capture_intent == "STOPPED" and self._active_stream_count() == 0

    def status(self) -> dict[str, object]:
        capture_state, capture_intent = self._capture_truth()
        count = self._active_stream_count()
        effective_state = capture_state.casefold() if capture_state else "unknown"
        if capture_intent == "STOPPED" and count == 0:
            effective_state = "stopped"
        return {
            "state": effective_state,
            "agent_state": capture_state.casefold() if capture_state else "unknown",
            "intent": capture_intent.casefold() if capture_intent else None,
            "active_stream_count": count,
            "last_action": self._last_action,
            "message": self._last_message,
        }

    def _wait_for_state(self, *, recording: bool, timeout_seconds: float = 60.0) -> bool:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if self._matches_requested_state(recording=recording):
                return True
            time.sleep(0.25)
        return self._matches_requested_state(recording=recording)

    def set_recording(self, *, recording: bool) -> dict[str, object]:
        action = "start" if recording else "stop"
        with self._lock:
            if self._matches_requested_state(recording=recording):
                self._last_action = action
                self._last_message = (
                    "Recording already active" if recording else "Recording already stopped"
                )
                return self.status()
            task_name = (
                self.config.desktop_recording_start_task_name
                if recording
                else self.config.desktop_recording_stop_task_name
            )
            command = (
                ["schtasks.exe", "/Run", "/TN", task_name]
                if task_name is not None
                else [
                    str(self.config.desktop_executable),
                    f"--{action}-recording",
                ]
            )
            result = _run_task(command)
            if result.returncode != 0:
                self._last_action = action
                self._last_message = f"desktop_recording_{action}_command_failed"
                raise FixtureRunError(self._last_message)
            if not self._wait_for_state(recording=recording):
                self._last_action = action
                self._last_message = f"desktop_recording_{action}_not_observed"
                raise FixtureRunError(self._last_message)
            self._last_action = action
            self._last_message = "Recording started" if recording else "Recording stopped"
            return self.status()


class FixtureCoordinator:
    """Serializes operator requests and coordinates the continuous worker."""

    def __init__(self, config: ControlConfig):
        self.config = config
        self.worker_config = config.worker_config()
        self.registry = load_fixture_registry(config.registry_path)
        self.runner = ExactFixtureRunner(self.worker_config, config.registry_path)
        self.desktop_recording = DesktopRecordingController(config)
        self._regular_run = _regular_catalog_record(
            config.resolved_regular_catalog_root / "manifest.json"
        )
        self._lock = threading.Lock()
        self._state = RunState()
        self._thread: threading.Thread | None = None

    def cases(self) -> list[dict[str, object]]:
        return [self._case_record(case) for case in self.registry.cases]

    def regular_run(self) -> dict[str, object]:
        return dict(self._regular_run)

    def _case_record(self, case: FixtureCase) -> dict[str, object]:
        supported = case.capture_primitive in _SUPPORTED_PRIMITIVES
        return {
            "id": case.id,
            "title": case.title,
            "capture_primitive": case.capture_primitive.value,
            "truth_status": case.truth_status.value,
            "readiness": case.readiness.value,
            "supported": supported,
            "support_reason": (
                "Ready for deterministic execution"
                if supported
                else "Requires a composite or multi-identity live environment"
            ),
            "variant_count": len(case.variants),
            "execution_count": sum(
                variant.repetitions * max(1, len(variant.plan.segments))
                for variant in case.variants
            ),
        }

    def status(self) -> dict[str, object]:
        with self._lock:
            result = self._state.public()
        value = _last_state_record(self.config.output_root / "state.jsonl")
        if value is not None:
            result["worker"] = {
                key: value.get(key)
                for key in ("event", "scenario_id", "rotation", "timestamp")
                if key in value
            }
        return result

    def recording_status(self) -> dict[str, object]:
        return self.desktop_recording.status()

    def start_recording(self) -> dict[str, object]:
        return self.desktop_recording.set_recording(recording=True)

    def stop_recording(self) -> dict[str, object]:
        return self.desktop_recording.set_recording(recording=False)

    def start(self, case_id: str, variant_ids: Sequence[str]) -> dict[str, object]:
        case = self.registry.get(case_id)
        if case.capture_primitive not in _SUPPORTED_PRIMITIVES:
            raise FixtureRunError("fixture_live_environment_required")
        known_variants = {variant.id for variant in case.variants}
        if set(variant_ids) - known_variants:
            raise FixtureRunError("fixture_variant_unknown")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise FixtureRunError("fixture_run_already_active")
            request_id = uuid.uuid4().hex
            execution_count = sum(
                1 for item in self.runner.plan(case_id, variant_ids=variant_ids or None).items
            )
            self._state = RunState(
                phase="queued",
                mode="fixture",
                request_id=request_id,
                case_id=case_id,
                message="Pausing the continuous worker",
                started_at=_timestamp(),
                total_executions=execution_count,
            )
            self._thread = threading.Thread(
                target=self._execute,
                args=(case_id, tuple(variant_ids)),
                name=f"fixture-{case_id}-{request_id[:8]}",
                daemon=True,
            )
            self._thread.start()
            return self._state.public()

    def start_regular(self) -> dict[str, object]:
        if self._regular_run["supported"] is not True:
            raise FixtureRunError("regular_catalog_unavailable")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise FixtureRunError("fixture_run_already_active")
            request_id = uuid.uuid4().hex
            self._state = RunState(
                phase="queued",
                mode="regular",
                request_id=request_id,
                message="Starting regular catalog rotation",
                started_at=_timestamp(),
            )
            try:
                self.config.resolved_regular_stop_marker.unlink(missing_ok=True)
                self._resume_continuous_worker()
            except (FixtureRunError, OSError):
                self._state.phase = "failed"
                self._state.message = "continuous_worker_resume_failed"
                self._state.ended_at = _timestamp()
                raise FixtureRunError("continuous_worker_resume_failed") from None
            self._state.phase = "regular"
            self._state.message = (
                f"Regular rotation running: "
                f"{self._regular_run['application_count']} applications / "
                f"{self._regular_run['variant_count']} variants"
            )
        return self.status()

    def stop_regular(self) -> dict[str, object]:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise FixtureRunError("fixture_run_already_active")
            request_id = uuid.uuid4().hex
            self._state = RunState(
                phase="stopping",
                mode="regular",
                request_id=request_id,
                message="Stopping regular rotation after the current safe boundary",
                started_at=_timestamp(),
                stop_requested=True,
            )
            self._thread = threading.Thread(
                target=self._stop_regular_worker,
                name=f"regular-stop-{request_id[:8]}",
                daemon=True,
            )
            self._thread.start()
            return self._state.public()

    def stop(self) -> dict[str, object]:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                raise FixtureRunError("fixture_run_not_active")
            self.worker_config.resolved_stop_marker.touch(exist_ok=True)
            self._state.stop_requested = True
            self._state.phase = "stopping"
            self._state.message = "Stopping after the current safe boundary"
            return self._state.public()

    def _set_state(self, **updates: object) -> None:
        with self._lock:
            for key, value in updates.items():
                setattr(self._state, key, value)

    def _pause_continuous_worker(self) -> None:
        continuous_stop = self.config.resolved_regular_stop_marker
        continuous_stop.touch(exist_ok=True)
        deadline = time.monotonic() + float(self.config.pause_timeout_seconds)
        separate_worker = (
            self.config.resolved_regular_worker_task_name != self.config.worker_task_name
            or self.config.resolved_regular_output_root != self.config.output_root
        )
        if os.name == "nt" and separate_worker:
            while time.monotonic() < deadline:
                running = _scheduled_task_running(
                    self.config.resolved_regular_worker_task_name
                )
                if running is False:
                    return
                time.sleep(0.5)
            _run_task(
                [
                    "schtasks.exe",
                    "/End",
                    "/TN",
                    self.config.resolved_regular_worker_task_name,
                ]
            )
            for _ in range(20):
                running = _scheduled_task_running(
                    self.config.resolved_regular_worker_task_name
                )
                if running is False:
                    return
                time.sleep(0.5)
            raise FixtureRunError("continuous_worker_pause_timeout")
        while time.monotonic() < deadline:
            try:
                instance_lock = FileInstanceLock.acquire(self.config.output_root / ".worker.lock")
            except WorkerError as error:
                if error.reason != "worker_already_running":
                    raise
                time.sleep(0.5)
                continue
            instance_lock.release()
            return
        if os.name == "nt":
            _run_task(
                [
                    "schtasks.exe",
                    "/End",
                    "/TN",
                    self.config.resolved_regular_worker_task_name,
                ]
            )
            for _ in range(20):
                try:
                    instance_lock = FileInstanceLock.acquire(
                        self.config.output_root / ".worker.lock"
                    )
                except WorkerError:
                    time.sleep(0.5)
                    continue
                instance_lock.release()
                return
        raise FixtureRunError("continuous_worker_pause_timeout")

    def _resume_continuous_worker(self) -> None:
        self.config.resolved_regular_stop_marker.unlink(missing_ok=True)
        if os.name == "nt":
            result = _run_task(
                [
                    "schtasks.exe",
                    "/Run",
                    "/TN",
                    self.config.resolved_regular_worker_task_name,
                ]
            )
            if result.returncode != 0:
                raise FixtureRunError("continuous_worker_resume_failed")

    def _stop_regular_worker(self) -> None:
        try:
            self._pause_continuous_worker()
            self._set_state(
                phase="stopped",
                message="Regular rotation stopped",
                ended_at=_timestamp(),
            )
        except (FixtureRunError, OSError) as error:
            reason = getattr(error, "reason", str(error))
            self._set_state(
                phase="failed",
                message=str(reason)[:256],
                ended_at=_timestamp(),
            )

    def _execute(self, case_id: str, variant_ids: Sequence[str]) -> None:
        try:
            self.worker_config.resolved_stop_marker.unlink(missing_ok=True)
            self._pause_continuous_worker()
            self._set_state(phase="running", message="Executing exact fixture plan")
            result = self.runner.run_and_bundle(
                case_id,
                bundle_root=self.config.bundle_root,
                code_revision=self.config.code_revision,
                agent_version=self.config.agent_version,
                variant_ids=variant_ids or None,
            )
            successes = sum(1 for outcome in result.outcomes if outcome.successful)
            self._set_state(
                phase="completed",
                message="Fixture bundle published",
                ended_at=_timestamp(),
                bundle_path=str(result.bundle.path),
                bundle_sha256=result.bundle.sha256,
                successful_executions=successes,
            )
        except WorkerError as error:
            reason = _worker_error_reason(
                error,
                self.config.output_root / "state.jsonl",
            )
            self._set_state(
                phase="failed",
                message=reason[:256],
                ended_at=_timestamp(),
            )
        except (ControlConfigError, FixtureRunError, OSError) as error:
            reason = getattr(error, "reason", str(error))
            self._set_state(
                phase="failed",
                message=str(reason)[:256],
                ended_at=_timestamp(),
            )
        except Exception:
            self._set_state(
                phase="failed",
                message="internal_error",
                ended_at=_timestamp(),
            )
        finally:
            self.worker_config.resolved_stop_marker.unlink(missing_ok=True)
            try:
                self._resume_continuous_worker()
            except (FixtureRunError, OSError):
                self._set_state(message=f"{self.status()['message']}; worker resume failed")


class FixtureControlServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, config: ControlConfig, coordinator: FixtureCoordinator):
        self.config = config
        self.coordinator = coordinator
        self.csrf_token = secrets.token_urlsafe(32)
        super().__init__((config.bind_host, config.bind_port), FixtureRequestHandler)


class FixtureRequestHandler(BaseHTTPRequestHandler):
    server: FixtureControlServer
    protocol_version = "HTTP/1.1"

    def log_message(self, message: str, *args: object) -> None:
        safe = re.sub(r"[\r\n\x00-\x1f\x7f]", "", message % args)
        print(f"{self.log_date_time_string()} {self.client_address[0]} {safe}", flush=True)

    def _headers(self, status: HTTPStatus, content_type: str, length: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()

    def _json(self, status: HTTPStatus, value: Mapping[str, object]) -> None:
        payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(payload))
        self.wfile.write(payload)

    def _error(self, status: HTTPStatus, reason: str) -> None:
        self._json(status, {"error": reason})

    def _request_path(self) -> str | None:
        parsed = urlsplit(self.path)
        if parsed.query or parsed.fragment or not parsed.path.startswith("/"):
            return None
        return parsed.path

    def _host_allowed(self) -> bool:
        supplied = self.headers.get("Host", "").casefold()
        allowed = {
            self.server.config.expected_host.casefold(),
            f"{self.server.config.bind_host}:{self.server.config.bind_port}".casefold(),
            "localhost",
            f"localhost:{self.server.config.bind_port}",
        }
        return supplied in allowed

    def _csrf_allowed(self) -> bool:
        origin = self.headers.get("Origin", "")
        token = self.headers.get("X-CSRF-Token", "")
        return hmac.compare_digest(origin, self.server.config.public_origin.rstrip("/")) and (
            hmac.compare_digest(token, self.server.csrf_token)
        )

    def do_GET(self) -> None:  # noqa: N802
        path = self._request_path()
        if path == "/healthz":
            self._json(HTTPStatus.OK, {"status": "ok"})
            return
        if not self._host_allowed():
            self._error(HTTPStatus.BAD_REQUEST, "host_not_allowed")
            return
        if path == "/":
            payload = CONTROL_UI.replace("__CSRF_TOKEN__", self.server.csrf_token).encode("utf-8")
            self._headers(HTTPStatus.OK, "text/html; charset=utf-8", len(payload))
            self.wfile.write(payload)
        elif path == "/api/cases":
            self._json(
                HTTPStatus.OK,
                {
                    "cases": self.server.coordinator.cases(),
                    "regular": self.server.coordinator.regular_run(),
                },
            )
        elif path == "/api/status":
            self._json(HTTPStatus.OK, self.server.coordinator.status())
        elif path == "/api/desktop/recording":
            self._json(HTTPStatus.OK, self.server.coordinator.recording_status())
        else:
            self._error(HTTPStatus.NOT_FOUND, "not_found")

    def _body(self) -> dict[str, object] | None:
        if self.headers.get_content_type() != "application/json":
            self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "json_required")
            return None
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_REQUEST_BYTES:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body_size_invalid")
            return None
        try:
            value = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            self._error(HTTPStatus.BAD_REQUEST, "json_invalid")
            return None
        if not isinstance(value, dict):
            self._error(HTTPStatus.BAD_REQUEST, "json_object_required")
            return None
        return value

    def do_POST(self) -> None:  # noqa: N802
        path = self._request_path()
        if not self._host_allowed():
            self.close_connection = True
            self._error(HTTPStatus.BAD_REQUEST, "host_not_allowed")
            return
        if not self._csrf_allowed():
            self.close_connection = True
            self._error(HTTPStatus.FORBIDDEN, "csrf_invalid")
            return
        body = self._body()
        if body is None:
            return
        try:
            if path == "/api/runs":
                if set(body) - {"case_id", "variant_ids"}:
                    raise FixtureRunError("request_key_unknown")
                case_id = body.get("case_id")
                variant_ids = body.get("variant_ids", [])
                if not isinstance(case_id, str) or not re.fullmatch(r"^[MLGD][1-6]$", case_id):
                    raise FixtureRunError("fixture_case_invalid")
                if (
                    not isinstance(variant_ids, list)
                    or len(variant_ids) > 20
                    or any(
                        not isinstance(value, str)
                        or not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$", value)
                        for value in variant_ids
                    )
                ):
                    raise FixtureRunError("fixture_variants_invalid")
                state = self.server.coordinator.start(case_id, variant_ids)
                self._json(HTTPStatus.ACCEPTED, state)
            elif path == "/api/runs/stop":
                if body:
                    raise FixtureRunError("request_body_must_be_empty")
                self._json(HTTPStatus.ACCEPTED, self.server.coordinator.stop())
            elif path == "/api/regular/start":
                if body:
                    raise FixtureRunError("request_body_must_be_empty")
                self._json(
                    HTTPStatus.ACCEPTED,
                    self.server.coordinator.start_regular(),
                )
            elif path == "/api/regular/stop":
                if body:
                    raise FixtureRunError("request_body_must_be_empty")
                self._json(
                    HTTPStatus.ACCEPTED,
                    self.server.coordinator.stop_regular(),
                )
            elif path == "/api/desktop/recording/start":
                if body:
                    raise FixtureRunError("request_body_must_be_empty")
                self._json(
                    HTTPStatus.OK,
                    self.server.coordinator.start_recording(),
                )
            elif path == "/api/desktop/recording/stop":
                if body:
                    raise FixtureRunError("request_body_must_be_empty")
                self._json(
                    HTTPStatus.OK,
                    self.server.coordinator.stop_recording(),
                )
            else:
                self._error(HTTPStatus.NOT_FOUND, "not_found")
        except KeyError:
            self._error(HTTPStatus.NOT_FOUND, "fixture_case_unknown")
        except FixtureRunError as error:
            status = (
                HTTPStatus.CONFLICT
                if error.args
                and error.args[0]
                in {
                    "fixture_run_already_active",
                    "fixture_run_not_active",
                }
                else HTTPStatus.BAD_REQUEST
            )
            self._error(status, str(error))


def serve(config_path: Path) -> None:
    config = ControlConfig.load(config_path)
    coordinator = FixtureCoordinator(config)
    server = FixtureControlServer(config, coordinator)
    print(
        json.dumps(
            {
                "event": "fixture_control_started",
                "bind": f"{config.bind_host}:{config.bind_port}",
                "public_origin": config.public_origin,
            },
            sort_keys=True,
        ),
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the loopback fixture control plane.")
    parser.add_argument("--config", required=True, type=Path)
    arguments = parser.parse_args(argv)
    serve(arguments.config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
