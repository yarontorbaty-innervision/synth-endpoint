"""Fail-closed, self-healing supervisor for generated workflow scenarios.

The worker deliberately keeps operating-system and time boundaries injectable.
Unit tests can therefore exercise the complete state machine without opening a
GUI, sleeping in real time, or creating real child processes.
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import random
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Literal, Protocol

from PIL import Image, ImageStat, UnidentifiedImageError

from analyzer.orchestrator.bundler import bundle as bundle_orchestrator
from analyzer.preflight import PreflightConfig, Provider, run_preflight
from analyzer.variation_catalog import (
    CATALOG_FORMAT,
    sha256_file,
    sha256_tree,
)

CHECKPOINT_FORMAT = "innervision-worker-checkpoint/v1"
SUPPORTED_CATALOG_ALGORITHM_VERSION = "3"
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_JSONL_LINE_BYTES = 1024 * 1024
MIN_SCREENSHOT_WIDTH = 64
MIN_SCREENSHOT_HEIGHT = 64
MIN_SCREENSHOT_VARIANCE = 1.0
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_MODEL_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SENSITIVE_NAME = re.compile(r"(?i)(api.?key|auth|credential|password|secret|token|private.?key)")
_WINDOWS_ABSOLUTE_PATH = re.compile(r"^[A-Za-z]:[\\/]")
_UTC = timezone.utc  # noqa: UP017 - local test runner uses Python 3.9
_BEHAVIOR_PROFILES = frozenset({"off", "normal", "careful", "deterministic"})
_WINDOWS_PLATFORM_NAMES = frozenset({"nt", "windows", "win32"})
_SHA256_UNIT_DENOMINATOR = float(1 << 48)
_CAREFUL_TIMEOUT_MULTIPLIER = 2.0
_VERIFICATION_CALL_TIMEOUT_SECONDS = 30.0
_SAFE_CHILD_ENVIRONMENT_NAMES = frozenset(
    {
        "appdata",
        "comspec",
        "display",
        "home",
        "homedrive",
        "homepath",
        "lang",
        "lc_all",
        "localappdata",
        "path",
        "pathext",
        "programdata",
        "programfiles",
        "programfiles(x86)",
        "systemroot",
        "temp",
        "tmp",
        "tmpdir",
        "userprofile",
        "wayland_display",
        "windir",
        "xauthority",
    }
)
_WINDOWS_STALE_PROCESS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

try {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class InnervisionCommandLine {
    [DllImport("shell32.dll", SetLastError = true)]
    private static extern IntPtr CommandLineToArgvW(
        [MarshalAs(UnmanagedType.LPWStr)] string commandLine,
        out int argumentCount
    );

    [DllImport("kernel32.dll")]
    private static extern IntPtr LocalFree(IntPtr memory);

    public static string[] Split(string commandLine) {
        int count;
        IntPtr pointer = CommandLineToArgvW(commandLine, out count);
        if (pointer == IntPtr.Zero) {
            throw new InvalidOperationException("Command-line parsing failed.");
        }
        try {
            var arguments = new List<string>(count);
            for (int index = 0; index < count; index++) {
                IntPtr item = Marshal.ReadIntPtr(pointer, index * IntPtr.Size);
                arguments.Add(Marshal.PtrToStringUni(item));
            }
            return arguments.ToArray();
        } finally {
            LocalFree(pointer);
        }
    }
}
'@ -ErrorAction Stop

    $expectedExecutable = [IO.Path]::GetFullPath(
        $env:INNERVISION_STALE_ELECTRON
    )
    $catalogRoot = [IO.Path]::GetFullPath(
        $env:INNERVISION_STALE_CATALOG
    ).TrimEnd('\', '/')
    $catalogPrefix = $catalogRoot + [IO.Path]::DirectorySeparatorChar
    $expectedName = [IO.Path]::GetFileName($expectedExecutable)
    $nameFilter = $expectedName.Replace("'", "''")
    $graceMilliseconds = [Math]::Max(
        0,
        [int](
            [double]::Parse(
                $env:INNERVISION_STALE_GRACE,
                [Globalization.CultureInfo]::InvariantCulture
            ) * 1000
        )
    )
    $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'

    function Test-StaleWorkerProcess {
        param([object]$Process)

        if ([string]::IsNullOrWhiteSpace($Process.ExecutablePath)) {
            throw 'Unable to verify a matching-name process executable.'
        }
        $actualExecutable = [IO.Path]::GetFullPath(
            [string]$Process.ExecutablePath
        )
        if (-not $actualExecutable.Equals(
            $expectedExecutable,
            [StringComparison]::OrdinalIgnoreCase
        )) {
            return $false
        }
        if ([string]::IsNullOrWhiteSpace($Process.CommandLine)) {
            throw 'Unable to verify the configured Electron command line.'
        }
        $arguments = [InnervisionCommandLine]::Split(
            [string]$Process.CommandLine
        )
        if ($arguments -cnotcontains '--synth-worker') {
            return $false
        }
        if ($arguments.Length -lt 2) {
            return $false
        }
        try {
            $candidate = [IO.Path]::GetFullPath($arguments[1])
        } catch {
            return $false
        }
        return $candidate.StartsWith(
            $catalogPrefix,
            [StringComparison]::OrdinalIgnoreCase
        )
    }

    function Get-TreeIdentities {
        param([uint32]$RootProcessId)

        $snapshot = @(
            Get-CimInstance Win32_Process -ErrorAction Stop |
                Select-Object ProcessId, ParentProcessId, CreationDate
        )
        $ids = New-Object 'Collections.Generic.HashSet[uint32]'
        [void]$ids.Add($RootProcessId)
        do {
            $added = $false
            foreach ($item in $snapshot) {
                if (
                    $ids.Contains([uint32]$item.ParentProcessId) -and
                    $ids.Add([uint32]$item.ProcessId)
                ) {
                    $added = $true
                }
            }
        } while ($added)

        $identities = @{}
        foreach ($item in $snapshot) {
            if ($ids.Contains([uint32]$item.ProcessId)) {
                $identities[[string]$item.ProcessId] = [string]$item.CreationDate
            }
        }
        return $identities
    }

    function Test-TreeStopped {
        param([hashtable]$Identities)

        foreach ($processId in $Identities.Keys) {
            $current = @(
                Get-CimInstance Win32_Process `
                    -Filter ("ProcessId = {0}" -f $processId) `
                    -ErrorAction Stop
            )
            if (
                $current.Count -gt 0 -and
                [string]$current[0].CreationDate -ceq $Identities[$processId]
            ) {
                return $false
            }
        }
        return $true
    }

    $stopped = 0
    $processes = @(
        Get-CimInstance Win32_Process `
            -Filter ("Name = '{0}'" -f $nameFilter) `
            -ErrorAction Stop
    )
    foreach ($process in $processes) {
        $current = @(
            Get-CimInstance Win32_Process `
                -Filter ("ProcessId = {0}" -f $process.ProcessId) `
                -ErrorAction Stop
        )
        if (
            $current.Count -eq 0 -or
            -not (Test-StaleWorkerProcess -Process $current[0])
        ) {
            continue
        }
        $process = $current[0]
        $identities = Get-TreeIdentities `
            -RootProcessId ([uint32]$process.ProcessId)
        & $taskkill /PID ([string]$process.ProcessId) /T *> $null
        if ($graceMilliseconds -gt 0) {
            Start-Sleep -Milliseconds $graceMilliseconds
        }
        if (-not (Test-TreeStopped -Identities $identities)) {
            $currentRoot = @(
                Get-CimInstance Win32_Process `
                    -Filter ("ProcessId = {0}" -f $process.ProcessId) `
                    -ErrorAction Stop
            )
            if (
                $currentRoot.Count -gt 0 -and
                (Test-StaleWorkerProcess -Process $currentRoot[0])
            ) {
                & $taskkill /PID ([string]$process.ProcessId) /T /F *> $null
            }
        }
        if (-not (Test-TreeStopped -Identities $identities)) {
            throw 'A stale generated process tree could not be stopped.'
        }
        $stopped += 1
    }
    [Console]::Out.WriteLine([string]$stopped)
} catch {
    exit 1
}
"""


class ProcessHandle(Protocol):
    """Minimal child-process interface used by the supervisor."""

    pid: int

    def poll(self) -> int | None:
        """Return the exit code, or ``None`` while running."""

    def wait(self, timeout: float | None = None) -> int:
        """Wait for completion and return the exit code."""

    def terminate(self) -> None:
        """Request graceful termination."""

    def kill(self) -> None:
        """Force termination."""


class ProcessLauncher(Protocol):
    """Injectable process creation boundary."""

    def __call__(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        stdout: int | BinaryIO,
        stderr: int | BinaryIO,
    ) -> ProcessHandle:
        """Start a child process."""


class StaleProcessCleaner(Protocol):
    """Injected boundary for verified prior-worker process cleanup."""

    def __call__(
        self,
        electron_executable: Path,
        catalog_root: Path,
        grace_seconds: float,
        /,
    ) -> int:
        """Stop matching stale trees and return the verified count."""


class InstanceLockHandle(Protocol):
    """Owned single-instance lock released when the worker exits."""

    def release(self) -> None:
        """Release the lock without unlinking its persistent lock file."""


class OutcomeStatus(str, Enum):  # noqa: UP042 - local test runner uses Python 3.9
    """Terminal status for one scenario attempt."""

    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"
    STOPPED = "stopped"


@dataclass(frozen=True)
class WorkerConfig:
    """Validated configuration for a worker process."""

    catalog_root: Path
    output_root: Path
    electron_executable: Path
    desktop_executable: Path
    target_environment: str
    preflight_config: PreflightConfig = field(default_factory=PreflightConfig)
    manifest_path: Path | None = None
    stop_marker: Path | None = None
    playback_mode: Literal["deterministic", "verified"] = "deterministic"
    gemini_model: str | None = None
    random_seed: int = 1
    recent_history_count: int = 12
    max_attempts_per_scenario: int = 3
    retry_backoff_initial_seconds: float = 1.0
    retry_backoff_max_seconds: float = 30.0
    quarantine_after_failures: int = 3
    quarantine_seconds: float = 15 * 60.0
    completion_timeout_multiplier: float = 2.0
    completion_grace_seconds: float = 30.0
    max_completion_seconds: float = 60 * 60.0
    poll_interval_seconds: float = 0.5
    heartbeat_interval_seconds: float = 15.0
    cooldown_min_seconds: float = 30.0
    cooldown_max_seconds: float = 90.0
    process_termination_grace_seconds: float = 5.0
    desktop_startup_stability_seconds: float = 10.0
    retention_max_age_seconds: float = 7 * 24 * 60 * 60.0
    retention_max_bytes: int = 20 * 1024 * 1024 * 1024
    playback_speed: float = 1.0
    behavior_profile: str = "normal"
    verify_sample_rate: float = 0.10
    max_rotations: int | None = None

    def __post_init__(self) -> None:
        """Normalize paths and reject unsafe or unbounded values."""

        for name in (
            "catalog_root",
            "output_root",
            "electron_executable",
            "desktop_executable",
        ):
            path = Path(getattr(self, name)).expanduser()
            object.__setattr__(self, name, _resolve_configured_path(path, name))
        if self.manifest_path is not None:
            object.__setattr__(self, "manifest_path", Path(self.manifest_path).expanduser())
        if self.stop_marker is not None:
            object.__setattr__(self, "stop_marker", Path(self.stop_marker).expanduser())

        if not isinstance(self.target_environment, str) or not _SAFE_IDENTIFIER.fullmatch(
            self.target_environment
        ):
            raise ValueError("target_environment must be a safe non-empty identifier")
        if self.playback_mode not in {"deterministic", "verified"}:
            raise ValueError("playback_mode must be deterministic or verified")
        if self.playback_mode == "verified" and (
            not isinstance(self.gemini_model, str)
            or not _SAFE_MODEL_IDENTIFIER.fullmatch(self.gemini_model)
        ):
            raise ValueError("verified playback requires a safe gemini_model identifier")
        if self.random_seed < 0:
            raise ValueError("random_seed must be non-negative")
        if self.recent_history_count < 0:
            raise ValueError("recent_history_count must be non-negative")
        if self.max_attempts_per_scenario < 1:
            raise ValueError("max_attempts_per_scenario must be positive")
        if self.quarantine_after_failures < 1:
            raise ValueError("quarantine_after_failures must be positive")
        if self.max_rotations is not None and self.max_rotations < 0:
            raise ValueError("max_rotations must be non-negative")

        positive_values = {
            "retry_backoff_max_seconds": self.retry_backoff_max_seconds,
            "completion_timeout_multiplier": self.completion_timeout_multiplier,
            "max_completion_seconds": self.max_completion_seconds,
            "poll_interval_seconds": self.poll_interval_seconds,
            "heartbeat_interval_seconds": self.heartbeat_interval_seconds,
            "process_termination_grace_seconds": self.process_termination_grace_seconds,
            "playback_speed": self.playback_speed,
        }
        for name, value in positive_values.items():
            if not _positive_finite(value):
                raise ValueError(f"{name} must be finite and positive")

        non_negative_values = {
            "retry_backoff_initial_seconds": self.retry_backoff_initial_seconds,
            "quarantine_seconds": self.quarantine_seconds,
            "completion_grace_seconds": self.completion_grace_seconds,
            "cooldown_min_seconds": self.cooldown_min_seconds,
            "cooldown_max_seconds": self.cooldown_max_seconds,
            "desktop_startup_stability_seconds": self.desktop_startup_stability_seconds,
            "retention_max_age_seconds": self.retention_max_age_seconds,
        }
        for name, value in non_negative_values.items():
            if not _non_negative_finite(value):
                raise ValueError(f"{name} must be finite and non-negative")
        if self.retry_backoff_initial_seconds > self.retry_backoff_max_seconds:
            raise ValueError("retry backoff minimum exceeds maximum")
        if self.cooldown_min_seconds > self.cooldown_max_seconds:
            raise ValueError("cooldown minimum exceeds maximum")
        if not 0.0 <= self.verify_sample_rate <= 1.0:
            raise ValueError("verify_sample_rate must be between zero and one")
        if not _is_non_negative_int(self.retention_max_bytes):
            raise ValueError("retention_max_bytes must be a non-negative integer")
        if self.behavior_profile not in _BEHAVIOR_PROFILES:
            raise ValueError("behavior_profile must be off, normal, careful, or deterministic")

    @property
    def resolved_manifest_path(self) -> Path:
        """Return the configured manifest path without resolving symlinks."""

        if self.manifest_path is None:
            return self.catalog_root / "manifest.json"
        if self.manifest_path.is_absolute():
            return self.manifest_path
        return self.catalog_root / self.manifest_path

    @property
    def resolved_stop_marker(self) -> Path:
        """Return the operator stop marker path."""

        return self.stop_marker or self.output_root / "STOP"


@dataclass(frozen=True)
class CatalogEntry:
    """A fully verified runnable catalog scenario."""

    id: str
    index: int
    name: str
    workflow_path: Path
    app_path: Path
    workflow_sha256: str
    app_sha256: str
    expected_duration_seconds: float
    weight: float
    target_environments: tuple[str, ...]
    logical_action_ids: tuple[str, ...]
    logical_action_count: int
    workflow_iterations: int

    @property
    def scenario_id(self) -> str:
        """Alias used by worker telemetry."""

        return self.id


@dataclass
class Checkpoint:
    """Crash-safe worker progress and per-scenario health."""

    recent_ids: tuple[str, ...] = ()
    rotation_counter: int = 0
    consecutive_failures: dict[str, int] = field(default_factory=dict)
    quarantine_until: dict[str, datetime] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        """Return a deterministic JSON-compatible representation."""

        return {
            "format": CHECKPOINT_FORMAT,
            "recent_ids": list(self.recent_ids),
            "rotation_counter": self.rotation_counter,
            "consecutive_failures": dict(sorted(self.consecutive_failures.items())),
            "quarantine_until": {
                scenario_id: _format_timestamp(value)
                for scenario_id, value in sorted(self.quarantine_until.items())
            },
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> Checkpoint:
        """Parse and strictly validate a checkpoint object."""

        if value.get("format") != CHECKPOINT_FORMAT:
            raise CheckpointError("checkpoint_format_invalid")
        counter = value.get("rotation_counter")
        if not _is_non_negative_int(counter):
            raise CheckpointError("checkpoint_rotation_invalid")
        assert isinstance(counter, int)

        raw_recent = value.get("recent_ids")
        if not isinstance(raw_recent, list):
            raise CheckpointError("checkpoint_recent_ids_invalid")
        recent: list[str] = []
        for scenario_id in raw_recent:
            if not isinstance(scenario_id, str) or not _SAFE_IDENTIFIER.fullmatch(scenario_id):
                raise CheckpointError("checkpoint_recent_ids_invalid")
            recent.append(scenario_id)

        raw_failures = value.get("consecutive_failures")
        if not isinstance(raw_failures, dict):
            raise CheckpointError("checkpoint_failures_invalid")
        failures: dict[str, int] = {}
        for scenario_id, count in raw_failures.items():
            if (
                not isinstance(scenario_id, str)
                or not _SAFE_IDENTIFIER.fullmatch(scenario_id)
                or not _is_non_negative_int(count)
            ):
                raise CheckpointError("checkpoint_failures_invalid")
            failures[scenario_id] = count

        raw_quarantine = value.get("quarantine_until")
        if not isinstance(raw_quarantine, dict):
            raise CheckpointError("checkpoint_quarantine_invalid")
        quarantine: dict[str, datetime] = {}
        for scenario_id, timestamp in raw_quarantine.items():
            if not isinstance(scenario_id, str) or not _SAFE_IDENTIFIER.fullmatch(scenario_id):
                raise CheckpointError("checkpoint_quarantine_invalid")
            quarantine[scenario_id] = _parse_timestamp(timestamp, "checkpoint_quarantine_invalid")

        return cls(
            recent_ids=tuple(recent),
            rotation_counter=int(counter),
            consecutive_failures=failures,
            quarantine_until=quarantine,
        )


@dataclass(frozen=True)
class Outcome:
    """Structured result for one launched scenario attempt."""

    rotation: int
    scenario_id: str
    attempt: int
    status: OutcomeStatus
    reason: str
    started_at: datetime
    ended_at: datetime
    duration_seconds: float
    process_exit_code: int | None = None
    session_log: str | None = None
    action_count: int = 0
    screenshot_count: int = 0
    estimated_cost_usd: float | None = 0.0
    detail: str | None = None

    @property
    def successful(self) -> bool:
        """Return whether this attempt produced validated evidence."""

        return self.status is OutcomeStatus.SUCCESS

    def to_dict(self) -> dict[str, object]:
        """Return a safe JSON-compatible telemetry record."""

        record: dict[str, object] = {
            "timestamp": _format_timestamp(self.ended_at),
            "rotation": self.rotation,
            "scenario_id": self.scenario_id,
            "attempt": self.attempt,
            "status": self.status.value,
            "reason": self.reason,
            "started_at": _format_timestamp(self.started_at),
            "ended_at": _format_timestamp(self.ended_at),
            "duration_seconds": round(self.duration_seconds, 6),
            "process_exit_code": self.process_exit_code,
            "session_log": self.session_log,
            "action_count": self.action_count,
            "screenshot_count": self.screenshot_count,
            "estimated_cost_usd": self.estimated_cost_usd,
        }
        if self.detail:
            record["detail"] = self.detail
        return record


@dataclass(frozen=True)
class SessionValidation:
    """Evidence extracted from a valid orchestrator session."""

    session_log: Path
    action_count: int
    successful_ground_truth_count: int
    screenshot_count: int


@dataclass(frozen=True)
class CostRollup:
    """Aggregate of one attempt's ``llm-usage.jsonl`` records."""

    records: int = 0
    successful_records: int = 0
    prompt_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    providers: tuple[str, ...] = ()
    models: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Return JSON-compatible aggregate fields."""

        return {
            "records": self.records,
            "successful_records": self.successful_records,
            "prompt_tokens": self.prompt_tokens,
            "output_tokens": self.output_tokens,
            "thought_tokens": self.thought_tokens,
            "cached_tokens": self.cached_tokens,
            "total_tokens": self.total_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "providers": list(self.providers),
            "models": list(self.models),
        }


class WorkerError(RuntimeError):
    """Controlled worker failure that is safe to expose in telemetry."""

    def __init__(self, reason: str, detail: str | None = None):
        self.reason = reason
        self.detail = detail
        super().__init__(reason)


class ManifestError(WorkerError):
    """Catalog validation failure."""


class CheckpointError(WorkerError):
    """Checkpoint validation failure."""


class SessionValidationError(WorkerError):
    """Session evidence validation failure."""


class CostRollupError(WorkerError):
    """LLM usage rollup validation failure."""


class NoEligibleScenarioError(WorkerError):
    """All catalog entries are currently quarantined."""

    def __init__(self, retry_at: datetime):
        self.retry_at = retry_at
        super().__init__("all_scenarios_quarantined")


def _utcnow() -> datetime:
    return datetime.now(_UTC)


def _default_preflight(config: PreflightConfig) -> object:
    return run_preflight(config)


@dataclass
class FileInstanceLock:
    """Cross-platform OS lock whose ownership is released automatically on crash."""

    path: Path
    descriptor: int
    _released: bool = False

    @classmethod
    def acquire(cls, path: Path) -> FileInstanceLock:
        lock_path = Path(path)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        if lock_path.is_symlink():
            raise WorkerError("worker_lock_path_invalid")
        flags = os.O_RDWR | os.O_CREAT
        no_follow = getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(lock_path, flags | no_follow, 0o600)
        except OSError:
            raise WorkerError("worker_lock_open_failed") from None

        acquired = False
        try:
            path_stat = lock_path.lstat()
            descriptor_stat = os.fstat(descriptor)
            if stat.S_ISLNK(path_stat.st_mode) or (
                path_stat.st_dev,
                path_stat.st_ino,
            ) != (descriptor_stat.st_dev, descriptor_stat.st_ino):
                raise WorkerError("worker_lock_path_invalid")
            if os.fstat(descriptor).st_size < 1:
                os.write(descriptor, b"\0")
                os.fsync(descriptor)
            os.lseek(descriptor, 0, os.SEEK_SET)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
                else:
                    import fcntl

                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise WorkerError("worker_already_running") from None
                raise WorkerError("worker_lock_failed") from None
            acquired = True
            metadata = _json_bytes(
                {
                    "format": "innervision-worker-lock/v1",
                    "pid": os.getpid(),
                    "acquired_at": _format_timestamp(_utcnow()),
                }
            )
            os.lseek(descriptor, 0, os.SEEK_SET)
            os.ftruncate(descriptor, 0)
            os.write(descriptor, b"\0" + metadata)
            os.fsync(descriptor)
            return cls(path=lock_path, descriptor=descriptor)
        except Exception:
            if acquired:
                _unlock_file_descriptor(descriptor)
            os.close(descriptor)
            raise

    def release(self) -> None:
        if self._released:
            return
        try:
            os.lseek(self.descriptor, 0, os.SEEK_SET)
            os.ftruncate(self.descriptor, 0)
            os.write(self.descriptor, b"\0")
            os.fsync(self.descriptor)
        except OSError:
            pass
        finally:
            _unlock_file_descriptor(self.descriptor)
            os.close(self.descriptor)
            self._released = True


def _unlock_file_descriptor(descriptor: int) -> None:
    try:
        os.lseek(descriptor, 0, os.SEEK_SET)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_UN)
    except OSError:
        pass


def _default_acquire_instance_lock(path: Path) -> InstanceLockHandle:
    return FileInstanceLock.acquire(path)


@dataclass
class AttachedProcessHandle:
    """Non-owning view of an already-running process."""

    pid: int
    is_alive: Callable[[int], bool]

    def poll(self) -> int | None:
        return None if self.is_alive(self.pid) else 0

    def wait(self, timeout: float | None = None) -> int:
        started = time.monotonic()
        while self.poll() is None:
            if timeout is not None and time.monotonic() - started >= timeout:
                raise subprocess.TimeoutExpired(str(self.pid), timeout)
            time.sleep(0.05)
        return 0

    def terminate(self) -> None:
        """Do not terminate a process owned by another worker invocation."""

    def kill(self) -> None:
        """Do not kill a process owned by another worker invocation."""


def _windows_process_image(process_id: int) -> Path | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = getattr(ctypes, "windll").kernel32
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.restype = wintypes.BOOL
        process = kernel32.OpenProcess(0x1000, False, process_id)
        if not process:
            return None
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size)):
                return None
            return Path(buffer.value)
        finally:
            kernel32.CloseHandle(process)
    except (AttributeError, OSError, ValueError):
        return None


def _windows_process_ids() -> tuple[int, ...]:
    if os.name != "nt":
        return ()
    try:
        import ctypes
        from ctypes import wintypes

        class ProcessEntry(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = getattr(ctypes, "windll").kernel32
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.restype = wintypes.BOOL
        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
        invalid_handle = ctypes.c_void_p(-1).value
        if snapshot == invalid_handle:
            return ()
        process_ids: list[int] = []
        try:
            entry = ProcessEntry()
            entry.dwSize = ctypes.sizeof(ProcessEntry)
            found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while found:
                process_ids.append(int(entry.th32ProcessID))
                found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        return tuple(process_ids)
    except (AttributeError, OSError, ValueError):
        return ()


def _windows_process_matches(process_id: int, executable: Path) -> bool:
    image = _windows_process_image(process_id)
    return image is not None and os.path.normcase(str(image.resolve())) == os.path.normcase(
        str(executable.resolve())
    )


def _windows_process_session(process_id: int) -> int | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        session_id = wintypes.DWORD()
        kernel32 = getattr(ctypes, "windll").kernel32
        if not kernel32.ProcessIdToSessionId(process_id, ctypes.byref(session_id)):
            return None
        return int(session_id.value)
    except (AttributeError, OSError, ValueError):
        return None


def find_existing_desktop_process(
    executable: Path,
    *,
    platform_name: str | None = None,
    process_ids: Callable[[], Sequence[int]] = _windows_process_ids,
    process_image: Callable[[int], Path | None] = _windows_process_image,
    process_session: Callable[[int], int | None] = _windows_process_session,
    process_matches: Callable[[int, Path], bool] = _windows_process_matches,
) -> ProcessHandle | None:
    """Attach non-owningly to an exact-path Desktop process on Windows."""

    if (platform_name or os.name).lower() not in _WINDOWS_PLATFORM_NAMES:
        return None
    expected = os.path.normcase(str(Path(executable).resolve()))
    current_session = process_session(os.getpid())
    if current_session is None:
        return None
    for process_id in process_ids():
        image = process_image(process_id)
        if image is None or os.path.normcase(str(image.resolve())) != expected:
            continue
        candidate_session = process_session(process_id)
        if candidate_session != current_session:
            continue

        def attached_process_is_alive(pid: int) -> bool:
            return process_matches(pid, Path(executable)) and (
                process_session(pid) == current_session
            )

        return AttachedProcessHandle(pid=process_id, is_alive=attached_process_is_alive)
    return None


def _default_find_desktop(path: Path) -> ProcessHandle | None:
    return find_existing_desktop_process(path)


def _default_launch_process(
    command: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdout: int | BinaryIO,
    stderr: int | BinaryIO,
) -> ProcessHandle:
    if os.name == "nt":
        return subprocess.Popen(
            list(command),
            cwd=str(cwd),
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            close_fds=True,
            creationflags=int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)),
        )
    return subprocess.Popen(
        list(command),
        cwd=str(cwd),
        env=dict(env),
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        close_fds=True,
        start_new_session=True,
    )


def _default_kill_group(process_id: int, selected_signal: int) -> None:
    """Signal a POSIX process group without breaking module import on Windows."""

    kill_group = getattr(os, "killpg", None)
    if kill_group is None:
        raise OSError("Process-group signaling is unavailable on this platform.")
    kill_group(process_id, selected_signal)


def terminate_process_tree(
    process: ProcessHandle,
    grace_seconds: float = 5.0,
    *,
    platform_name: str | None = None,
    command_runner: Callable[..., object] = subprocess.run,
    kill_group: Callable[[int, int], None] = _default_kill_group,
) -> None:
    """Terminate a launched process and all descendants on Windows or Unix."""

    platform_value = (platform_name or os.name).lower()
    pid = process.pid
    if platform_value in _WINDOWS_PLATFORM_NAMES:
        try:
            command_runner(
                ["taskkill", "/PID", str(pid), "/T"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass
    else:
        try:
            kill_group(pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass

    try:
        process.wait(timeout=max(0.0, grace_seconds))
        return
    except Exception:
        pass

    if platform_value in _WINDOWS_PLATFORM_NAMES:
        try:
            command_runner(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass
    else:
        try:
            kill_group(pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass

    try:
        process.wait(timeout=max(0.0, grace_seconds))
        return
    except Exception:
        pass
    try:
        process.kill()
    except Exception:
        pass
    try:
        process.wait(timeout=max(0.0, grace_seconds))
    except Exception:
        pass


def stale_worker_process_matches(
    process_executable: Path,
    command: Sequence[str],
    *,
    electron_executable: Path,
    catalog_root: Path,
) -> bool:
    """Return whether a process is an exact generated-worker Electron match."""

    if len(command) < 2 or "--synth-worker" not in command:
        return False
    try:
        actual_executable = process_executable.resolve(strict=False)
        expected_executable = electron_executable.resolve(strict=False)
        expected_catalog = catalog_root.resolve(strict=False)
        app_argument = Path(command[1])
        if not app_argument.is_absolute():
            return False
        app_path = app_argument.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False
    if os.path.normcase(str(actual_executable)) != os.path.normcase(str(expected_executable)):
        return False
    return app_path != expected_catalog and _contained(app_path, expected_catalog)


def _environment_value(environment: Mapping[str, str], name: str) -> str | None:
    expected = name.casefold()
    for key, value in environment.items():
        if key.casefold() == expected:
            return value
    return None


def _stop_stale_windows_processes(
    electron_executable: Path,
    catalog_root: Path,
    grace_seconds: float,
    *,
    command_runner: Callable[..., object],
    environment: Mapping[str, str],
) -> int:
    system_root = _environment_value(environment, "SystemRoot")
    if not system_root:
        raise WorkerError("stale_process_cleanup_failed")
    powershell = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if (
        not powershell.is_file()
        or _path_has_symlink_component(powershell)
        or _path_has_symlink_component(electron_executable)
        or _path_has_symlink_component(catalog_root)
    ):
        raise WorkerError("stale_process_cleanup_failed")

    child_environment: dict[str, str] = {}
    for name in ("COMSPEC", "PATH", "PATHEXT", "TEMP", "TMP", "WINDIR"):
        value = _environment_value(environment, name)
        if value:
            child_environment[name] = value
    child_environment["SystemRoot"] = system_root
    child_environment["INNERVISION_STALE_ELECTRON"] = str(electron_executable)
    child_environment["INNERVISION_STALE_CATALOG"] = str(catalog_root)
    child_environment["INNERVISION_STALE_GRACE"] = format(
        max(0.0, grace_seconds),
        ".6f",
    )
    try:
        completed = command_runner(
            [
                str(powershell),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                _WINDOWS_STALE_PROCESS_SCRIPT,
            ],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=max(30.0, (max(0.0, grace_seconds) * 2.0) + 10.0),
            env=child_environment,
            creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
        )
    except Exception:
        raise WorkerError("stale_process_cleanup_failed") from None

    return_code = getattr(completed, "returncode", None)
    raw_count = getattr(completed, "stdout", None)
    if return_code != 0 or not isinstance(raw_count, str):
        raise WorkerError("stale_process_cleanup_failed")
    normalized_count = raw_count.strip()
    if not normalized_count.isascii() or not normalized_count.isdecimal():
        raise WorkerError("stale_process_cleanup_failed")
    count = int(normalized_count)
    if count < 0:
        raise WorkerError("stale_process_cleanup_failed")
    return count


def _linux_process_snapshot(process_id: int) -> tuple[Path, tuple[str, ...]] | None:
    process_root = Path("/proc") / str(process_id)
    try:
        executable = Path(os.readlink(process_root / "exe")).resolve(strict=False)
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError:
        return None
    try:
        with (process_root / "cmdline").open("rb") as stream:
            payload = stream.read(MAX_JSONL_LINE_BYTES + 1)
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError:
        raise WorkerError("stale_process_cleanup_failed") from None
    if len(payload) > MAX_JSONL_LINE_BYTES:
        raise WorkerError("stale_process_cleanup_failed")
    arguments = tuple(os.fsdecode(argument) for argument in payload.rstrip(b"\0").split(b"\0"))
    if not arguments or not arguments[0]:
        return None
    return executable, arguments


def _linux_process_group_id(process_id: int) -> int | None:
    try:
        payload = (Path("/proc") / str(process_id) / "stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError:
        raise WorkerError("stale_process_cleanup_failed") from None
    closing_parenthesis = payload.rfind(")")
    if closing_parenthesis < 0:
        raise WorkerError("stale_process_cleanup_failed")
    fields = payload[closing_parenthesis + 2 :].split()
    if len(fields) < 3:
        raise WorkerError("stale_process_cleanup_failed")
    try:
        return int(fields[2])
    except ValueError:
        raise WorkerError("stale_process_cleanup_failed") from None


def _linux_group_has_members(process_group_id: int) -> bool:
    try:
        process_entries = tuple(Path("/proc").iterdir())
    except OSError:
        raise WorkerError("stale_process_cleanup_failed") from None
    for entry in process_entries:
        if not entry.name.isdecimal():
            continue
        group_id = _linux_process_group_id(int(entry.name))
        if group_id == process_group_id:
            return True
    return False


def _wait_for_linux_group_exit(process_group_id: int, timeout: float) -> bool:
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if not _linux_group_has_members(process_group_id):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))


def _stop_stale_linux_processes(
    electron_executable: Path,
    catalog_root: Path,
    grace_seconds: float,
) -> int:
    try:
        process_ids = sorted(
            int(entry.name)
            for entry in Path("/proc").iterdir()
            if entry.name.isdecimal() and int(entry.name) != os.getpid()
        )
    except OSError:
        raise WorkerError("stale_process_cleanup_failed") from None

    stopped = 0
    for process_id in process_ids:
        snapshot = _linux_process_snapshot(process_id)
        if snapshot is None or not stale_worker_process_matches(
            snapshot[0],
            snapshot[1],
            electron_executable=electron_executable,
            catalog_root=catalog_root,
        ):
            continue

        current = _linux_process_snapshot(process_id)
        if current is None or not stale_worker_process_matches(
            current[0],
            current[1],
            electron_executable=electron_executable,
            catalog_root=catalog_root,
        ):
            continue
        process_group_id = _linux_process_group_id(process_id)
        if process_group_id != process_id:
            raise WorkerError("stale_process_cleanup_failed")
        try:
            os.killpg(process_group_id, signal.SIGTERM)
        except ProcessLookupError:
            if _linux_group_has_members(process_group_id):
                raise WorkerError("stale_process_cleanup_failed") from None
        except OSError:
            raise WorkerError("stale_process_cleanup_failed") from None
        if not _wait_for_linux_group_exit(process_group_id, grace_seconds):
            try:
                os.killpg(process_group_id, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                raise WorkerError("stale_process_cleanup_failed") from None
            if not _wait_for_linux_group_exit(process_group_id, grace_seconds):
                raise WorkerError("stale_process_cleanup_failed")
        stopped += 1
    return stopped


def stop_stale_worker_processes(
    electron_executable: Path,
    catalog_root: Path,
    grace_seconds: float,
    *,
    platform_name: str | None = None,
    command_runner: Callable[..., object] = subprocess.run,
    environment: Mapping[str, str] | None = None,
) -> int:
    """Stop stale generated Electron trees without exposing their commands."""

    platform_value = (platform_name or ("windows" if os.name == "nt" else sys.platform)).lower()
    if platform_value in _WINDOWS_PLATFORM_NAMES:
        return _stop_stale_windows_processes(
            electron_executable,
            catalog_root,
            grace_seconds,
            command_runner=command_runner,
            environment=os.environ if environment is None else environment,
        )
    if platform_value.startswith("linux"):
        return _stop_stale_linux_processes(
            electron_executable,
            catalog_root,
            grace_seconds,
        )
    return 0


@dataclass(frozen=True)
class RetentionResult:
    """Deterministic summary of bounded output cleanup."""

    deleted_names: tuple[str, ...] = ()
    deleted_bytes: int = 0
    remaining_bytes: int = 0
    skipped_symlinks: tuple[str, ...] = ()


@dataclass(frozen=True)
class _RetentionCandidate:
    path: Path
    modified_at: float
    size_bytes: int
    protected: bool


def _lexical_absolute(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def _stat_is_symlink_or_reparse(stat_result: os.stat_result) -> bool:
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    file_attributes = getattr(stat_result, "st_file_attributes", 0)
    return stat.S_ISLNK(stat_result.st_mode) or bool(file_attributes & reparse_flag)


def _path_has_symlink_component(path: Path) -> bool:
    absolute = _lexical_absolute(Path(path))
    parts = absolute.parts
    if not parts:
        return True
    current = Path(parts[0])
    for part in parts[1:]:
        current /= part
        try:
            current_stat = current.lstat()
        except FileNotFoundError:
            break
        except OSError:
            return True
        if _stat_is_symlink_or_reparse(current_stat):
            return True
    return False


def _resolve_configured_path(path: Path, name: str) -> Path:
    absolute = _lexical_absolute(path)
    if _path_has_symlink_component(absolute):
        raise ValueError(f"{name} must not contain symlink ancestors")
    try:
        resolved = absolute.resolve(strict=False)
    except OSError:
        raise ValueError(f"{name} could not be resolved") from None
    if _path_has_symlink_component(resolved):
        raise ValueError(f"{name} must not contain symlink ancestors")
    return resolved


def _paths_overlap(left: Path, right: Path) -> bool:
    left_absolute = _lexical_absolute(left)
    right_absolute = _lexical_absolute(right)
    return _contained(left_absolute, right_absolute) or _contained(
        right_absolute,
        left_absolute,
    )


def _measure_without_symlinks(path: Path) -> tuple[int, bool]:
    try:
        stat_result = path.lstat()
    except OSError:
        return (0, True)
    if _stat_is_symlink_or_reparse(stat_result):
        return (0, True)
    if not path.is_dir():
        return (stat_result.st_size, False)

    size = stat_result.st_size
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                entry_path = Path(entry.path)
                if entry.is_symlink():
                    return (0, True)
                child_size, unsafe = _measure_without_symlinks(entry_path)
                if unsafe:
                    return (0, True)
                size += child_size
    except OSError:
        return (0, True)
    return (size, False)


def prune_output_retention(
    root: Path,
    *,
    now: datetime,
    max_age_seconds: float,
    max_bytes: int,
    protected_paths: Sequence[Path] = (),
) -> RetentionResult:
    """Prune oldest immediate children without traversing or deleting symlinks."""

    root = _lexical_absolute(Path(root))
    if _path_has_symlink_component(root):
        raise WorkerError("retention_root_invalid")
    if not root.exists():
        return RetentionResult()
    if not root.is_dir():
        raise WorkerError("retention_root_invalid")
    if not _non_negative_finite(max_age_seconds) or not _is_non_negative_int(max_bytes):
        raise ValueError("retention limits must be non-negative")

    protected = tuple(_lexical_absolute(Path(path)) for path in protected_paths)
    candidates: list[_RetentionCandidate] = []
    skipped_symlinks: list[str] = []
    try:
        children = sorted(root.iterdir(), key=lambda path: path.name)
    except OSError:
        raise WorkerError("retention_scan_failed") from None
    for child in children:
        size_bytes, unsafe = _measure_without_symlinks(child)
        if unsafe:
            skipped_symlinks.append(child.name)
            continue
        try:
            modified_at = child.lstat().st_mtime
        except OSError:
            skipped_symlinks.append(child.name)
            continue
        candidates.append(
            _RetentionCandidate(
                path=child,
                modified_at=modified_at,
                size_bytes=size_bytes,
                protected=any(_paths_overlap(child, path) for path in protected),
            )
        )

    remaining = {candidate.path: candidate for candidate in candidates}
    deleted_names: list[str] = []
    deleted_bytes = 0

    def remove(candidate: _RetentionCandidate) -> bool:
        nonlocal deleted_bytes
        if candidate.protected:
            return False
        try:
            if candidate.path.is_symlink():
                return False
            if candidate.path.is_dir():
                shutil.rmtree(candidate.path)
            else:
                candidate.path.unlink()
        except OSError:
            return False
        remaining.pop(candidate.path, None)
        deleted_names.append(candidate.path.name)
        deleted_bytes += candidate.size_bytes
        return True

    cutoff = now.timestamp() - float(max_age_seconds)
    ordered = sorted(candidates, key=lambda item: (item.modified_at, item.path.name))
    for candidate in ordered:
        if candidate.modified_at < cutoff:
            remove(candidate)

    remaining_bytes = sum(candidate.size_bytes for candidate in remaining.values())
    if remaining_bytes > max_bytes:
        for candidate in ordered:
            if remaining_bytes <= max_bytes:
                break
            if candidate.path not in remaining:
                continue
            if remove(candidate):
                remaining_bytes -= candidate.size_bytes

    return RetentionResult(
        deleted_names=tuple(deleted_names),
        deleted_bytes=deleted_bytes,
        remaining_bytes=sum(candidate.size_bytes for candidate in remaining.values()),
        skipped_symlinks=tuple(sorted(skipped_symlinks)),
    )


@dataclass(frozen=True)
class WorkerDependencies:
    """All nondeterministic and operating-system worker boundaries."""

    preflight: Callable[[PreflightConfig], object] = _default_preflight
    launch_process: ProcessLauncher = _default_launch_process
    terminate_tree: Callable[[ProcessHandle, float], None] = terminate_process_tree
    stop_stale_processes: StaleProcessCleaner = stop_stale_worker_processes
    find_desktop_process: Callable[[Path], ProcessHandle | None] = _default_find_desktop
    acquire_instance_lock: Callable[[Path], InstanceLockHandle] = _default_acquire_instance_lock
    utcnow: Callable[[], datetime] = _utcnow
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    environ: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))


def _positive_finite(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) > 0.0
    )


def _non_negative_finite(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0.0
    )


def _is_non_negative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=_UTC)
    return value.astimezone(_UTC).isoformat().replace("+00:00", "Z")


def _parse_timestamp(value: object, reason: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise CheckpointError(reason)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise CheckpointError(reason) from None
    if parsed.tzinfo is None:
        raise CheckpointError(reason)
    return parsed.astimezone(_UTC)


def _json_bytes(value: object) -> bytes:
    try:
        serialized = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as error:
        raise WorkerError("telemetry_serialization_failed") from error
    return (serialized + "\n").encode("utf-8")


def append_jsonl(path: Path, value: Mapping[str, object]) -> None:
    """Append one fsynced JSON record without following a destination symlink."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    payload = _json_bytes(value)
    if len(payload) > MAX_JSONL_LINE_BYTES:
        raise WorkerError("telemetry_record_too_large")
    try:
        descriptor = os.open(path, flags, 0o600)
    except OSError as error:
        raise WorkerError("telemetry_open_failed") from error
    try:
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise WorkerError("telemetry_write_failed")
            view = view[written:]
        os.fsync(descriptor)
    except OSError as error:
        raise WorkerError("telemetry_write_failed") from error
    finally:
        os.close(descriptor)


def atomic_write_json(path: Path, value: Mapping[str, object]) -> None:
    """Atomically replace a JSON file using a same-directory fsynced temporary."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = _json_bytes(value)
    if len(payload) > MAX_JSON_BYTES:
        raise WorkerError("atomic_json_too_large")
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        try:
            directory_descriptor = os.open(path.parent, os.O_RDONLY)
        except OSError:
            directory_descriptor = None
        if directory_descriptor is not None:
            try:
                os.fsync(directory_descriptor)
            except OSError:
                pass
            finally:
                os.close(directory_descriptor)
    except OSError as error:
        raise WorkerError("atomic_json_write_failed") from error
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _read_json(path: Path, reason: str) -> object:
    try:
        size = path.stat().st_size
        if size > MAX_JSON_BYTES:
            raise WorkerError(reason)
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise WorkerError(reason) from None


def load_checkpoint(path: Path) -> Checkpoint:
    """Load a checkpoint, returning a fresh checkpoint when none exists."""

    path = Path(path)
    if not path.exists():
        return Checkpoint()
    if path.is_symlink() or not path.is_file():
        raise CheckpointError("checkpoint_path_invalid")
    try:
        value = _read_json(path, "checkpoint_json_invalid")
    except WorkerError as error:
        raise CheckpointError(error.reason) from None
    if not isinstance(value, dict):
        raise CheckpointError("checkpoint_json_invalid")
    return Checkpoint.from_dict(value)


def save_checkpoint(path: Path, checkpoint: Checkpoint) -> None:
    """Persist a checkpoint atomically."""

    atomic_write_json(path, checkpoint.to_dict())


def redact_message(
    message: object,
    environ: Mapping[str, str] | None = None,
    *,
    limit: int = 512,
) -> str:
    """Return a single-line diagnostic with credentials and URIs removed."""

    text = str(message or "Operation failed without a diagnostic message.")
    for name, secret in (environ or {}).items():
        if _SENSITIVE_NAME.search(name) and secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)\b(Bearer|Basic)\s+[^\s,;]+", r"\1 [REDACTED]", text)
    text = re.sub(
        r"(?i)\b(api.?key|token|password|secret|authorization|credential)"
        r"\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED]",
        text,
    )
    text = re.sub(r"(?i)\bhttps?://[^\s'\"<>]+", "[REDACTED_URI]", text)
    text = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", text)
    text = re.sub(r"[\r\n]+", " ", text).strip()
    return text[: max(0, limit)] or "Operation failed without a diagnostic message."


def sanitized_child_environment(
    environ: Mapping[str, str],
    playback_mode: Literal["deterministic", "verified"],
) -> dict[str, str]:
    """Build a minimal child environment with an explicit credential allowlist."""

    if playback_mode not in {"deterministic", "verified"}:
        raise WorkerError("playback_mode_invalid")
    child = {
        name: value
        for name, value in environ.items()
        if name.casefold() in _SAFE_CHILD_ENVIRONMENT_NAMES
    }
    child["PYTHONUTF8"] = "1"
    child["PYTHONIOENCODING"] = "utf-8"
    if playback_mode == "verified":
        gemini_key = environ.get("GEMINI_API_KEY")
        if not gemini_key:
            raise WorkerError("gemini_api_key_missing")
        child["GEMINI_API_KEY"] = gemini_key
    return child


def _canonical_json_hash(value: object) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _contained(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _safe_catalog_path(
    root: Path,
    raw_value: object,
    *,
    kind: Literal["file", "directory"],
) -> Path:
    if not isinstance(raw_value, str) or not raw_value or "\\" in raw_value:
        raise ManifestError("catalog_path_invalid")
    if raw_value.startswith(("/", "\\")) or _WINDOWS_ABSOLUTE_PATH.match(raw_value):
        raise ManifestError("catalog_path_invalid")
    relative = PurePosixPath(raw_value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ManifestError("catalog_path_invalid")

    candidate = root.joinpath(*relative.parts)
    if _path_has_symlink_component(candidate):
        raise ManifestError("catalog_symlink_rejected")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        raise ManifestError("catalog_path_missing") from None
    if not _contained(resolved, root):
        raise ManifestError("catalog_path_escape")
    if kind == "file" and not resolved.is_file():
        raise ManifestError("catalog_file_missing")
    if kind == "directory" and not resolved.is_dir():
        raise ManifestError("catalog_directory_missing")
    return resolved


def _validate_sha256(value: object, reason: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ManifestError(reason)
    return value


def _target_environments(raw_allowlist: object, reason: str) -> tuple[str, ...]:
    if not isinstance(raw_allowlist, list) or not raw_allowlist:
        raise ManifestError(reason)
    allowlist: list[str] = []
    for environment in raw_allowlist:
        if not isinstance(environment, str) or not _SAFE_IDENTIFIER.fullmatch(environment):
            raise ManifestError(reason)
        if environment in allowlist:
            raise ManifestError(reason)
        allowlist.append(environment)
    return tuple(allowlist)


def _workflow_contract(workflow: Mapping[str, object]) -> tuple[tuple[str, ...], int]:
    raw_actions = workflow.get("actions")
    if not isinstance(raw_actions, list) or not raw_actions:
        raise ManifestError("workflow_json_invalid")

    logical_action_ids: list[str] = []
    for action in raw_actions:
        if not isinstance(action, dict):
            raise ManifestError("workflow_json_invalid")
        action_id = action.get("id")
        if (
            not isinstance(action_id, str)
            or not action_id
            or len(action_id) > 512
            or action_id != action_id.strip()
            or any(ord(character) < 32 or ord(character) == 127 for character in action_id)
        ):
            raise ManifestError("workflow_action_id_invalid")
        if action_id in logical_action_ids:
            raise ManifestError("workflow_action_id_duplicate")
        logical_action_ids.append(action_id)

    iterations = workflow.get("iterations", 1)
    if not isinstance(iterations, int) or isinstance(iterations, bool) or iterations < 1:
        raise ManifestError("workflow_iterations_invalid")
    return tuple(logical_action_ids), iterations


def load_catalog_entries(
    catalog_root: Path,
    *,
    target_environment: str,
    manifest_path: Path | None = None,
) -> tuple[CatalogEntry, ...]:
    """Load and cryptographically verify a runnable catalog manifest."""

    if not _SAFE_IDENTIFIER.fullmatch(target_environment):
        raise ManifestError("target_environment_invalid")
    configured_root = _lexical_absolute(Path(catalog_root).expanduser())
    if _path_has_symlink_component(configured_root):
        raise ManifestError("catalog_symlink_rejected")
    try:
        root = configured_root.resolve(strict=True)
    except OSError:
        raise ManifestError("catalog_root_missing") from None
    if _path_has_symlink_component(root) or not root.is_dir():
        raise ManifestError("catalog_root_invalid")

    requested_manifest = manifest_path or root / "manifest.json"
    if not requested_manifest.is_absolute():
        requested_manifest = root / requested_manifest
    requested_manifest = _lexical_absolute(requested_manifest)
    if _path_has_symlink_component(requested_manifest):
        raise ManifestError("manifest_path_invalid")
    try:
        resolved_manifest = requested_manifest.resolve(strict=True)
    except OSError:
        raise ManifestError("manifest_missing") from None
    if requested_manifest.is_symlink() or not _contained(resolved_manifest, root):
        raise ManifestError("manifest_path_invalid")
    if not resolved_manifest.is_file():
        raise ManifestError("manifest_missing")

    try:
        raw_manifest = _read_json(resolved_manifest, "manifest_json_invalid")
    except WorkerError as error:
        raise ManifestError(error.reason) from None
    if not isinstance(raw_manifest, dict):
        raise ManifestError("manifest_json_invalid")
    if raw_manifest.get("catalog_format") != CATALOG_FORMAT:
        raise ManifestError("catalog_format_unsupported")
    if raw_manifest.get("materialized_apps") is not True:
        raise ManifestError("catalog_apps_not_materialized")
    algorithm_version = raw_manifest.get("algorithm_version")
    if algorithm_version != SUPPORTED_CATALOG_ALGORITHM_VERSION:
        raise ManifestError("catalog_algorithm_version_unsupported")
    manifest_environments = _target_environments(
        raw_manifest.get("target_environments"),
        "catalog_target_environments_invalid",
    )
    if target_environment not in manifest_environments:
        raise ManifestError("target_environment_not_allowed")

    raw_entries = raw_manifest.get("entries")
    count = raw_manifest.get("count")
    if not isinstance(raw_entries, list) or not _is_non_negative_int(count):
        raise ManifestError("catalog_count_invalid")
    assert isinstance(count, int)
    manifest_count = count
    if manifest_count < 1 or manifest_count != len(raw_entries):
        raise ManifestError("catalog_count_mismatch")

    identity_entries: list[dict[str, object]] = []
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            raise ManifestError("catalog_entry_invalid")
        if "scenario_weight" in raw_entry or "target_environment_allowlist" in raw_entry:
            raise ManifestError("catalog_entry_field_unsupported")
        scenario_id = raw_entry.get("id")
        if not isinstance(scenario_id, str) or not _SAFE_IDENTIFIER.fullmatch(scenario_id):
            raise ManifestError("scenario_id_invalid")
        expected_duration = raw_entry.get("expected_duration_seconds")
        if not _positive_finite(expected_duration):
            raise ManifestError("scenario_duration_invalid")
        weight_value = raw_entry.get("weight")
        if not _positive_finite(weight_value):
            raise ManifestError("scenario_weight_invalid")
        allowlist = _target_environments(
            raw_entry.get("target_environments"),
            "target_environment_allowlist_invalid",
        )
        if allowlist != manifest_environments:
            raise ManifestError("target_environments_mismatch")
        identity_entries.append(
            {
                "app_sha256": _validate_sha256(
                    raw_entry.get("app_sha256"),
                    "app_hash_invalid",
                ),
                "expected_duration_seconds": expected_duration,
                "id": scenario_id,
                "target_environments": list(allowlist),
                "weight": weight_value,
                "workflow_sha256": _validate_sha256(
                    raw_entry.get("workflow_sha256"),
                    "workflow_hash_invalid",
                ),
            }
        )
    catalog_sha256 = _validate_sha256(
        raw_manifest.get("catalog_sha256"),
        "catalog_hash_invalid",
    )
    catalog_identity = {
        "algorithm_version": algorithm_version,
        "entries": identity_entries,
        "materialized_apps": True,
        "target_environments": list(manifest_environments),
    }
    if _canonical_json_hash(catalog_identity) != catalog_sha256:
        raise ManifestError("catalog_hash_mismatch")

    entries: list[CatalogEntry] = []
    seen_ids: set[str] = set()
    seen_indexes: set[int] = set()
    seen_workflows: set[Path] = set()
    seen_apps: set[Path] = set()
    for raw_entry in raw_entries:
        scenario_id = raw_entry.get("id")
        if not isinstance(scenario_id, str) or not _SAFE_IDENTIFIER.fullmatch(scenario_id):
            raise ManifestError("scenario_id_invalid")
        if scenario_id in seen_ids:
            raise ManifestError("scenario_id_duplicate")
        seen_ids.add(scenario_id)

        index = raw_entry.get("index")
        if not _is_non_negative_int(index) or index in seen_indexes:
            raise ManifestError("scenario_index_invalid")
        seen_indexes.add(index)

        name = raw_entry.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 512:
            raise ManifestError("scenario_name_invalid")

        expected_duration = raw_entry.get("expected_duration_seconds")
        if not _positive_finite(expected_duration):
            raise ManifestError("scenario_duration_invalid")
        weight_value = raw_entry.get("weight")
        if not _positive_finite(weight_value):
            raise ManifestError("scenario_weight_invalid")
        allowlist = _target_environments(
            raw_entry.get("target_environments"),
            "target_environment_allowlist_invalid",
        )
        if allowlist != manifest_environments:
            raise ManifestError("target_environments_mismatch")
        if target_environment not in allowlist:
            raise ManifestError("target_environment_not_allowed")

        workflow_path = _safe_catalog_path(
            root,
            raw_entry.get("workflow_path"),
            kind="file",
        )
        app_path = _safe_catalog_path(root, raw_entry.get("app_path"), kind="directory")
        if workflow_path in seen_workflows or app_path in seen_apps:
            raise ManifestError("catalog_path_duplicate")
        seen_workflows.add(workflow_path)
        seen_apps.add(app_path)

        package_path = app_path / "package.json"
        if _path_has_symlink_component(package_path) or not package_path.is_file():
            raise ManifestError("app_package_missing")
        _app_size, app_unsafe = _measure_without_symlinks(app_path)
        if app_unsafe:
            raise ManifestError("catalog_symlink_rejected")

        workflow_sha256 = _validate_sha256(
            raw_entry.get("workflow_sha256"),
            "workflow_hash_invalid",
        )
        app_sha256 = _validate_sha256(raw_entry.get("app_sha256"), "app_hash_invalid")
        if sha256_file(workflow_path) != workflow_sha256:
            raise ManifestError("workflow_hash_mismatch")
        if sha256_tree(app_path) != app_sha256:
            raise ManifestError("app_hash_mismatch")

        try:
            workflow = _read_json(workflow_path, "workflow_json_invalid")
        except WorkerError as error:
            raise ManifestError(error.reason) from None
        if not isinstance(workflow, dict):
            raise ManifestError("workflow_json_invalid")
        logical_action_ids, workflow_iterations = _workflow_contract(workflow)

        entries.append(
            CatalogEntry(
                id=scenario_id,
                index=index,
                name=name,
                workflow_path=workflow_path,
                app_path=app_path,
                workflow_sha256=workflow_sha256,
                app_sha256=app_sha256,
                expected_duration_seconds=float(expected_duration),
                weight=float(weight_value),
                target_environments=allowlist,
                logical_action_ids=logical_action_ids,
                logical_action_count=len(logical_action_ids),
                workflow_iterations=workflow_iterations,
            )
        )
    return tuple(entries)


def load_manifest(config: WorkerConfig) -> tuple[CatalogEntry, ...]:
    """Load the catalog selected by a worker configuration."""

    return load_catalog_entries(
        config.catalog_root,
        target_environment=config.target_environment,
        manifest_path=config.manifest_path,
    )


def _selection_random(seed: int, rotation_counter: int, purpose: str) -> random.Random:
    digest = hashlib.sha256(f"{purpose}:{seed}:{rotation_counter}".encode()).digest()
    return random.Random(int.from_bytes(digest[:16], "big"))


def _selection_unit_interval(seed: int, rotation_counter: int, purpose: str) -> float:
    digest = hashlib.sha256(f"{purpose}:{seed}:{rotation_counter}".encode()).digest()
    return int.from_bytes(digest[:6], "big") / _SHA256_UNIT_DENOMINATOR


def select_weighted_entry(
    entries: Sequence[CatalogEntry],
    checkpoint: Checkpoint,
    *,
    now: datetime,
    seed: int,
    recent_history_count: int,
) -> CatalogEntry:
    """Select deterministically by weight while avoiding recent eligible IDs."""

    if not entries:
        raise WorkerError("catalog_empty")
    now = now.astimezone(_UTC)
    eligible = [
        entry
        for entry in entries
        if checkpoint.quarantine_until.get(entry.id, datetime.min.replace(tzinfo=_UTC)) <= now
    ]
    if not eligible:
        retry_at = min(
            checkpoint.quarantine_until[entry.id]
            for entry in entries
            if entry.id in checkpoint.quarantine_until
        )
        raise NoEligibleScenarioError(retry_at)

    eligible_ids = {entry.id for entry in eligible}
    recent = [scenario_id for scenario_id in checkpoint.recent_ids if scenario_id in eligible_ids]
    exclusion_count = min(
        max(1, recent_history_count) if len(eligible) > 1 else 0,
        max(0, len(eligible) - 1),
    )
    excluded = set(recent[-exclusion_count:]) if exclusion_count else set()
    candidates = [entry for entry in eligible if entry.id not in excluded]
    if not candidates:
        candidates = eligible

    try:
        total_weight = math.fsum(entry.weight for entry in candidates)
    except OverflowError:
        raise WorkerError("scenario_weights_invalid") from None
    if not math.isfinite(total_weight) or total_weight <= 0.0:
        raise WorkerError("scenario_weights_invalid")
    target = _selection_unit_interval(seed, checkpoint.rotation_counter, "selection") * total_weight
    cumulative = 0.0
    for entry in candidates:
        cumulative += entry.weight
        if target < cumulative:
            return entry
    return candidates[-1]


def _path_contains_symlink(root: Path, path: Path) -> bool:
    try:
        relative = path.relative_to(root)
    except ValueError:
        return True
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def _validate_screenshot_image(path: Path) -> bool:
    try:
        with Image.open(path) as image:
            image.load()
            if image.width < MIN_SCREENSHOT_WIDTH or image.height < MIN_SCREENSHOT_HEIGHT:
                return False
            rgb = image.convert("RGB")
            extrema = rgb.getextrema()
            if all(high <= 4 for _low, high in extrema):
                return False
            variance = ImageStat.Stat(rgb).var
            return max(variance, default=0.0) >= MIN_SCREENSHOT_VARIANCE
    except (Image.DecompressionBombError, OSError, UnidentifiedImageError, ValueError):
        return False


def validate_session_output(
    output_directory: Path,
    *,
    expected_action_ids: Sequence[str],
) -> SessionValidation:
    """Require parseable actions, successful ground truth, and screenshot evidence."""

    if isinstance(expected_action_ids, (str, bytes)) or not expected_action_ids:
        raise SessionValidationError("expected_action_ids_invalid")
    expected_ids: set[str] = set()
    for expected_action_id in expected_action_ids:
        if (
            not isinstance(expected_action_id, str)
            or not expected_action_id
            or expected_action_id in expected_ids
        ):
            raise SessionValidationError("expected_action_ids_invalid")
        expected_ids.add(expected_action_id)

    output_directory = Path(output_directory)
    if output_directory.is_symlink() or not output_directory.is_dir():
        raise SessionValidationError("session_output_missing")
    logs = sorted(output_directory.glob("session_log_*.json"))
    if not logs:
        raise SessionValidationError("session_log_missing")
    session_log = logs[-1]
    if session_log.is_symlink() or not session_log.is_file():
        raise SessionValidationError("session_log_invalid")
    try:
        raw_log = _read_json(session_log, "session_log_invalid")
    except WorkerError:
        raise SessionValidationError("session_log_invalid") from None
    if not isinstance(raw_log, dict):
        raise SessionValidationError("session_log_invalid")
    events = raw_log.get("events")
    if not isinstance(events, list) or not events:
        raise SessionValidationError("session_events_missing")

    action_events = [
        event for event in events if isinstance(event, dict) and event.get("event") == "action"
    ]
    if not action_events:
        raise SessionValidationError("session_actions_missing")
    observed_ids: set[str] = set()
    for event in action_events:
        workflow_action_id = event.get("workflow_action_id")
        if not isinstance(workflow_action_id, str) or not workflow_action_id:
            raise SessionValidationError("session_action_id_missing")
        if workflow_action_id not in expected_ids:
            raise SessionValidationError("session_action_id_unknown")
        observed_ids.add(workflow_action_id)
    if observed_ids != expected_ids:
        raise SessionValidationError("session_action_id_coverage_missing")
    if any(event.get("success") is not True for event in action_events):
        raise SessionValidationError("session_action_failed")
    successful_actions = action_events
    successful_ground_truth = [
        event
        for event in successful_actions
        if isinstance(event.get("ground_truth_text"), dict) and bool(event["ground_truth_text"])
    ]
    if len(successful_ground_truth) != len(successful_actions):
        raise SessionValidationError("session_ground_truth_missing")

    stats = raw_log.get("stats")
    if isinstance(stats, dict):
        failed = stats.get("failed", 0)
        if not _is_non_negative_int(failed) or failed:
            raise SessionValidationError("session_action_failed")

    screenshots: set[Path] = set()
    invalid_screenshot = False
    output_root = output_directory.resolve(strict=True)
    for event in events:
        if not isinstance(event, dict) or event.get("event") != "screen":
            continue
        raw_screenshot = event.get("screenshot")
        if raw_screenshot is None:
            continue
        if not isinstance(raw_screenshot, str) or not raw_screenshot:
            invalid_screenshot = True
            continue
        relative = PurePosixPath(raw_screenshot)
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
            raise SessionValidationError("session_screenshot_invalid")
        screenshot = output_root.joinpath(*relative.parts)
        if _path_contains_symlink(output_root, screenshot):
            invalid_screenshot = True
            continue
        try:
            resolved = screenshot.resolve(strict=True)
        except OSError:
            invalid_screenshot = True
            continue
        if (
            not _contained(resolved, output_root)
            or not resolved.is_file()
            or resolved.stat().st_size <= 0
            or not _validate_screenshot_image(resolved)
        ):
            invalid_screenshot = True
            continue
        screenshots.add(resolved)
    if not screenshots:
        if invalid_screenshot:
            raise SessionValidationError("session_screenshot_invalid")
        raise SessionValidationError("session_screenshot_missing")

    return SessionValidation(
        session_log=session_log,
        action_count=len(observed_ids),
        successful_ground_truth_count=len(successful_ground_truth),
        screenshot_count=len(screenshots),
    )


def _usage_int(record: Mapping[str, object], name: str) -> int:
    value = record.get(name, 0)
    if not _is_non_negative_int(value):
        raise CostRollupError("llm_usage_invalid")
    assert isinstance(value, int)
    return value


def rollup_llm_usage(path: Path) -> CostRollup:
    """Parse and sum a per-call LLM usage JSONL file."""

    path = Path(path)
    if not path.exists():
        return CostRollup()
    if path.is_symlink() or not path.is_file():
        raise CostRollupError("llm_usage_path_invalid")
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            raise CostRollupError("llm_usage_invalid")
    except OSError:
        raise CostRollupError("llm_usage_read_failed") from None

    records = 0
    successful_records = 0
    prompt_tokens = 0
    output_tokens = 0
    thought_tokens = 0
    cached_tokens = 0
    total_tokens = 0
    costs: list[float] = []
    providers: set[str] = set()
    models: set[str] = set()
    try:
        with path.open("rb") as handle:
            for raw_line in handle:
                if len(raw_line) > MAX_JSONL_LINE_BYTES:
                    raise CostRollupError("llm_usage_invalid")
                if not raw_line.strip():
                    continue
                try:
                    record = json.loads(raw_line.decode("utf-8"))
                except (UnicodeError, json.JSONDecodeError):
                    raise CostRollupError("llm_usage_invalid") from None
                if not isinstance(record, dict):
                    raise CostRollupError("llm_usage_invalid")
                cost = record.get("estimated_cost_usd", 0.0)
                if not _non_negative_finite(cost):
                    raise CostRollupError("llm_usage_invalid")
                provider = record.get("provider")
                model = record.get("model")
                if provider is not None and not isinstance(provider, str):
                    raise CostRollupError("llm_usage_invalid")
                if model is not None and not isinstance(model, str):
                    raise CostRollupError("llm_usage_invalid")

                records += 1
                successful_records += int(record.get("status") == "success")
                prompt_tokens += _usage_int(record, "prompt_tokens")
                output_tokens += _usage_int(record, "output_tokens")
                thought_tokens += _usage_int(record, "thought_tokens")
                cached_tokens += _usage_int(record, "cached_tokens")
                total_tokens += _usage_int(record, "total_tokens")
                costs.append(float(cost))
                if provider:
                    providers.add(provider)
                if model:
                    models.add(model)
    except OSError:
        raise CostRollupError("llm_usage_read_failed") from None

    try:
        estimated_cost_usd = math.fsum(costs)
    except OverflowError:
        raise CostRollupError("llm_usage_invalid") from None
    if not math.isfinite(estimated_cost_usd):
        raise CostRollupError("llm_usage_invalid")
    return CostRollup(
        records=records,
        successful_records=successful_records,
        prompt_tokens=prompt_tokens,
        output_tokens=output_tokens,
        thought_tokens=thought_tokens,
        cached_tokens=cached_tokens,
        total_tokens=total_tokens,
        estimated_cost_usd=estimated_cost_usd,
        providers=tuple(sorted(providers)),
        models=tuple(sorted(models)),
    )


@dataclass(frozen=True)
class _Completion:
    reason: str
    exit_code: int | None
    deadline: datetime


class Worker:
    """Persistent Desktop supervisor and bounded scenario rotation state machine."""

    def __init__(
        self,
        config: WorkerConfig,
        *,
        dependencies: WorkerDependencies | None = None,
    ):
        self.config = config
        self.dependencies = dependencies or WorkerDependencies()
        self.output_root = config.output_root
        self.runs_root = self.output_root / "runs"
        self.lock_path = self.output_root / ".worker.lock"
        self.state_path = self.output_root / "state.jsonl"
        self.heartbeat_path = self.output_root / "heartbeat.jsonl"
        self.outcomes_path = self.output_root / "outcomes.jsonl"
        self.cost_path = self.output_root / "cost.jsonl"
        self.checkpoint_path = self.output_root / "checkpoint.json"
        self._desktop_process: ProcessHandle | None = None
        self._desktop_owned = False
        self._active_run_directory: Path | None = None
        self._last_heartbeat_monotonic: float | None = None
        self._worker_started = False

    def _now(self) -> datetime:
        value = self.dependencies.utcnow()
        if value.tzinfo is None:
            return value.replace(tzinfo=_UTC)
        return value.astimezone(_UTC)

    def _write_state(self, event: str, **data: object) -> None:
        append_jsonl(
            self.state_path,
            {
                "timestamp": _format_timestamp(self._now()),
                "event": event,
                **data,
            },
        )

    def _stop_requested(self) -> bool:
        return self.config.resolved_stop_marker.is_file()

    def _safe_poll(self, process: ProcessHandle | None) -> int | None:
        if process is None:
            return 0
        try:
            return process.poll()
        except Exception as error:
            raise WorkerError(
                "process_poll_failed",
                redact_message(error, self.dependencies.environ),
            ) from None

    def _validate_path_boundaries(self) -> None:
        path_reasons = (
            (self.config.catalog_root, "catalog_root_invalid"),
            (self.output_root, "output_root_invalid"),
            (self.config.electron_executable, "electron_executable_invalid"),
            (self.config.desktop_executable, "desktop_executable_invalid"),
        )
        for path, reason in path_reasons:
            if _path_has_symlink_component(path):
                raise WorkerError(reason)
        if self.output_root.exists() and not self.output_root.is_dir():
            raise WorkerError("output_root_invalid")
        if self.runs_root.exists() and _path_has_symlink_component(self.runs_root):
            raise WorkerError("output_root_invalid")
        for protected_path in (
            self.config.catalog_root,
            self.config.electron_executable,
            self.config.desktop_executable,
        ):
            if _paths_overlap(self.output_root, protected_path):
                raise WorkerError("output_path_overlap")

    def _validate_runtime(self) -> None:
        self._validate_path_boundaries()
        if not self.config.electron_executable.is_file():
            raise WorkerError("electron_executable_missing")
        if not self.config.desktop_executable.is_file():
            raise WorkerError("desktop_executable_missing")
        if self.config.playback_mode == "verified":
            sanitized_child_environment(self.dependencies.environ, "verified")

    def _validate_entry_symlink_safety(self, entry: CatalogEntry) -> None:
        if (
            _path_has_symlink_component(self.config.catalog_root)
            or _path_has_symlink_component(entry.workflow_path)
            or _path_has_symlink_component(entry.app_path)
            or not _contained(entry.workflow_path, self.config.catalog_root)
            or not _contained(entry.app_path, self.config.catalog_root)
        ):
            raise WorkerError("catalog_symlink_rejected")
        if not entry.workflow_path.is_file():
            raise WorkerError("workflow_path_missing")
        if not entry.app_path.is_dir():
            raise WorkerError("app_path_missing")
        package_path = entry.app_path / "package.json"
        if _path_has_symlink_component(package_path) or not package_path.is_file():
            raise WorkerError("app_package_missing")
        _app_size, app_unsafe = _measure_without_symlinks(entry.app_path)
        if app_unsafe:
            raise WorkerError("catalog_symlink_rejected")

    def _ensure_live_orchestrator_dir(self) -> Path:
        """Materialize the installed orchestrator modules for Electron playback.

        Catalog apps historically ship a baked ``orchestrator_bundle.py``. The
        worker also exposes a live bundle directory via
        ``SYNTH_ORCHESTRATOR_DIR`` so source cutovers take effect without waiting
        for a catalog rebuild (apps that honor the env var) and so bootstrap can
        refresh baked copies from the same artifact.
        """
        live_dir = self.config.catalog_root.parent / "orchestrator-live"
        if _path_has_symlink_component(live_dir.parent):
            raise WorkerError("orchestrator_live_invalid")
        live_dir.mkdir(parents=True, exist_ok=True)
        if _path_has_symlink_component(live_dir):
            raise WorkerError("orchestrator_live_invalid")
        target = live_dir / "orchestrator_bundle.py"
        try:
            bundle_orchestrator(target)
        except OSError as error:
            raise WorkerError(
                "orchestrator_bundle_failed",
                redact_message(error, self.dependencies.environ),
            ) from error
        if not target.is_file():
            raise WorkerError("orchestrator_bundle_missing")
        return live_dir

    def _verify_entry_for_launch(self, entry: CatalogEntry) -> None:
        self._validate_entry_symlink_safety(entry)
        try:
            workflow_sha256 = sha256_file(entry.workflow_path)
            app_sha256 = sha256_tree(entry.app_path)
        except OSError:
            raise WorkerError("catalog_revalidation_failed") from None
        if workflow_sha256 != entry.workflow_sha256:
            raise WorkerError("workflow_hash_mismatch")
        if app_sha256 != entry.app_sha256:
            raise WorkerError("app_hash_mismatch")
        self._validate_entry_symlink_safety(entry)

    def _run_preflight(self) -> None:
        provider = Provider.GEMINI if self.config.playback_mode == "verified" else None
        preflight_config = replace(
            self.config.preflight_config,
            disk_path=self.output_root,
            desktop_executable=self.config.desktop_executable,
            provider=provider,
            model=self.config.gemini_model if provider is Provider.GEMINI else None,
        )
        try:
            report = self.dependencies.preflight(preflight_config)
        except Exception as error:
            raise WorkerError(
                "preflight_error",
                redact_message(error, self.dependencies.environ),
            ) from None
        passed = getattr(report, "passed", None)
        if not isinstance(passed, bool):
            raise WorkerError("preflight_result_invalid")
        if not passed:
            failure_names: list[str] = []
            for failure in getattr(report, "failures", ()):
                name = getattr(failure, "name", "")
                if isinstance(name, str) and _SAFE_IDENTIFIER.fullmatch(name):
                    failure_names.append(name)
            self._write_state(
                "preflight_failed",
                failures=sorted(set(failure_names)),
            )
            detail = ",".join(sorted(set(failure_names))) or None
            raise WorkerError("preflight_failed", detail)
        self._write_state("preflight_passed")

    def _normalize_checkpoint(
        self,
        checkpoint: Checkpoint,
        entries: Sequence[CatalogEntry],
    ) -> None:
        valid_ids = {entry.id for entry in entries}
        recent_limit = max(1, self.config.recent_history_count)
        checkpoint.recent_ids = tuple(
            scenario_id for scenario_id in checkpoint.recent_ids if scenario_id in valid_ids
        )[-recent_limit:]
        checkpoint.consecutive_failures = {
            scenario_id: count
            for scenario_id, count in checkpoint.consecutive_failures.items()
            if scenario_id in valid_ids
        }
        checkpoint.quarantine_until = {
            scenario_id: deadline
            for scenario_id, deadline in checkpoint.quarantine_until.items()
            if scenario_id in valid_ids
        }

    def _record_selection(self, checkpoint: Checkpoint, entry: CatalogEntry) -> int:
        checkpoint.rotation_counter += 1
        recent_limit = max(1, self.config.recent_history_count)
        checkpoint.recent_ids = (*checkpoint.recent_ids, entry.id)[-recent_limit:]
        save_checkpoint(self.checkpoint_path, checkpoint)
        return checkpoint.rotation_counter

    def _prune_retention(self) -> None:
        self._validate_path_boundaries()
        protected = (self._active_run_directory,) if self._active_run_directory is not None else ()
        result = prune_output_retention(
            self.runs_root,
            now=self._now(),
            max_age_seconds=self.config.retention_max_age_seconds,
            max_bytes=self.config.retention_max_bytes,
            protected_paths=protected,
        )
        if result.deleted_names or result.skipped_symlinks:
            self._write_state(
                "retention_completed",
                deleted_count=len(result.deleted_names),
                deleted_bytes=result.deleted_bytes,
                remaining_bytes=result.remaining_bytes,
                skipped_symlink_count=len(result.skipped_symlinks),
            )

    def _stabilize_desktop(self, process: ProcessHandle) -> None:
        started = self.dependencies.monotonic()
        deadline_monotonic = started + self.config.desktop_startup_stability_seconds
        deadline = self._now() + timedelta(seconds=self.config.desktop_startup_stability_seconds)
        while True:
            if self._stop_requested():
                raise WorkerError("stop_requested")
            if self._safe_poll(process) is not None:
                raise WorkerError("desktop_unstable")
            now_monotonic = self.dependencies.monotonic()
            if now_monotonic >= deadline_monotonic:
                return
            self._write_heartbeat(
                phase="desktop_startup",
                process=None,
                deadline=deadline,
            )
            sleep_seconds = min(
                self.config.poll_interval_seconds,
                max(0.001, deadline_monotonic - now_monotonic),
                self._seconds_until_heartbeat(now_monotonic),
            )
            self.dependencies.sleep(sleep_seconds)

    def _ensure_desktop(self) -> ProcessHandle:
        self._validate_runtime()
        if self._desktop_process is not None and self._safe_poll(self._desktop_process) is None:
            return self._desktop_process

        existing = self.dependencies.find_desktop_process(self.config.desktop_executable)
        if existing is not None and self._safe_poll(existing) is None:
            self._desktop_process = existing
            self._desktop_owned = False
            self._write_state("desktop_reused", process_id=existing.pid, owned=False)
            return existing

        environment = sanitized_child_environment(
            self.dependencies.environ,
            "deterministic",
        )
        self._validate_runtime()
        try:
            process = self.dependencies.launch_process(
                [str(self.config.desktop_executable)],
                cwd=self.config.desktop_executable.parent,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as error:
            raise WorkerError(
                "desktop_start_failed",
                redact_message(error, self.dependencies.environ),
            ) from None
        self._desktop_process = process
        self._desktop_owned = True
        self._write_state("desktop_starting", process_id=process.pid, owned=True)
        try:
            self._stabilize_desktop(process)
        except WorkerError:
            self.dependencies.terminate_tree(
                process,
                self.config.process_termination_grace_seconds,
            )
            self._desktop_process = None
            self._desktop_owned = False
            raise
        self._write_state("desktop_started", process_id=process.pid, owned=True)
        return process

    def _completion_timeout(self, entry: CatalogEntry) -> float:
        speed_multiplier = max(1.0, 1.0 / self.config.playback_speed)
        profile_multiplier = (
            _CAREFUL_TIMEOUT_MULTIPLIER if self.config.behavior_profile == "careful" else 1.0
        )
        playback_seconds = (
            entry.expected_duration_seconds
            * entry.workflow_iterations
            * speed_multiplier
            * profile_multiplier
        )
        expected_verification_calls = 0
        if self.config.playback_mode == "verified":
            logical_action_runs = entry.logical_action_count * entry.workflow_iterations
            expected_verification_calls = math.ceil(
                logical_action_runs * self.config.verify_sample_rate
            )
        verification_seconds = expected_verification_calls * _VERIFICATION_CALL_TIMEOUT_SECONDS
        requested = (
            playback_seconds + verification_seconds
        ) * self.config.completion_timeout_multiplier + self.config.completion_grace_seconds
        return min(requested, self.config.max_completion_seconds)

    def _write_heartbeat(
        self,
        *,
        phase: str,
        rotation: int | None = None,
        entry: CatalogEntry | None = None,
        attempt: int | None = None,
        process: ProcessHandle | None = None,
        deadline: datetime | None = None,
        force: bool = False,
    ) -> None:
        now_monotonic = self.dependencies.monotonic()
        if (
            not force
            and self._last_heartbeat_monotonic is not None
            and now_monotonic - self._last_heartbeat_monotonic
            < self.config.heartbeat_interval_seconds
        ):
            return
        desktop = self._desktop_process
        desktop_alive = desktop is not None and self._safe_poll(desktop) is None
        append_jsonl(
            self.heartbeat_path,
            {
                "timestamp": _format_timestamp(self._now()),
                "phase": phase,
                "worker_process_id": os.getpid(),
                "rotation": rotation,
                "scenario_id": entry.id if entry is not None else None,
                "attempt": attempt,
                "deadline": _format_timestamp(deadline) if deadline is not None else None,
                "synth_process_id": process.pid if process is not None else None,
                "synth_alive": process is not None and self._safe_poll(process) is None,
                "desktop_process_id": desktop.pid if desktop_alive and desktop else None,
                "desktop_alive": desktop_alive,
                "desktop_owned": self._desktop_owned,
                "stop_requested": self._stop_requested(),
            },
        )
        self._last_heartbeat_monotonic = now_monotonic

    def _seconds_until_heartbeat(self, now_monotonic: float | None = None) -> float:
        if self._last_heartbeat_monotonic is None:
            return 0.001
        now_value = self.dependencies.monotonic() if now_monotonic is None else now_monotonic
        return max(
            0.001,
            self._last_heartbeat_monotonic + self.config.heartbeat_interval_seconds - now_value,
        )

    def _wait_for_process(
        self,
        process: ProcessHandle,
        *,
        rotation: int,
        entry: CatalogEntry,
        attempt: int,
        timeout_seconds: float,
    ) -> _Completion:
        started_monotonic = self.dependencies.monotonic()
        deadline_monotonic = started_monotonic + timeout_seconds
        deadline = self._now() + timedelta(seconds=timeout_seconds)
        self._write_heartbeat(
            phase="attempt_running",
            rotation=rotation,
            entry=entry,
            attempt=attempt,
            process=process,
            deadline=deadline,
            force=True,
        )
        while True:
            if self._stop_requested():
                return _Completion("stop_requested", None, deadline)
            exit_code = self._safe_poll(process)
            if exit_code is not None:
                return _Completion("process_exited", exit_code, deadline)
            if self._desktop_process is None or self._safe_poll(self._desktop_process) is not None:
                return _Completion("desktop_exited", None, deadline)

            now_monotonic = self.dependencies.monotonic()
            if now_monotonic >= deadline_monotonic:
                return _Completion("completion_timeout", None, deadline)
            self._write_heartbeat(
                phase="attempt_running",
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                process=process,
                deadline=deadline,
            )

            sleep_seconds = min(
                self.config.poll_interval_seconds,
                max(0.001, deadline_monotonic - now_monotonic),
                self._seconds_until_heartbeat(now_monotonic),
            )
            self.dependencies.sleep(sleep_seconds)

    def _build_electron_command(
        self,
        entry: CatalogEntry,
        attempt_output: Path,
    ) -> tuple[str, ...]:
        provider = "gemini" if self.config.playback_mode == "verified" else "local"
        command = [
            str(self.config.electron_executable),
            str(entry.app_path),
            "--synth-worker",
            "--auto-run",
            "--no-cleanup",
            "--playback-mode",
            self.config.playback_mode,
            "--provider",
            provider,
            "--behavior-profile",
            self.config.behavior_profile,
            "--speed",
            format(self.config.playback_speed, "g"),
            "--verify-sample-rate",
            format(self.config.verify_sample_rate, "g"),
            "--output",
            str(attempt_output),
        ]
        if self.config.playback_mode == "verified" and self.config.gemini_model:
            command.extend(["--gemini-model", self.config.gemini_model])
        return tuple(command)

    def _record_cost(
        self,
        *,
        rotation: int,
        entry: CatalogEntry,
        attempt: int,
        rollup: CostRollup | None,
        valid: bool,
    ) -> None:
        fields = rollup.to_dict() if rollup is not None else {}
        append_jsonl(
            self.cost_path,
            {
                "timestamp": _format_timestamp(self._now()),
                "rotation": rotation,
                "scenario_id": entry.id,
                "attempt": attempt,
                "valid": valid,
                **fields,
            },
        )

    def _rollup_and_record_cost(
        self,
        *,
        rotation: int,
        entry: CatalogEntry,
        attempt: int,
        usage_path: Path,
    ) -> CostRollup | None:
        try:
            rollup = rollup_llm_usage(usage_path)
        except CostRollupError:
            self._record_cost(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                rollup=None,
                valid=False,
            )
            return None
        self._record_cost(
            rotation=rotation,
            entry=entry,
            attempt=attempt,
            rollup=rollup,
            valid=True,
        )
        return rollup

    def _make_outcome(
        self,
        *,
        rotation: int,
        entry: CatalogEntry,
        attempt: int,
        status: OutcomeStatus,
        reason: str,
        started_at: datetime,
        started_monotonic: float,
        exit_code: int | None = None,
        validation: SessionValidation | None = None,
        cost: CostRollup | None = None,
        detail: str | None = None,
    ) -> Outcome:
        ended_at = self._now()
        outcome = Outcome(
            rotation=rotation,
            scenario_id=entry.id,
            attempt=attempt,
            status=status,
            reason=reason,
            started_at=started_at,
            ended_at=ended_at,
            duration_seconds=max(0.0, self.dependencies.monotonic() - started_monotonic),
            process_exit_code=exit_code,
            session_log=validation.session_log.name if validation else None,
            action_count=validation.action_count if validation else 0,
            screenshot_count=validation.screenshot_count if validation else 0,
            estimated_cost_usd=cost.estimated_cost_usd if cost else None,
            detail=detail,
        )
        append_jsonl(self.outcomes_path, outcome.to_dict())
        self._write_state(
            "attempt_completed",
            rotation=rotation,
            scenario_id=entry.id,
            attempt=attempt,
            status=status.value,
            reason=reason,
        )
        return outcome

    def _run_attempt(
        self,
        entry: CatalogEntry,
        *,
        rotation: int,
        attempt: int,
    ) -> Outcome:
        started_at = self._now()
        started_monotonic = self.dependencies.monotonic()
        run_directory = self.runs_root / f"{rotation:06d}-{entry.id}" / f"attempt-{attempt:03d}"
        attempt_output = run_directory / "synth-output"
        attempt_output.mkdir(parents=True, exist_ok=False)
        stdout_path = run_directory / "electron.stdout.log"
        stderr_path = run_directory / "electron.stderr.log"
        usage_path = attempt_output / "llm-usage.jsonl"
        process: ProcessHandle | None = None
        completion: _Completion | None = None

        self._write_state(
            "attempt_started",
            rotation=rotation,
            scenario_id=entry.id,
            attempt=attempt,
        )
        try:
            self._verify_entry_for_launch(entry)
            self._ensure_desktop()
            environment = sanitized_child_environment(
                self.dependencies.environ,
                self.config.playback_mode,
            )
            environment["SYNTH_PYTHON_EXECUTABLE"] = sys.executable
            environment["SYNTH_ORCHESTRATOR_DIR"] = str(
                self._ensure_live_orchestrator_dir()
            )
            command = self._build_electron_command(entry, attempt_output)
            if "--loop" in command:
                raise WorkerError("loop_argument_forbidden")
            try:
                with stdout_path.open("ab", buffering=0) as stdout_handle:
                    with stderr_path.open("ab", buffering=0) as stderr_handle:
                        self._verify_entry_for_launch(entry)
                        self._validate_runtime()
                        if _path_has_symlink_component(attempt_output):
                            raise WorkerError("output_root_invalid")
                        process = self.dependencies.launch_process(
                            command,
                            cwd=entry.app_path,
                            env=environment,
                            stdout=stdout_handle,
                            stderr=stderr_handle,
                        )
                        completion = self._wait_for_process(
                            process,
                            rotation=rotation,
                            entry=entry,
                            attempt=attempt,
                            timeout_seconds=self._completion_timeout(entry),
                        )
            except WorkerError:
                raise
            except Exception as error:
                cost = self._rollup_and_record_cost(
                    rotation=rotation,
                    entry=entry,
                    attempt=attempt,
                    usage_path=usage_path,
                )
                return self._make_outcome(
                    rotation=rotation,
                    entry=entry,
                    attempt=attempt,
                    status=OutcomeStatus.FAILED,
                    reason="process_launch_failed",
                    started_at=started_at,
                    started_monotonic=started_monotonic,
                    cost=cost,
                    detail=redact_message(error, self.dependencies.environ),
                )
        except WorkerError as error:
            cost = self._rollup_and_record_cost(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                usage_path=usage_path,
            )
            return self._make_outcome(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                status=(
                    OutcomeStatus.STOPPED
                    if error.reason == "stop_requested"
                    else OutcomeStatus.FAILED
                ),
                reason=error.reason,
                started_at=started_at,
                started_monotonic=started_monotonic,
                cost=cost,
                detail=error.detail,
            )
        finally:
            if process is not None:
                self.dependencies.terminate_tree(
                    process,
                    self.config.process_termination_grace_seconds,
                )

        if completion is None:
            raise WorkerError("completion_state_invalid")

        cost = self._rollup_and_record_cost(
            rotation=rotation,
            entry=entry,
            attempt=attempt,
            usage_path=usage_path,
        )

        if completion.reason == "stop_requested":
            return self._make_outcome(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                status=OutcomeStatus.STOPPED,
                reason=completion.reason,
                started_at=started_at,
                started_monotonic=started_monotonic,
                cost=cost,
            )
        if completion.reason == "completion_timeout":
            return self._make_outcome(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                status=OutcomeStatus.TIMEOUT,
                reason=completion.reason,
                started_at=started_at,
                started_monotonic=started_monotonic,
                cost=cost,
            )
        if completion.reason != "process_exited":
            return self._make_outcome(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                status=OutcomeStatus.FAILED,
                reason=completion.reason,
                started_at=started_at,
                started_monotonic=started_monotonic,
                cost=cost,
            )
        if completion.exit_code != 0:
            return self._make_outcome(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                status=OutcomeStatus.FAILED,
                reason="process_exit_nonzero",
                started_at=started_at,
                started_monotonic=started_monotonic,
                exit_code=completion.exit_code,
                cost=cost,
            )
        if cost is None:
            return self._make_outcome(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                status=OutcomeStatus.FAILED,
                reason="llm_usage_invalid",
                started_at=started_at,
                started_monotonic=started_monotonic,
                exit_code=completion.exit_code,
            )

        try:
            validation = validate_session_output(
                attempt_output,
                expected_action_ids=entry.logical_action_ids,
            )
        except SessionValidationError as error:
            return self._make_outcome(
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                status=OutcomeStatus.FAILED,
                reason=error.reason,
                started_at=started_at,
                started_monotonic=started_monotonic,
                exit_code=completion.exit_code,
                cost=cost,
            )
        return self._make_outcome(
            rotation=rotation,
            entry=entry,
            attempt=attempt,
            status=OutcomeStatus.SUCCESS,
            reason="validated_completion",
            started_at=started_at,
            started_monotonic=started_monotonic,
            exit_code=completion.exit_code,
            validation=validation,
            cost=cost,
        )

    def _sleep_interruptibly(
        self,
        seconds: float,
        *,
        phase: str,
        rotation: int | None = None,
        entry: CatalogEntry | None = None,
        attempt: int | None = None,
        deadline: datetime | None = None,
    ) -> bool:
        end_monotonic = self.dependencies.monotonic() + max(0.0, seconds)
        effective_deadline = deadline or self._now() + timedelta(seconds=max(0.0, seconds))
        while True:
            if self._stop_requested():
                return False
            self._write_heartbeat(
                phase=phase,
                rotation=rotation,
                entry=entry,
                attempt=attempt,
                process=None,
                deadline=effective_deadline,
            )
            now_monotonic = self.dependencies.monotonic()
            if now_monotonic >= end_monotonic:
                return not self._stop_requested()
            step = min(
                self.config.poll_interval_seconds,
                max(0.001, end_monotonic - now_monotonic),
                self._seconds_until_heartbeat(now_monotonic),
            )
            self.dependencies.sleep(step)

    def _run_entry(
        self,
        entry: CatalogEntry,
        *,
        rotation: int,
    ) -> list[Outcome]:
        outcomes: list[Outcome] = []
        for attempt in range(1, self.config.max_attempts_per_scenario + 1):
            if self._stop_requested():
                break
            outcome = self._run_attempt(entry, rotation=rotation, attempt=attempt)
            outcomes.append(outcome)
            if outcome.successful or outcome.status is OutcomeStatus.STOPPED:
                break
            if attempt < self.config.max_attempts_per_scenario:
                backoff = min(
                    self.config.retry_backoff_max_seconds,
                    self.config.retry_backoff_initial_seconds * (2 ** (attempt - 1)),
                )
                self._write_state(
                    "attempt_retry_scheduled",
                    rotation=rotation,
                    scenario_id=entry.id,
                    next_attempt=attempt + 1,
                    backoff_seconds=backoff,
                )
                if not self._sleep_interruptibly(
                    backoff,
                    phase="retry_backoff",
                    rotation=rotation,
                    entry=entry,
                    attempt=attempt,
                ):
                    break
        return outcomes

    def _apply_health(
        self,
        checkpoint: Checkpoint,
        entry: CatalogEntry,
        final_outcome: Outcome | None,
    ) -> None:
        if final_outcome is None or final_outcome.status is OutcomeStatus.STOPPED:
            return
        if final_outcome.successful:
            checkpoint.consecutive_failures.pop(entry.id, None)
            checkpoint.quarantine_until.pop(entry.id, None)
            return

        failure_count = checkpoint.consecutive_failures.get(entry.id, 0) + 1
        checkpoint.consecutive_failures[entry.id] = failure_count
        if failure_count >= self.config.quarantine_after_failures:
            deadline = self._now() + timedelta(seconds=self.config.quarantine_seconds)
            checkpoint.quarantine_until[entry.id] = deadline
            self._write_state(
                "scenario_quarantined",
                scenario_id=entry.id,
                consecutive_failures=failure_count,
                quarantine_until=_format_timestamp(deadline),
            )

    def _cooldown_seconds(self, rotation: int) -> float:
        if self.config.cooldown_min_seconds == self.config.cooldown_max_seconds:
            return self.config.cooldown_min_seconds
        rng = _selection_random(self.config.random_seed, rotation, "cooldown")
        return rng.uniform(
            self.config.cooldown_min_seconds,
            self.config.cooldown_max_seconds,
        )

    def _stop_stale_processes(self) -> None:
        self._validate_runtime()
        try:
            stopped = self.dependencies.stop_stale_processes(
                self.config.electron_executable,
                self.config.catalog_root,
                self.config.process_termination_grace_seconds,
            )
        except Exception:
            raise WorkerError("stale_process_cleanup_failed") from None
        if not _is_non_negative_int(stopped):
            raise WorkerError("stale_process_cleanup_failed")
        self._write_state("stale_processes_stopped", count=stopped)

    def run_exact(self, scenario_ids: Sequence[str]) -> list[Outcome]:
        """Run an ordered, allowlisted catalog sequence with no random selection.

        Fixture mode intentionally reuses the production worker lock, preflight,
        Desktop supervision, process validation, output validation, and teardown.
        The caller may select only IDs from the verified catalog manifest; paths,
        commands, and arbitrary Electron arguments are never accepted.
        """

        requested_ids = tuple(scenario_ids)
        if not requested_ids or len(requested_ids) > 200:
            raise ValueError("scenario_ids must contain between 1 and 200 entries")
        if any(
            not isinstance(scenario_id, str)
            or not _SAFE_IDENTIFIER.fullmatch(scenario_id)
            for scenario_id in requested_ids
        ):
            raise ValueError("scenario_ids must contain only safe identifiers")

        self._validate_path_boundaries()
        self.output_root.mkdir(parents=True, exist_ok=True)
        self._validate_path_boundaries()
        instance_lock = self.dependencies.acquire_instance_lock(self.lock_path)
        outcomes: list[Outcome] = []

        try:
            self.runs_root.mkdir(parents=True, exist_ok=True)
            self._worker_started = True
            self._write_state(
                "fixture_worker_started",
                target_environment=self.config.target_environment,
                requested_count=len(requested_ids),
            )
            if self._stop_requested():
                self._write_state("fixture_stop_marker_observed")
                return outcomes
            self._validate_runtime()
            self._prune_retention()
            self._run_preflight()
            entries = load_manifest(self.config)
            by_id = {entry.id: entry for entry in entries}
            unknown = sorted(set(requested_ids) - set(by_id))
            if unknown:
                self._write_state(
                    "fixture_selection_rejected",
                    reason="scenario_id_unknown",
                    unknown_ids=unknown,
                )
                raise WorkerError("scenario_id_unknown")
            checkpoint = load_checkpoint(self.checkpoint_path)
            self._normalize_checkpoint(checkpoint, entries)
            self._write_state(
                "catalog_loaded",
                catalog_count=len(entries),
                target_environment=self.config.target_environment,
                selection_mode="exact",
            )
            self._stop_stale_processes()

            for position, scenario_id in enumerate(requested_ids, start=1):
                if self._stop_requested():
                    self._write_state("fixture_stop_marker_observed")
                    break
                entry = by_id[scenario_id]
                checkpoint.rotation_counter += 1
                rotation = checkpoint.rotation_counter
                save_checkpoint(self.checkpoint_path, checkpoint)
                self._write_state(
                    "fixture_selected",
                    rotation=rotation,
                    scenario_id=entry.id,
                    fixture_position=position,
                    fixture_count=len(requested_ids),
                )
                self._active_run_directory = self.runs_root / f"{rotation:06d}-{entry.id}"
                try:
                    attempt_outcomes = self._run_entry(entry, rotation=rotation)
                finally:
                    self._active_run_directory = None
                outcomes.extend(attempt_outcomes)
                final_outcome = attempt_outcomes[-1] if attempt_outcomes else None
                self._prune_retention()
                if final_outcome is None or not final_outcome.successful:
                    self._write_state(
                        "fixture_sequence_stopped",
                        rotation=rotation,
                        scenario_id=entry.id,
                        reason=(
                            final_outcome.reason
                            if final_outcome is not None
                            else "attempt_missing"
                        ),
                    )
                    break
        except WorkerError as error:
            self._write_state("fatal_error", reason=error.reason, detail=error.detail)
            raise
        except Exception as error:
            detail = redact_message(error, self.dependencies.environ)
            self._write_state("fatal_error", reason="internal_error", detail=detail)
            raise WorkerError("internal_error", detail) from None
        finally:
            try:
                if self._worker_started:
                    self._write_state(
                        "fixture_worker_stopped",
                        stop_marker_present=self._stop_requested(),
                    )
            finally:
                instance_lock.release()
        return outcomes

    def run_record_only(
        self,
        captures: Sequence[tuple[str, float]],
    ) -> list[Outcome]:
        """Hold verified capture windows without inventing Synth actions."""

        requested = tuple(captures)
        if not requested or len(requested) > 40:
            raise ValueError("captures must contain between 1 and 40 entries")
        for scenario_id, duration in requested:
            if (
                not isinstance(scenario_id, str)
                or not _SAFE_IDENTIFIER.fullmatch(scenario_id)
                or not _positive_finite(duration)
                or float(duration) > 1800.0
            ):
                raise ValueError("record-only capture is invalid")

        self._validate_path_boundaries()
        self.output_root.mkdir(parents=True, exist_ok=True)
        instance_lock = self.dependencies.acquire_instance_lock(self.lock_path)
        outcomes: list[Outcome] = []
        try:
            self.runs_root.mkdir(parents=True, exist_ok=True)
            self._worker_started = True
            self._write_state(
                "record_only_worker_started",
                target_environment=self.config.target_environment,
                requested_count=len(requested),
            )
            self._validate_runtime()
            self._run_preflight()
            self._ensure_desktop()
            checkpoint = load_checkpoint(self.checkpoint_path)
            for position, (scenario_id, duration) in enumerate(requested, start=1):
                if self._stop_requested():
                    self._write_state("fixture_stop_marker_observed")
                    break
                checkpoint.rotation_counter += 1
                rotation = checkpoint.rotation_counter
                save_checkpoint(self.checkpoint_path, checkpoint)
                run_directory = self.runs_root / f"{rotation:06d}-{scenario_id}" / "attempt-001"
                capture_output = run_directory / "synth-output"
                capture_output.mkdir(parents=True, exist_ok=False)
                started_at = self._now()
                started_monotonic = self.dependencies.monotonic()
                self._write_state(
                    "record_only_capture_started",
                    rotation=rotation,
                    scenario_id=scenario_id,
                    fixture_position=position,
                    fixture_count=len(requested),
                    duration_seconds=float(duration),
                )
                completed = self._sleep_interruptibly(
                    float(duration),
                    phase="record_only_capture",
                    rotation=rotation,
                )
                ended_at = self._now()
                elapsed_seconds = max(
                    0.0,
                    self.dependencies.monotonic() - started_monotonic,
                )
                marker = {
                    "format": "innervision-synth-record-only/v1",
                    "scenario_id": scenario_id,
                    "started_at": _format_timestamp(started_at),
                    "ended_at": _format_timestamp(ended_at),
                    "duration_seconds": elapsed_seconds,
                    "expected_action_count": 0,
                    "desktop_process_id": (
                        self._desktop_process.pid if self._desktop_process else None
                    ),
                }
                atomic_write_json(capture_output / "capture_window.json", marker)
                outcome = Outcome(
                    rotation=rotation,
                    scenario_id=scenario_id,
                    attempt=1,
                    status=(OutcomeStatus.SUCCESS if completed else OutcomeStatus.STOPPED),
                    reason=("record_only_completed" if completed else "stop_requested"),
                    started_at=started_at,
                    ended_at=ended_at,
                    duration_seconds=elapsed_seconds,
                    process_exit_code=0 if completed else None,
                    session_log=None,
                    action_count=0,
                    screenshot_count=0,
                    estimated_cost_usd=0.0,
                )
                append_jsonl(self.outcomes_path, outcome.to_dict())
                outcomes.append(outcome)
                self._write_state(
                    "record_only_capture_completed",
                    rotation=rotation,
                    scenario_id=scenario_id,
                    status=outcome.status.value,
                )
                if not completed:
                    break
        except WorkerError as error:
            self._write_state("fatal_error", reason=error.reason, detail=error.detail)
            raise
        except Exception as error:
            detail = redact_message(error, self.dependencies.environ)
            self._write_state("fatal_error", reason="internal_error", detail=detail)
            raise WorkerError("internal_error", detail) from None
        finally:
            try:
                if self._worker_started:
                    self._write_state(
                        "record_only_worker_stopped",
                        stop_marker_present=self._stop_requested(),
                    )
            finally:
                instance_lock.release()
        return outcomes

    def run(self, *, max_rotations: int | None = None) -> list[Outcome]:
        """Run until STOP, the configured rotation limit, or a controlled fatal error."""

        limit = self.config.max_rotations if max_rotations is None else max_rotations
        if limit is not None and limit < 0:
            raise ValueError("max_rotations must be non-negative")
        self._validate_path_boundaries()
        self.output_root.mkdir(parents=True, exist_ok=True)
        self._validate_path_boundaries()
        instance_lock = self.dependencies.acquire_instance_lock(self.lock_path)
        outcomes: list[Outcome] = []
        rotations_this_run = 0

        try:
            self.runs_root.mkdir(parents=True, exist_ok=True)
            self._worker_started = True
            self._write_state("worker_started", target_environment=self.config.target_environment)
            if self._stop_requested():
                self._write_state("stop_marker_observed")
                return outcomes
            self._validate_runtime()
            self._prune_retention()
            self._run_preflight()
            entries = load_manifest(self.config)
            checkpoint = load_checkpoint(self.checkpoint_path)
            self._normalize_checkpoint(checkpoint, entries)
            save_checkpoint(self.checkpoint_path, checkpoint)
            self._write_state(
                "catalog_loaded",
                catalog_count=len(entries),
                target_environment=self.config.target_environment,
            )
            self._stop_stale_processes()

            while limit is None or rotations_this_run < limit:
                if self._stop_requested():
                    self._write_state("stop_marker_observed")
                    break
                try:
                    entry = select_weighted_entry(
                        entries,
                        checkpoint,
                        now=self._now(),
                        seed=self.config.random_seed,
                        recent_history_count=self.config.recent_history_count,
                    )
                except NoEligibleScenarioError as error:
                    wait_seconds = max(0.0, (error.retry_at - self._now()).total_seconds())
                    self._write_state(
                        "all_scenarios_quarantined",
                        retry_at=_format_timestamp(error.retry_at),
                    )
                    if not self._sleep_interruptibly(
                        wait_seconds,
                        phase="all_scenarios_quarantined",
                        deadline=error.retry_at,
                    ):
                        self._write_state("stop_marker_observed")
                        break
                    continue

                rotation = self._record_selection(checkpoint, entry)
                rotations_this_run += 1
                self._write_state(
                    "rotation_selected",
                    rotation=rotation,
                    scenario_id=entry.id,
                    expected_duration_seconds=entry.expected_duration_seconds,
                    weight=entry.weight,
                )
                self._active_run_directory = self.runs_root / f"{rotation:06d}-{entry.id}"
                try:
                    attempt_outcomes = self._run_entry(entry, rotation=rotation)
                finally:
                    self._active_run_directory = None
                outcomes.extend(attempt_outcomes)
                final_outcome = attempt_outcomes[-1] if attempt_outcomes else None
                if not self._stop_requested():
                    self._apply_health(checkpoint, entry, final_outcome)
                save_checkpoint(self.checkpoint_path, checkpoint)
                self._prune_retention()

                if self._stop_requested() or (
                    final_outcome is not None and final_outcome.status is OutcomeStatus.STOPPED
                ):
                    self._write_state("stop_marker_observed")
                    break
                if limit is not None and rotations_this_run >= limit:
                    break
                cooldown = self._cooldown_seconds(rotation)
                self._write_state(
                    "cooldown_started",
                    rotation=rotation,
                    cooldown_seconds=cooldown,
                )
                if not self._sleep_interruptibly(
                    cooldown,
                    phase="cooldown",
                    rotation=rotation,
                    entry=entry,
                ):
                    self._write_state("stop_marker_observed")
                    break
        except WorkerError as error:
            self._write_state(
                "fatal_error",
                reason=error.reason,
                detail=error.detail,
            )
            raise
        except Exception as error:
            detail = redact_message(error, self.dependencies.environ)
            self._write_state(
                "fatal_error",
                reason="internal_error",
                detail=detail,
            )
            raise WorkerError("internal_error", detail) from None
        finally:
            try:
                if self._worker_started:
                    self._write_state(
                        "worker_stopped",
                        stop_marker_present=self._stop_requested(),
                    )
            finally:
                instance_lock.release()
        return outcomes


__all__ = [
    "AttachedProcessHandle",
    "CatalogEntry",
    "Checkpoint",
    "CheckpointError",
    "CostRollup",
    "CostRollupError",
    "FileInstanceLock",
    "ManifestError",
    "Outcome",
    "OutcomeStatus",
    "RetentionResult",
    "SessionValidation",
    "SessionValidationError",
    "StaleProcessCleaner",
    "Worker",
    "WorkerConfig",
    "WorkerDependencies",
    "WorkerError",
    "append_jsonl",
    "atomic_write_json",
    "find_existing_desktop_process",
    "load_catalog_entries",
    "prune_output_retention",
    "load_checkpoint",
    "load_manifest",
    "redact_message",
    "rollup_llm_usage",
    "sanitized_child_environment",
    "save_checkpoint",
    "select_weighted_entry",
    "stale_worker_process_matches",
    "stop_stale_worker_processes",
    "terminate_process_tree",
    "validate_session_output",
]
