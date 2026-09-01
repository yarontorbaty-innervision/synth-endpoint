"""Focused tests for the fail-closed self-healing worker core."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, BinaryIO, cast

import pytest
from PIL import Image, ImageDraw

from analyzer import worker as worker_module
from analyzer.preflight import PreflightConfig, Provider
from analyzer.variation_catalog import (
    ALGORITHM_VERSION,
    CATALOG_FORMAT,
    generate_variation_catalog,
    sha256_file,
    sha256_tree,
)
from analyzer.worker import (
    AttachedProcessHandle,
    CatalogEntry,
    Checkpoint,
    FileInstanceLock,
    ManifestError,
    OutcomeStatus,
    ProcessHandle,
    SessionValidationError,
    Worker,
    WorkerConfig,
    WorkerDependencies,
    WorkerError,
    find_existing_desktop_process,
    load_catalog_entries,
    load_checkpoint,
    prune_output_retention,
    redact_message,
    rollup_llm_usage,
    sanitized_child_environment,
    save_checkpoint,
    select_weighted_entry,
    stale_worker_process_matches,
    stop_stale_worker_processes,
    terminate_process_tree,
    validate_session_output,
)

UTC = timezone.utc  # noqa: UP017 - local test runner uses Python 3.9


def _catalog_hash(
    entries: Sequence[Mapping[str, object]],
    target_environments: Sequence[str] = ("stage",),
) -> str:
    identity = {
        "algorithm_version": ALGORITHM_VERSION,
        "entries": [
            {
                "app_sha256": entry["app_sha256"],
                "expected_duration_seconds": entry["expected_duration_seconds"],
                "id": entry["id"],
                "target_environments": entry["target_environments"],
                "weight": entry["weight"],
                "workflow_sha256": entry["workflow_sha256"],
            }
            for entry in entries
        ],
        "materialized_apps": True,
        "target_environments": list(target_environments),
    }
    payload = json.dumps(
        identity,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _build_catalog(
    tmp_path: Path,
    *,
    count: int = 2,
    weights: Sequence[float] | None = None,
    expected_duration_seconds: float = 2.0,
    workflow_iterations: int = 1,
) -> Path:
    root = tmp_path / "catalog"
    workflows = root / "workflows"
    apps = root / "apps"
    workflows.mkdir(parents=True)
    apps.mkdir()
    entries: list[dict[str, object]] = []
    for index in range(count):
        scenario_id = f"scenario-{index + 1}"
        workflow_path = workflows / f"{scenario_id}.json"
        workflow_path.write_text(
            json.dumps(
                {
                    "id": scenario_id,
                    "name": scenario_id,
                    "iterations": workflow_iterations,
                    "screens": [{"id": "screen", "elements": []}],
                    "actions": [
                        {
                            "id": "wait",
                            "type": "wait",
                            "screen_id": "screen",
                            "duration": 250,
                        }
                    ],
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        app_path = apps / scenario_id
        app_path.mkdir()
        (app_path / "package.json").write_text(
            json.dumps({"main": "src/main/index.js"}),
            encoding="utf-8",
        )
        (app_path / "main.js").write_text(f"// {scenario_id}\n", encoding="utf-8")
        entries.append(
            {
                "id": scenario_id,
                "index": index,
                "name": f"Scenario {index + 1}",
                "workflow_path": workflow_path.relative_to(root).as_posix(),
                "workflow_sha256": sha256_file(workflow_path),
                "app_path": app_path.relative_to(root).as_posix(),
                "app_sha256": sha256_tree(app_path),
                "expected_duration_seconds": expected_duration_seconds,
                "weight": weights[index] if weights else 1.0,
                "target_environments": ["stage"],
            }
        )
    manifest = {
        "algorithm_version": ALGORITHM_VERSION,
        "catalog_format": CATALOG_FORMAT,
        "catalog_sha256": _catalog_hash(entries),
        "count": count,
        "entries": entries,
        "materialized_apps": True,
        "target_environments": ["stage"],
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return root


def _read_manifest(root: Path) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads((root / "manifest.json").read_text(encoding="utf-8")),
    )


def _write_manifest(root: Path, manifest: Mapping[str, object]) -> None:
    (root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _write_valid_session(
    output: Path,
    *,
    include_usage: bool = False,
    success: bool = True,
    ground_truth: dict | None = None,
    screenshot: bool = True,
    workflow_action_ids: Sequence[str] = ("wait",),
) -> None:
    output.mkdir(parents=True, exist_ok=True)
    screenshot_name = "screen.png"
    if screenshot:
        image = Image.new("RGB", (160, 120), color=(10, 20, 30))
        drawing = ImageDraw.Draw(image)
        drawing.rectangle((20, 20, 140, 100), fill=(230, 220, 210))
        image.save(output / screenshot_name)
    events: list[dict[str, object]] = [
        {
            "timestamp": "2026-08-07T00:00:00Z",
            "event": "screen",
            "screen_id": "screen",
            "screenshot": screenshot_name if screenshot else None,
        },
    ]
    events.extend(
        {
            "timestamp": "2026-08-07T00:00:01Z",
            "event": "action",
            "action_type": "click",
            "workflow_action_id": workflow_action_id,
            "success": success,
            "ground_truth_text": (
                {"screen": "screen", "lines": ["complete"], "elements": []}
                if ground_truth is None
                else ground_truth
            ),
        }
        for workflow_action_id in workflow_action_ids
    )
    (output / "session_log_20260807_000000.json").write_text(
        json.dumps({"events": events, "stats": {"failed": int(not success)}}),
        encoding="utf-8",
    )
    if include_usage:
        (output / "llm-usage.jsonl").write_text(
            json.dumps(
                {
                    "provider": "gemini",
                    "model": "gemini-3.5-flash-lite",
                    "status": "success",
                    "prompt_tokens": 100,
                    "output_tokens": 20,
                    "thought_tokens": 5,
                    "cached_tokens": 10,
                    "total_tokens": 125,
                    "estimated_cost_usd": 0.0000925,
                }
            )
            + "\n",
            encoding="utf-8",
        )


class FakeClock:
    def __init__(self) -> None:
        self.wall = datetime(2026, 8, 7, tzinfo=UTC)
        self.monotonic_value = 0.0
        self.sleeps: list[float] = []
        self.on_sleep: Callable[[], None] | None = None

    def now(self) -> datetime:
        return self.wall

    def monotonic(self) -> float:
        return self.monotonic_value

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.monotonic_value += seconds
        self.wall += timedelta(seconds=seconds)
        if self.on_sleep:
            self.on_sleep()


class FakeProcess:
    _next_pid = 4100

    def __init__(self, exit_code: int | None) -> None:
        FakeProcess._next_pid += 1
        self.pid = FakeProcess._next_pid
        self.exit_code = exit_code
        self.wait_timeouts: list[float | None] = []
        self.kill_count = 0
        self.terminate_count = 0

    def poll(self) -> int | None:
        return self.exit_code

    def wait(self, timeout: float | None = None) -> int:
        self.wait_timeouts.append(timeout)
        if self.exit_code is None:
            raise subprocess.TimeoutExpired(str(self.pid), timeout or 0.0)
        return self.exit_code

    def terminate(self) -> None:
        self.terminate_count += 1
        self.exit_code = -signal.SIGTERM

    def kill(self) -> None:
        self.kill_count += 1
        self.exit_code = -signal.SIGKILL


class TimedProcess(FakeProcess):
    def __init__(self, clock: FakeClock, exits_at: float) -> None:
        super().__init__(None)
        self.clock = clock
        self.exits_at = exits_at

    def poll(self) -> int | None:
        return 7 if self.clock.monotonic_value >= self.exits_at else None


class FakeLauncher:
    def __init__(
        self,
        desktop_executable: Path,
        behaviors: Sequence[str],
        *,
        include_usage: bool = False,
        secret: str = "top-secret",
        desktop_process: FakeProcess | None = None,
        on_desktop_launch: Callable[[], None] | None = None,
        on_electron_launch: Callable[[], None] | None = None,
    ) -> None:
        self.desktop_executable = desktop_executable
        self.behaviors = list(behaviors)
        self.include_usage = include_usage
        self.secret = secret
        self.desktop_process = desktop_process
        self.on_desktop_launch = on_desktop_launch
        self.on_electron_launch = on_electron_launch
        self.commands: list[tuple[str, ...]] = []
        self.environments: list[dict[str, str]] = []
        self.desktop_launches = 0
        self.electron_launches = 0

    def __call__(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        stdout: int | BinaryIO,
        stderr: int | BinaryIO,
    ) -> FakeProcess:
        del cwd, stdout, stderr
        normalized = tuple(command)
        self.commands.append(normalized)
        self.environments.append(dict(env))
        if normalized[0] == str(self.desktop_executable):
            self.desktop_launches += 1
            if self.on_desktop_launch:
                self.on_desktop_launch()
            return self.desktop_process or FakeProcess(None)

        self.electron_launches += 1
        if self.on_electron_launch:
            self.on_electron_launch()
        behavior = self.behaviors.pop(0)
        if behavior == "raise-secret":
            raise RuntimeError(
                f"GEMINI_API_KEY={self.secret} Bearer {self.secret} "
                "https://private.example.invalid/path"
            )
        output = Path(normalized[normalized.index("--output") + 1])
        if behavior == "success":
            _write_valid_session(output, include_usage=self.include_usage)
            return FakeProcess(0)
        if behavior == "invalid-session":
            output.mkdir(parents=True, exist_ok=True)
            return FakeProcess(0)
        if behavior == "nonzero":
            output.mkdir(parents=True, exist_ok=True)
            return FakeProcess(9)
        if behavior == "timeout":
            output.mkdir(parents=True, exist_ok=True)
            return FakeProcess(None)
        raise AssertionError(f"unsupported fake behavior: {behavior}")


def _worker_config(
    tmp_path: Path,
    catalog_root: Path,
    **overrides: object,
) -> WorkerConfig:
    electron = tmp_path / "electron"
    desktop = tmp_path / "Innervision Desktop"
    electron.write_text("fake electron", encoding="utf-8")
    desktop.write_text("fake desktop", encoding="utf-8")
    values: dict[str, object] = {
        "catalog_root": catalog_root,
        "output_root": tmp_path / "worker-output",
        "electron_executable": electron,
        "desktop_executable": desktop,
        "target_environment": "stage",
        "preflight_config": PreflightConfig(),
        "random_seed": 17,
        "recent_history_count": 2,
        "max_attempts_per_scenario": 1,
        "retry_backoff_initial_seconds": 0.0,
        "retry_backoff_max_seconds": 1.0,
        "quarantine_after_failures": 2,
        "quarantine_seconds": 5.0,
        "completion_timeout_multiplier": 1.0,
        "completion_grace_seconds": 0.0,
        "max_completion_seconds": 10.0,
        "poll_interval_seconds": 0.25,
        "heartbeat_interval_seconds": 0.5,
        "cooldown_min_seconds": 0.0,
        "cooldown_max_seconds": 0.0,
        "process_termination_grace_seconds": 0.1,
        "desktop_startup_stability_seconds": 0.0,
    }
    values.update(overrides)
    return WorkerConfig(**values)  # type: ignore[arg-type]


def _dependencies(
    clock: FakeClock,
    launcher: FakeLauncher,
    terminations: list[int],
    *,
    environ: Mapping[str, str] | None = None,
    preflight: Callable[[PreflightConfig], object] | None = None,
    find_desktop_process: Callable[[Path], ProcessHandle | None] | None = None,
    stop_stale_processes: Callable[[Path, Path, float], int] | None = None,
) -> WorkerDependencies:
    desktop_finder: Callable[[Path], ProcessHandle | None] = (
        find_desktop_process if find_desktop_process is not None else lambda _path: None
    )
    return WorkerDependencies(
        preflight=preflight or (lambda _config: SimpleNamespace(passed=True, failures=())),
        launch_process=launcher,
        terminate_tree=lambda process, _grace: terminations.append(process.pid),
        stop_stale_processes=stop_stale_processes or (lambda _electron, _catalog, _grace: 0),
        find_desktop_process=desktop_finder,
        utcnow=clock.now,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        environ=environ or {"PATH": "/usr/bin"},
    )


def _jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _assert_idle_heartbeat_continuity(
    path: Path,
    *,
    phase: str,
    maximum_gap_seconds: float,
) -> None:
    records = _jsonl(path)
    assert any(record["phase"] == phase for record in records)
    timestamps = [
        datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00")) for record in records
    ]
    gaps = [
        (current - previous).total_seconds()
        for previous, current in zip(timestamps, timestamps[1:])
    ]
    assert not gaps or max(gaps) <= maximum_gap_seconds + 1e-9


def _entry(
    scenario_id: str,
    weight: float,
    *,
    logical_action_count: int = 1,
    workflow_iterations: int = 1,
    expected_duration_seconds: float = 1.0,
) -> CatalogEntry:
    logical_action_ids = tuple(f"action-{index + 1}" for index in range(logical_action_count))
    return CatalogEntry(
        id=scenario_id,
        index=int(scenario_id.rsplit("-", 1)[-1]),
        name=scenario_id,
        workflow_path=Path(f"{scenario_id}.json"),
        app_path=Path(scenario_id),
        workflow_sha256="0" * 64,
        app_sha256="1" * 64,
        expected_duration_seconds=expected_duration_seconds,
        weight=weight,
        target_environments=("stage",),
        logical_action_ids=logical_action_ids,
        logical_action_count=logical_action_count,
        workflow_iterations=workflow_iterations,
    )


def test_manifest_loads_verified_typed_entries(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=2, weights=[1.0, 3.0])

    entries = load_catalog_entries(root, target_environment="stage")

    assert all(isinstance(entry, CatalogEntry) for entry in entries)
    assert [entry.weight for entry in entries] == [1.0, 3.0]
    assert all(entry.workflow_path.is_absolute() for entry in entries)
    assert all(entry.logical_action_ids == ("wait",) for entry in entries)
    assert all(entry.logical_action_count == 1 for entry in entries)
    assert all(entry.workflow_iterations == 1 for entry in entries)


def test_manifest_loader_accepts_generated_phase_zero_catalog(tmp_path: Path) -> None:
    root = tmp_path / "generated"
    generate_variation_catalog(
        root,
        count=1,
        materialize_apps=True,
        target_environments=("stage",),
        immutable_output=True,
    )
    manifest = _read_manifest(root)
    manifest["catalog_sha256"] = _catalog_hash(
        manifest["entries"],
        manifest["target_environments"],
    )
    _write_manifest(root, manifest)

    entries = load_catalog_entries(root, target_environment="stage")

    assert len(entries) == 1
    assert entries[0].expected_duration_seconds > 0
    assert entries[0].target_environments == ("stage",)
    assert entries[0].logical_action_count == len(entries[0].logical_action_ids)
    assert entries[0].workflow_iterations == 1


def test_manifest_identity_binds_top_level_target_environments(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path)
    manifest = _read_manifest(root)
    manifest["target_environments"] = ["stage", "prod"]
    for entry in manifest["entries"]:
        entry["target_environments"] = ["stage", "prod"]
    _write_manifest(root, manifest)

    with pytest.raises(ManifestError, match="catalog_hash_mismatch"):
        load_catalog_entries(root, target_environment="stage")


def test_manifest_requires_entry_environments_to_match_catalog_policy(
    tmp_path: Path,
) -> None:
    root = _build_catalog(tmp_path)
    manifest = _read_manifest(root)
    manifest["target_environments"] = ["stage", "prod"]
    manifest["catalog_sha256"] = _catalog_hash(
        manifest["entries"],
        manifest["target_environments"],
    )
    _write_manifest(root, manifest)

    with pytest.raises(ManifestError, match="target_environments_mismatch"):
        load_catalog_entries(root, target_environment="stage")


@pytest.mark.parametrize(
    ("canonical_field", "alias_field"),
    [
        ("weight", "scenario_weight"),
        ("target_environments", "target_environment_allowlist"),
    ],
)
def test_manifest_rejects_algorithm_v3_field_aliases(
    tmp_path: Path,
    canonical_field: str,
    alias_field: str,
) -> None:
    root = _build_catalog(tmp_path)
    manifest = _read_manifest(root)
    entry = manifest["entries"][0]
    entry[alias_field] = entry.pop(canonical_field)
    _write_manifest(root, manifest)

    with pytest.raises(ManifestError, match="catalog_entry_field_unsupported"):
        load_catalog_entries(root, target_environment="stage")


def test_manifest_derives_action_contract_and_iterations_from_hashed_workflow(
    tmp_path: Path,
) -> None:
    root = _build_catalog(tmp_path, count=1, workflow_iterations=3)

    entry = load_catalog_entries(root, target_environment="stage")[0]

    assert entry.logical_action_ids == ("wait",)
    assert entry.logical_action_count == 1
    assert entry.workflow_iterations == 3


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        ("invalid_iterations", "workflow_iterations_invalid"),
        ("duplicate_action_id", "workflow_action_id_duplicate"),
    ],
)
def test_manifest_rejects_invalid_hashed_workflow_contract(
    tmp_path: Path,
    mutation: str,
    reason: str,
) -> None:
    root = _build_catalog(tmp_path, count=1)
    manifest = _read_manifest(root)
    entry = manifest["entries"][0]
    workflow_path = root / entry["workflow_path"]
    workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
    if mutation == "invalid_iterations":
        workflow["iterations"] = 0
    else:
        workflow["actions"].append(dict(workflow["actions"][0]))
    workflow_path.write_text(json.dumps(workflow, sort_keys=True), encoding="utf-8")
    entry["workflow_sha256"] = sha256_file(workflow_path)
    manifest["catalog_sha256"] = _catalog_hash(
        manifest["entries"],
        manifest["target_environments"],
    )
    _write_manifest(root, manifest)

    with pytest.raises(ManifestError, match=reason):
        load_catalog_entries(root, target_environment="stage")


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("catalog_format", "unsupported/v1", "catalog_format_unsupported"),
        ("algorithm_version", "4", "catalog_algorithm_version_unsupported"),
        (
            "target_environments",
            None,
            "catalog_target_environments_invalid",
        ),
        ("count", 99, "catalog_count_mismatch"),
        ("catalog_sha256", "0" * 64, "catalog_hash_mismatch"),
    ],
)
def test_manifest_fails_closed_on_header_tampering(
    tmp_path: Path,
    field: str,
    value: object,
    reason: str,
) -> None:
    root = _build_catalog(tmp_path)
    manifest = _read_manifest(root)
    manifest[field] = value
    _write_manifest(root, manifest)

    with pytest.raises(ManifestError, match=reason):
        load_catalog_entries(root, target_environment="stage")


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("expected_duration_seconds", 0, "scenario_duration_invalid"),
        ("weight", 0, "scenario_weight_invalid"),
        ("target_environments", ["prod"], "target_environments_mismatch"),
        ("workflow_path", "../outside.json", "catalog_path_invalid"),
    ],
)
def test_manifest_fails_closed_on_scenario_policy_tampering(
    tmp_path: Path,
    field: str,
    value: object,
    reason: str,
) -> None:
    root = _build_catalog(tmp_path)
    manifest = _read_manifest(root)
    manifest["entries"][0][field] = value
    manifest["catalog_sha256"] = _catalog_hash(
        manifest["entries"],
        manifest["target_environments"],
    )
    _write_manifest(root, manifest)

    with pytest.raises(ManifestError, match=reason):
        load_catalog_entries(root, target_environment="stage")


def test_manifest_hash_covers_scheduling_and_environment_policy(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path)
    manifest = _read_manifest(root)
    manifest["entries"][0]["weight"] = 99.0
    _write_manifest(root, manifest)

    with pytest.raises(ManifestError, match="catalog_hash_mismatch"):
        load_catalog_entries(root, target_environment="stage")


def test_manifest_verifies_workflow_and_app_hashes(tmp_path: Path) -> None:
    workflow_root = _build_catalog(tmp_path / "workflow")
    workflow_manifest = _read_manifest(workflow_root)
    workflow_path = workflow_root / workflow_manifest["entries"][0]["workflow_path"]
    workflow_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ManifestError, match="workflow_hash_mismatch"):
        load_catalog_entries(workflow_root, target_environment="stage")

    app_root = _build_catalog(tmp_path / "app")
    app_manifest = _read_manifest(app_root)
    app_path = app_root / app_manifest["entries"][0]["app_path"]
    (app_path / "tampered.txt").write_text("tampered", encoding="utf-8")
    with pytest.raises(ManifestError, match="app_hash_mismatch"):
        load_catalog_entries(app_root, target_environment="stage")


def test_weighted_selection_is_deterministic_fair_and_avoids_recent_ids() -> None:
    entries = (
        _entry("scenario-1", 20.0),
        _entry("scenario-2", 1.0),
        _entry("scenario-3", 1.0),
        _entry("scenario-4", 1.0),
    )

    def sequence() -> list[str]:
        checkpoint = Checkpoint()
        selected: list[str] = []
        for _ in range(1200):
            entry = select_weighted_entry(
                entries,
                checkpoint,
                now=datetime(2026, 8, 7, tzinfo=UTC),
                seed=77,
                recent_history_count=2,
            )
            assert entry.id not in selected[-2:]
            selected.append(entry.id)
            checkpoint.rotation_counter += 1
            checkpoint.recent_ids = (*checkpoint.recent_ids, entry.id)[-2:]
        return selected

    first = sequence()
    second = sequence()
    assert first == second
    counts = {entry.id: first.count(entry.id) for entry in entries}
    assert counts["scenario-1"] > max(
        counts["scenario-2"],
        counts["scenario-3"],
        counts["scenario-4"],
    )


@pytest.mark.parametrize(
    ("seed", "rotation_counter", "expected_id"),
    [
        (17, 4, "scenario-2"),
        (1, 0, "scenario-2"),
        (77, 41, "scenario-1"),
        (20260806, 299, "scenario-2"),
    ],
)
def test_weighted_selection_matches_sha256_first_48_bit_vectors(
    seed: int,
    rotation_counter: int,
    expected_id: str,
) -> None:
    entries = (
        _entry("scenario-1", 1.0),
        _entry("scenario-2", 3.0),
    )
    checkpoint = Checkpoint(rotation_counter=rotation_counter)

    selected = select_weighted_entry(
        entries,
        checkpoint,
        now=datetime(2026, 8, 7, tzinfo=UTC),
        seed=seed,
        recent_history_count=0,
    )

    assert selected.id == expected_id


def test_checkpoint_round_trip_recovers_health_and_rotation(tmp_path: Path) -> None:
    checkpoint_path = tmp_path / "checkpoint.json"
    checkpoint = Checkpoint(
        recent_ids=("scenario-2", "scenario-3"),
        rotation_counter=41,
        consecutive_failures={"scenario-2": 2},
        quarantine_until={
            "scenario-2": datetime(2026, 8, 7, 1, 2, 3, tzinfo=UTC),
        },
    )

    save_checkpoint(checkpoint_path, checkpoint)

    assert load_checkpoint(checkpoint_path) == checkpoint
    assert not list(tmp_path.glob(".checkpoint.json.*.tmp"))


def test_single_instance_lock_is_first_crash_safe_and_released(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(tmp_path, root)
    config.output_root.mkdir()
    preserved = config.output_root / "runs" / "preserved"
    preserved.mkdir(parents=True)
    (preserved / "data.bin").write_bytes(b"keep")
    old_timestamp = datetime(2020, 1, 1, tzinfo=UTC).timestamp()
    os.utime(preserved, (old_timestamp, old_timestamp))
    lock_path = config.output_root / ".worker.lock"
    held_lock = FileInstanceLock.acquire(lock_path)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, [])
    try:
        with pytest.raises(WorkerError, match="worker_already_running"):
            Worker(
                config,
                dependencies=_dependencies(clock, launcher, []),
            ).run(max_rotations=1)
    finally:
        held_lock.release()

    assert launcher.commands == []
    assert not (config.output_root / "state.jsonl").exists()
    assert preserved.exists()

    lock_path.write_bytes(b'\0{"pid":999999,"acquired_at":"stale"}')
    config.resolved_stop_marker.write_text("stop", encoding="utf-8")
    assert (
        Worker(
            config,
            dependencies=_dependencies(clock, launcher, []),
        ).run(max_rotations=1)
        == []
    )
    assert lock_path.read_bytes() == b"\0"

    reacquired = FileInstanceLock.acquire(lock_path)
    reacquired.release()


def test_worker_and_lock_reject_symlinked_output_boundaries(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(tmp_path, root)
    external_output = tmp_path / "external-output"
    external_output.mkdir()
    config.output_root.symlink_to(external_output, target_is_directory=True)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, [])

    with pytest.raises(WorkerError, match="output_root_invalid"):
        Worker(
            config,
            dependencies=_dependencies(clock, launcher, []),
        ).run(max_rotations=1)

    assert not (external_output / "state.jsonl").exists()
    assert launcher.commands == []

    lock_target = tmp_path / "lock-target"
    lock_target.write_text("do not change", encoding="utf-8")
    symlinked_lock = tmp_path / "worker.lock"
    symlinked_lock.symlink_to(lock_target)
    with pytest.raises(WorkerError, match="worker_lock_path_invalid"):
        FileInstanceLock.acquire(symlinked_lock)
    assert lock_target.read_text(encoding="utf-8") == "do not change"


def test_worker_config_resolves_runtime_paths_to_canonical_absolutes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _build_catalog(tmp_path, count=1)
    electron = tmp_path / "electron"
    desktop = tmp_path / "desktop"
    electron.write_text("electron", encoding="utf-8")
    desktop.write_text("desktop", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    config = WorkerConfig(
        catalog_root=Path("catalog"),
        output_root=Path("output"),
        electron_executable=Path("electron"),
        desktop_executable=Path("desktop"),
        target_environment="stage",
    )

    assert config.catalog_root == root
    assert config.output_root == (tmp_path / "output").resolve()
    assert config.electron_executable == electron
    assert config.desktop_executable == desktop


@pytest.mark.parametrize(
    "behavior_profile",
    ["off", "normal", "careful", "deterministic"],
)
def test_worker_config_accepts_only_supported_behavior_profiles(
    tmp_path: Path,
    behavior_profile: str,
) -> None:
    config = WorkerConfig(
        catalog_root=tmp_path / "catalog",
        output_root=tmp_path / "output",
        electron_executable=tmp_path / "electron",
        desktop_executable=tmp_path / "desktop",
        target_environment="stage",
        behavior_profile=behavior_profile,
    )

    assert config.behavior_profile == behavior_profile


@pytest.mark.parametrize("behavior_profile", ["", "fast", "NORMAL", None])
def test_worker_config_rejects_unknown_behavior_profiles(
    tmp_path: Path,
    behavior_profile: object,
) -> None:
    with pytest.raises(ValueError, match="off, normal, careful, or deterministic"):
        WorkerConfig(
            catalog_root=tmp_path / "catalog",
            output_root=tmp_path / "output",
            electron_executable=tmp_path / "electron",
            desktop_executable=tmp_path / "desktop",
            target_environment="stage",
            behavior_profile=behavior_profile,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "field",
    [
        "catalog_root",
        "output_root",
        "electron_executable",
        "desktop_executable",
    ],
)
def test_worker_config_rejects_symlink_ancestors(tmp_path: Path, field: str) -> None:
    actual = tmp_path / "actual"
    actual.mkdir()
    root = _build_catalog(actual, count=1)
    electron = actual / "electron"
    desktop = actual / "desktop"
    electron.write_text("electron", encoding="utf-8")
    desktop.write_text("desktop", encoding="utf-8")
    linked = tmp_path / "linked"
    linked.symlink_to(actual, target_is_directory=True)
    values: dict[str, object] = {
        "catalog_root": root,
        "output_root": actual / "output",
        "electron_executable": electron,
        "desktop_executable": desktop,
        "target_environment": "stage",
    }
    linked_values = {
        "catalog_root": linked / "catalog",
        "output_root": linked / "output",
        "electron_executable": linked / "electron",
        "desktop_executable": linked / "desktop",
    }
    values[field] = linked_values[field]

    with pytest.raises(ValueError, match="symlink ancestors"):
        WorkerConfig(**values)  # type: ignore[arg-type]


def test_manifest_loader_rejects_symlinked_catalog_root(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path / "actual", count=1)
    linked_root = tmp_path / "linked-catalog"
    linked_root.symlink_to(root, target_is_directory=True)

    with pytest.raises(ManifestError, match="catalog_symlink_rejected"):
        load_catalog_entries(linked_root, target_environment="stage")


@pytest.mark.parametrize("overlap_kind", ["catalog", "electron", "desktop"])
def test_output_overlap_is_rejected_before_retention(
    tmp_path: Path,
    overlap_kind: str,
) -> None:
    output_root = tmp_path / "shared-output"
    output_root.mkdir()
    catalog_parent = output_root if overlap_kind == "catalog" else tmp_path / "catalog-parent"
    root = _build_catalog(catalog_parent, count=1)
    electron = output_root / "electron" if overlap_kind == "electron" else tmp_path / "electron"
    desktop = output_root / "desktop" if overlap_kind == "desktop" else tmp_path / "desktop"
    electron.write_text("electron", encoding="utf-8")
    desktop.write_text("desktop", encoding="utf-8")
    old_run = output_root / "runs" / "old-run"
    old_run.mkdir(parents=True)
    evidence = old_run / "evidence.txt"
    evidence.write_text("preserve", encoding="utf-8")
    old_timestamp = datetime(2020, 1, 1, tzinfo=UTC).timestamp()
    os.utime(old_run, (old_timestamp, old_timestamp))
    config = WorkerConfig(
        catalog_root=root,
        output_root=output_root,
        electron_executable=electron,
        desktop_executable=desktop,
        target_environment="stage",
        retention_max_age_seconds=0.0,
    )
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, [])

    with pytest.raises(WorkerError, match="output_path_overlap"):
        Worker(
            config,
            dependencies=_dependencies(clock, launcher, []),
        ).run(max_rotations=1)

    assert evidence.read_text(encoding="utf-8") == "preserve"
    assert not (output_root / "state.jsonl").exists()
    assert launcher.commands == []


def test_retention_prunes_by_age_and_size_without_following_symlinks(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    root = tmp_path / "runs"
    root.mkdir()
    old = root / "old-run"
    old.mkdir()
    (old / "data.bin").write_bytes(b"old")
    active = root / "active-run"
    active.mkdir()
    (active / "data.bin").write_bytes(b"active")
    external = tmp_path / "external"
    external.mkdir()
    (external / "keep.txt").write_text("keep", encoding="utf-8")
    linked = root / "linked-run"
    linked.symlink_to(external, target_is_directory=True)
    nested_link = root / "nested-link-run"
    nested_link.mkdir()
    (nested_link / "external").symlink_to(external, target_is_directory=True)
    old_timestamp = now.timestamp() - 100
    os.utime(old, (old_timestamp, old_timestamp))
    os.utime(active, (old_timestamp, old_timestamp))
    os.utime(nested_link, (old_timestamp, old_timestamp))

    age_result = prune_output_retention(
        root,
        now=now,
        max_age_seconds=50,
        max_bytes=10**9,
        protected_paths=(active / "attempt-001",),
    )

    assert age_result.deleted_names == ("old-run",)
    assert not old.exists()
    assert active.exists()
    assert linked.is_symlink()
    assert nested_link.exists()
    assert (external / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert set(age_result.skipped_symlinks) == {"linked-run", "nested-link-run"}

    size_root = tmp_path / "size-runs"
    size_root.mkdir()
    first = size_root / "first"
    second = size_root / "second"
    third = size_root / "third"
    for index, path in enumerate((first, second, third), start=1):
        path.write_bytes(bytes([index]) * 10)
        timestamp = now.timestamp() - (40 - index)
        os.utime(path, (timestamp, timestamp))

    size_result = prune_output_retention(
        size_root,
        now=now,
        max_age_seconds=1000,
        max_bytes=20,
        protected_paths=(first,),
    )

    assert size_result.deleted_names == ("second",)
    assert first.exists()
    assert not second.exists()
    assert third.exists()
    assert size_result.remaining_bytes == 20


def test_worker_restart_restores_recent_ids_and_rotation_counter(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=3)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    first_launcher = FakeLauncher(config.desktop_executable, ["success"])
    first = Worker(
        config,
        dependencies=_dependencies(clock, first_launcher, []),
    ).run(max_rotations=1)

    second_launcher = FakeLauncher(config.desktop_executable, ["success"])
    second = Worker(
        config,
        dependencies=_dependencies(clock, second_launcher, []),
    ).run(max_rotations=1)

    assert first[0].scenario_id != second[0].scenario_id
    checkpoint = load_checkpoint(config.output_root / "checkpoint.json")
    assert checkpoint.rotation_counter == 2
    assert checkpoint.recent_ids == (first[0].scenario_id, second[0].scenario_id)


def test_every_worker_heartbeat_includes_current_process_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _build_catalog(tmp_path, count=2)
    config = _worker_config(
        tmp_path,
        root,
        cooldown_min_seconds=1.0,
        cooldown_max_seconds=1.0,
    )
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, ["success", "success"])
    monkeypatch.setattr(worker_module.os, "getpid", lambda: 4242)

    Worker(
        config,
        dependencies=_dependencies(clock, launcher, []),
    ).run(max_rotations=2)

    heartbeats = _jsonl(config.output_root / "heartbeat.jsonl")
    assert heartbeats
    assert all(record["worker_process_id"] == 4242 for record in heartbeats)
    assert {"attempt_running", "cooldown"} <= {
        record["phase"] for record in heartbeats
    }


def test_worker_reuses_desktop_and_launches_without_loop(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=3)
    config = _worker_config(tmp_path, root)
    assert config.verify_sample_rate == pytest.approx(0.10)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, ["success", "success"])
    terminations: list[int] = []
    worker = Worker(
        config,
        dependencies=_dependencies(
            clock,
            launcher,
            terminations,
            environ={
                "PATH": "/usr/bin",
                "SYNTH_PYTHON_EXECUTABLE": "/attacker/python",
            },
        ),
    )

    outcomes = worker.run(max_rotations=2)

    assert [outcome.status for outcome in outcomes] == [
        OutcomeStatus.SUCCESS,
        OutcomeStatus.SUCCESS,
    ]
    assert launcher.desktop_launches == 1
    assert launcher.electron_launches == 2
    electron_commands = [
        command for command in launcher.commands if command[0] == str(config.electron_executable)
    ]
    assert all(
        "--auto-run" in command and "--no-cleanup" in command and "--loop" not in command
        for command in electron_commands
    )
    assert all(
        command[command.index("--verify-sample-rate") + 1] == "0.1" for command in electron_commands
    )
    assert all("--gemini-model" not in command for command in electron_commands)
    assert all("GEMINI_API_KEY" not in environment for environment in launcher.environments)
    launched = list(zip(launcher.commands, launcher.environments))
    desktop_environment = next(
        environment
        for command, environment in launched
        if command[0] == str(config.desktop_executable)
    )
    electron_environments = [
        environment
        for command, environment in launched
        if command[0] == str(config.electron_executable)
    ]
    assert "SYNTH_PYTHON_EXECUTABLE" not in desktop_environment
    assert all(
        environment["SYNTH_PYTHON_EXECUTABLE"] == sys.executable
        for environment in electron_environments
    )
    assert len(terminations) == 2
    assert (config.output_root / "heartbeat.jsonl").is_file()
    assert (config.output_root / "outcomes.jsonl").is_file()
    assert (config.output_root / "state.jsonl").is_file()
    assert (config.output_root / "cost.jsonl").is_file()


def test_startup_orphan_cleanup_precedes_every_process_launch(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    order: list[str] = []
    launcher = FakeLauncher(
        config.desktop_executable,
        ["success"],
        on_desktop_launch=lambda: order.append("desktop"),
        on_electron_launch=lambda: order.append("electron"),
    )

    def stop_stale_processes(
        electron_executable: Path,
        catalog_root: Path,
        grace_seconds: float,
    ) -> int:
        assert electron_executable == config.electron_executable
        assert catalog_root == config.catalog_root
        assert grace_seconds == config.process_termination_grace_seconds
        order.append("cleanup")
        return 2

    outcomes = Worker(
        config,
        dependencies=_dependencies(
            clock,
            launcher,
            [],
            stop_stale_processes=stop_stale_processes,
        ),
    ).run(max_rotations=1)

    assert outcomes[0].status is OutcomeStatus.SUCCESS
    assert order == ["cleanup", "desktop", "electron"]
    cleanup_events = [
        event
        for event in _jsonl(config.output_root / "state.jsonl")
        if event["event"] == "stale_processes_stopped"
    ]
    assert len(cleanup_events) == 1
    assert cleanup_events[0]["count"] == 2
    assert "catalog" not in cleanup_events[0]
    assert "executable" not in cleanup_events[0]


def test_startup_orphan_cleanup_failure_is_closed_and_non_secret(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, [])

    def fail_cleanup(_electron: Path, _catalog: Path, _grace: float) -> int:
        raise RuntimeError("GEMINI_API_KEY=cleanup-secret")

    with pytest.raises(WorkerError, match="stale_process_cleanup_failed"):
        Worker(
            config,
            dependencies=_dependencies(
                clock,
                launcher,
                [],
                stop_stale_processes=fail_cleanup,
            ),
        ).run(max_rotations=1)

    assert launcher.commands == []
    state_records = _jsonl(config.output_root / "state.jsonl")
    assert not any(record["event"] == "stale_processes_stopped" for record in state_records)
    assert "cleanup-secret" not in json.dumps(state_records)
    fatal = next(record for record in state_records if record["event"] == "fatal_error")
    assert fatal["reason"] == "stale_process_cleanup_failed"


@pytest.mark.parametrize("invalid_count", [-1, True])
def test_startup_orphan_cleanup_rejects_unverified_count(
    tmp_path: Path,
    invalid_count: object,
) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, [])

    def invalid_cleanup(_electron: Path, _catalog: Path, _grace: float) -> int:
        return cast(int, invalid_count)

    with pytest.raises(WorkerError, match="stale_process_cleanup_failed"):
        Worker(
            config,
            dependencies=_dependencies(
                clock,
                launcher,
                [],
                stop_stale_processes=invalid_cleanup,
            ),
        ).run(max_rotations=1)

    assert launcher.commands == []


def test_stale_worker_process_match_requires_exact_worker_identity(tmp_path: Path) -> None:
    catalog_root = tmp_path / "catalog"
    app_path = catalog_root / "apps" / "scenario-a"
    electron = tmp_path / "electron"
    command = (
        str(electron),
        str(app_path),
        "--synth-worker",
        "--output",
        str(tmp_path / "output"),
    )

    assert stale_worker_process_matches(
        electron,
        command,
        electron_executable=electron,
        catalog_root=catalog_root,
    )


@pytest.mark.parametrize(
    ("process_name", "app_name", "marker"),
    [
        ("other-electron", "catalog/apps/scenario-a", "--synth-worker"),
        ("Innervision Desktop", "catalog/apps/scenario-a", "--synth-worker"),
        ("electron", "other-catalog/apps/scenario-a", "--synth-worker"),
        ("electron", "catalog-other/apps/scenario-a", "--synth-worker"),
        ("electron", "catalog/apps/scenario-a", "--synth-worker-other"),
    ],
)
def test_stale_worker_process_match_rejects_unrelated_processes(
    tmp_path: Path,
    process_name: str,
    app_name: str,
    marker: str,
) -> None:
    catalog_root = tmp_path / "catalog"
    electron = tmp_path / "electron"
    command = (str(electron), str(tmp_path / app_name), marker)

    assert not stale_worker_process_matches(
        tmp_path / process_name,
        command,
        electron_executable=electron,
        catalog_root=catalog_root,
    )


def test_windows_stale_cleanup_uses_sanitized_boundary(tmp_path: Path) -> None:
    catalog_root = _build_catalog(tmp_path, count=1)
    electron = tmp_path / "electron.exe"
    electron.write_text("electron", encoding="utf-8")
    system_root = tmp_path / "Windows"
    powershell = system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    powershell.parent.mkdir(parents=True)
    powershell.write_text("powershell", encoding="utf-8")
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(command: Sequence[str], **kwargs: object) -> object:
        calls.append((tuple(command), dict(kwargs)))
        return SimpleNamespace(returncode=0, stdout="2\n", stderr="private command")

    count = stop_stale_worker_processes(
        electron,
        catalog_root,
        0.25,
        platform_name="windows",
        command_runner=run,
        environment={
            "SystemRoot": str(system_root),
            "PATH": "trusted-path",
            "GEMINI_API_KEY": "super-secret",
        },
    )

    assert count == 2
    assert len(calls) == 1
    command, arguments = calls[0]
    assert str(electron) not in command
    assert str(catalog_root) not in command
    child_environment = cast(dict[str, str], arguments["env"])
    assert child_environment["INNERVISION_STALE_ELECTRON"] == str(electron)
    assert child_environment["INNERVISION_STALE_CATALOG"] == str(catalog_root)
    assert "GEMINI_API_KEY" not in child_environment
    assert "super-secret" not in json.dumps((command, arguments), default=str)


def test_windows_desktop_discovery_returns_non_owning_exact_path_handle(
    tmp_path: Path,
) -> None:
    executable = tmp_path / "Innervision Desktop.exe"
    executable.write_text("desktop", encoding="utf-8")
    other = tmp_path / "other.exe"

    handle = find_existing_desktop_process(
        executable,
        platform_name="windows",
        process_ids=lambda: (10, 20),
        process_image=lambda pid: other if pid == 10 else executable,
        process_session=lambda _pid: 7,
        process_matches=lambda pid, path: pid == 20 and path == executable,
    )

    assert isinstance(handle, AttachedProcessHandle)
    assert handle.pid == 20
    assert handle.poll() is None
    handle.terminate()
    handle.kill()
    assert handle.poll() is None


def test_windows_desktop_discovery_fails_closed_when_current_session_is_unknown(
    tmp_path: Path,
) -> None:
    executable = tmp_path / "Innervision Desktop.exe"
    executable.write_text("desktop", encoding="utf-8")

    handle = find_existing_desktop_process(
        executable,
        platform_name="windows",
        process_ids=lambda: (20,),
        process_image=lambda _pid: executable,
        process_session=lambda _pid: None,
        process_matches=lambda _pid, _path: True,
    )

    assert handle is None


def test_worker_attaches_to_existing_desktop_without_taking_ownership(
    tmp_path: Path,
) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, ["success"])
    attached = AttachedProcessHandle(pid=9001, is_alive=lambda _pid: True)
    terminations: list[int] = []

    outcomes = Worker(
        config,
        dependencies=_dependencies(
            clock,
            launcher,
            terminations,
            find_desktop_process=lambda _path: attached,
        ),
    ).run(max_rotations=1)

    assert outcomes[0].status is OutcomeStatus.SUCCESS
    assert launcher.desktop_launches == 0
    assert launcher.electron_launches == 1
    assert terminations and 9001 not in terminations
    reused = [
        record
        for record in _jsonl(config.output_root / "state.jsonl")
        if record["event"] == "desktop_reused"
    ]
    assert reused == [
        {
            "event": "desktop_reused",
            "owned": False,
            "process_id": 9001,
            "timestamp": "2026-08-07T00:00:00Z",
        }
    ]


@pytest.mark.parametrize(
    ("mutation", "expected_reason"),
    [
        ("workflow_hash", "workflow_hash_mismatch"),
        ("app_symlink", "catalog_symlink_rejected"),
    ],
)
def test_worker_revalidates_catalog_immediately_before_electron_launch(
    tmp_path: Path,
    mutation: str,
    expected_reason: str,
) -> None:
    root = _build_catalog(tmp_path, count=1)
    manifest = _read_manifest(root)
    manifest_entry = manifest["entries"][0]
    workflow_path = root / manifest_entry["workflow_path"]
    app_main = root / manifest_entry["app_path"] / "main.js"
    config = _worker_config(tmp_path, root)

    def mutate_catalog() -> None:
        if mutation == "workflow_hash":
            workflow_path.write_text("{}", encoding="utf-8")
            return
        external = tmp_path / "external-main.js"
        external.write_text(app_main.read_text(encoding="utf-8"), encoding="utf-8")
        app_main.unlink()
        app_main.symlink_to(external)

    clock = FakeClock()
    launcher = FakeLauncher(
        config.desktop_executable,
        ["success"],
        on_desktop_launch=mutate_catalog,
    )

    outcomes = Worker(
        config,
        dependencies=_dependencies(clock, launcher, []),
    ).run(max_rotations=1)

    assert outcomes[0].status is OutcomeStatus.FAILED
    assert outcomes[0].reason == expected_reason
    assert launcher.desktop_launches == 1
    assert launcher.electron_launches == 0


def test_desktop_startup_requires_stability_and_tears_down_unstable_process(
    tmp_path: Path,
) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(
        tmp_path,
        root,
        desktop_startup_stability_seconds=1.0,
    )
    clock = FakeClock()
    unstable = TimedProcess(clock, exits_at=0.5)
    launcher = FakeLauncher(
        config.desktop_executable,
        [],
        desktop_process=unstable,
    )
    terminations: list[int] = []

    outcomes = Worker(
        config,
        dependencies=_dependencies(clock, launcher, terminations),
    ).run(max_rotations=1)

    assert outcomes[0].reason == "desktop_unstable"
    assert launcher.electron_launches == 0
    assert terminations == [unstable.pid]
    assert sum(clock.sleeps) == pytest.approx(0.5)


def test_desktop_startup_waits_for_full_stability_window(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(
        tmp_path,
        root,
        desktop_startup_stability_seconds=1.0,
    )
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, ["success"])

    outcomes = Worker(
        config,
        dependencies=_dependencies(clock, launcher, []),
    ).run(max_rotations=1)

    assert outcomes[0].status is OutcomeStatus.SUCCESS
    assert sum(clock.sleeps) == pytest.approx(1.0)
    assert "desktop_startup" in {
        record["phase"] for record in _jsonl(config.output_root / "heartbeat.jsonl")
    }


def test_worker_retries_with_exponential_backoff_then_recovers(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(
        tmp_path,
        root,
        max_attempts_per_scenario=3,
        retry_backoff_initial_seconds=1.0,
        retry_backoff_max_seconds=8.0,
    )
    clock = FakeClock()
    launcher = FakeLauncher(
        config.desktop_executable,
        ["nonzero", "nonzero", "success"],
    )
    terminations: list[int] = []
    worker = Worker(config, dependencies=_dependencies(clock, launcher, terminations))

    outcomes = worker.run(max_rotations=1)

    assert [outcome.status for outcome in outcomes] == [
        OutcomeStatus.FAILED,
        OutcomeStatus.FAILED,
        OutcomeStatus.SUCCESS,
    ]
    assert sum(clock.sleeps) == pytest.approx(3.0)
    assert launcher.desktop_launches == 1
    assert launcher.electron_launches == 3
    checkpoint = load_checkpoint(config.output_root / "checkpoint.json")
    assert "scenario-1" not in checkpoint.consecutive_failures
    _assert_idle_heartbeat_continuity(
        config.output_root / "heartbeat.jsonl",
        phase="retry_backoff",
        maximum_gap_seconds=config.heartbeat_interval_seconds,
    )


def test_worker_quarantines_then_retries_after_deadline(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(
        tmp_path,
        root,
        quarantine_after_failures=1,
        quarantine_seconds=5.0,
    )
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, ["nonzero", "success"])
    terminations: list[int] = []
    worker = Worker(config, dependencies=_dependencies(clock, launcher, terminations))

    outcomes = worker.run(max_rotations=2)

    assert [outcome.status for outcome in outcomes] == [
        OutcomeStatus.FAILED,
        OutcomeStatus.SUCCESS,
    ]
    assert sum(clock.sleeps) == pytest.approx(5.0)
    checkpoint = load_checkpoint(config.output_root / "checkpoint.json")
    assert checkpoint.rotation_counter == 2
    assert checkpoint.consecutive_failures == {}
    assert checkpoint.quarantine_until == {}
    state_events = [record["event"] for record in _jsonl(config.output_root / "state.jsonl")]
    assert "scenario_quarantined" in state_events
    assert "all_scenarios_quarantined" in state_events
    _assert_idle_heartbeat_continuity(
        config.output_root / "heartbeat.jsonl",
        phase="all_scenarios_quarantined",
        maximum_gap_seconds=config.heartbeat_interval_seconds,
    )


def test_worker_uses_bounded_randomized_cooldowns(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=3)
    config = _worker_config(
        tmp_path,
        root,
        cooldown_min_seconds=1.0,
        cooldown_max_seconds=2.0,
    )
    clock = FakeClock()
    launcher = FakeLauncher(
        config.desktop_executable,
        ["success", "success", "success"],
    )
    Worker(
        config,
        dependencies=_dependencies(clock, launcher, []),
    ).run(max_rotations=3)

    cooldowns = [
        record["cooldown_seconds"]
        for record in _jsonl(config.output_root / "state.jsonl")
        if record["event"] == "cooldown_started"
    ]
    assert len(cooldowns) == 2
    assert all(1.0 <= cooldown <= 2.0 for cooldown in cooldowns)
    assert cooldowns[0] != cooldowns[1]
    _assert_idle_heartbeat_continuity(
        config.output_root / "heartbeat.jsonl",
        phase="cooldown",
        maximum_gap_seconds=config.heartbeat_interval_seconds,
    )


def test_worker_times_out_and_tears_down_process_tree(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1, expected_duration_seconds=1.0)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, ["timeout"])
    terminations: list[int] = []
    worker = Worker(config, dependencies=_dependencies(clock, launcher, terminations))

    outcomes = worker.run(max_rotations=1)

    assert len(outcomes) == 1
    assert outcomes[0].status is OutcomeStatus.TIMEOUT
    assert outcomes[0].reason == "completion_timeout"
    assert sum(clock.sleeps) == pytest.approx(1.0)
    assert len(terminations) == 1
    heartbeat = _jsonl(config.output_root / "heartbeat.jsonl")
    assert heartbeat[0]["deadline"] == "2026-08-07T00:00:01Z"


def test_completion_timeout_conservatively_scales_runtime_contract(
    tmp_path: Path,
) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(
        tmp_path,
        root,
        playback_mode="verified",
        gemini_model="gemini-3.5-flash-lite",
        playback_speed=0.5,
        behavior_profile="careful",
        verify_sample_rate=0.25,
        completion_timeout_multiplier=1.5,
        completion_grace_seconds=5.0,
        max_completion_seconds=1000.0,
    )
    entry = _entry(
        "scenario-1",
        1.0,
        logical_action_count=4,
        workflow_iterations=3,
        expected_duration_seconds=10.0,
    )

    timeout = Worker(config)._completion_timeout(entry)

    # (10s * 3 iterations * 2x slow-speed * 2x careful
    # + ceil(4 * 3 * .25) sampled calls at 30s) * 1.5, plus 5s grace.
    assert timeout == pytest.approx(320.0)


def test_completion_timeout_remains_bounded_by_configured_maximum(
    tmp_path: Path,
) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(
        tmp_path,
        root,
        playback_speed=0.1,
        behavior_profile="careful",
        max_completion_seconds=17.0,
    )
    entry = _entry(
        "scenario-1",
        1.0,
        workflow_iterations=20,
        expected_duration_seconds=100.0,
    )

    assert Worker(config)._completion_timeout(entry) == 17.0


def test_stop_marker_before_start_skips_preflight_and_processes(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path)
    config = _worker_config(tmp_path, root)
    config.output_root.mkdir()
    config.resolved_stop_marker.write_text("stop", encoding="utf-8")
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, [])
    preflight_calls = 0

    def preflight(_config: PreflightConfig) -> object:
        nonlocal preflight_calls
        preflight_calls += 1
        return SimpleNamespace(passed=True, failures=())

    worker = Worker(
        config,
        dependencies=_dependencies(clock, launcher, [], preflight=preflight),
    )

    assert worker.run(max_rotations=1) == []
    assert preflight_calls == 0
    assert launcher.commands == []


def test_stop_marker_interrupts_active_attempt(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1, expected_duration_seconds=5.0)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, ["timeout"])
    terminations: list[int] = []

    def create_stop() -> None:
        if clock.monotonic_value >= 0.25:
            config.resolved_stop_marker.write_text("stop", encoding="utf-8")

    clock.on_sleep = create_stop
    worker = Worker(config, dependencies=_dependencies(clock, launcher, terminations))

    outcomes = worker.run(max_rotations=1)

    assert len(outcomes) == 1
    assert outcomes[0].status is OutcomeStatus.STOPPED
    assert outcomes[0].reason == "stop_requested"
    assert len(terminations) == 1


def test_preflight_is_injected_and_receives_worker_runtime_paths(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, ["success"])
    received: list[PreflightConfig] = []

    def preflight(preflight_config: PreflightConfig) -> object:
        received.append(preflight_config)
        return SimpleNamespace(passed=True, failures=())

    Worker(
        config,
        dependencies=_dependencies(clock, launcher, [], preflight=preflight),
    ).run(max_rotations=1)

    assert len(received) == 1
    assert received[0].disk_path == config.output_root.resolve()
    assert received[0].desktop_executable == config.desktop_executable
    assert received[0].provider is None


def test_verified_worker_passes_only_gemini_credential(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(
        tmp_path,
        root,
        playback_mode="verified",
        gemini_model="gemini-3.5-flash-lite",
    )
    clock = FakeClock()
    launcher = FakeLauncher(
        config.desktop_executable,
        ["success"],
        include_usage=True,
    )
    received: list[PreflightConfig] = []
    environment = {
        "PATH": "/usr/bin",
        "GEMINI_API_KEY": "gemini-secret",
        "SYNTH_TARGET_AUTH_TOKEN": "target-secret",
        "AWS_SECRET_ACCESS_KEY": "aws-secret",
    }

    def preflight(preflight_config: PreflightConfig) -> object:
        received.append(preflight_config)
        return SimpleNamespace(passed=True, failures=())

    outcomes = Worker(
        config,
        dependencies=_dependencies(
            clock,
            launcher,
            [],
            environ=environment,
            preflight=preflight,
        ),
    ).run(max_rotations=1)

    assert outcomes[0].estimated_cost_usd == pytest.approx(0.0000925)
    assert received[0].provider is Provider.GEMINI
    assert received[0].model == "gemini-3.5-flash-lite"
    desktop_environment, electron_environment = launcher.environments
    assert "GEMINI_API_KEY" not in desktop_environment
    assert electron_environment["GEMINI_API_KEY"] == "gemini-secret"
    assert electron_environment["SYNTH_PYTHON_EXECUTABLE"] == sys.executable
    assert electron_environment["SYNTH_ORCHESTRATOR_DIR"].endswith("orchestrator-live")
    assert (
        Path(electron_environment["SYNTH_ORCHESTRATOR_DIR"]) / "orchestrator_bundle.py"
    ).is_file()
    assert "SYNTH_TARGET_AUTH_TOKEN" not in electron_environment
    assert "AWS_SECRET_ACCESS_KEY" not in electron_environment
    electron_command = next(
        command for command in launcher.commands if command[0] == str(config.electron_executable)
    )
    assert electron_command[electron_command.index("--verify-sample-rate") + 1] == "0.1"
    assert "--no-cleanup" in electron_command
    assert electron_command[electron_command.index("--gemini-model") + 1] == (
        "gemini-3.5-flash-lite"
    )
    assert all(
        "gemini-secret" not in argument for command in launcher.commands for argument in command
    )


def test_session_validation_requires_actions_ground_truth_and_screenshot(
    tmp_path: Path,
) -> None:
    valid = tmp_path / "valid"
    _write_valid_session(valid)
    validation = validate_session_output(valid, expected_action_ids=("wait",))
    assert validation.action_count == 1
    assert validation.successful_ground_truth_count == 1
    assert validation.screenshot_count == 1

    cases = {
        "missing-log": "session_log_missing",
        "no-screenshot": "session_screenshot_missing",
        "failed-action": "session_action_failed",
        "missing-ground-truth": "session_ground_truth_missing",
    }
    for name, reason in cases.items():
        output = tmp_path / name
        output.mkdir()
        if name == "no-screenshot":
            _write_valid_session(output, screenshot=False)
        elif name == "failed-action":
            _write_valid_session(output, success=False)
        elif name == "missing-ground-truth":
            _write_valid_session(output, ground_truth={})
        with pytest.raises(SessionValidationError, match=reason):
            validate_session_output(output, expected_action_ids=("wait",))


def test_session_validation_requires_exact_logical_action_id_coverage(
    tmp_path: Path,
) -> None:
    valid = tmp_path / "valid-coverage"
    _write_valid_session(
        valid,
        workflow_action_ids=("first", "first", "second"),
    )
    validation = validate_session_output(
        valid,
        expected_action_ids=("first", "second"),
    )
    assert validation.action_count == 2

    missing_field = tmp_path / "missing-field"
    _write_valid_session(missing_field)
    missing_log = next(missing_field.glob("session_log_*.json"))
    missing_payload = json.loads(missing_log.read_text(encoding="utf-8"))
    missing_payload["events"][1].pop("workflow_action_id")
    missing_log.write_text(json.dumps(missing_payload), encoding="utf-8")
    with pytest.raises(SessionValidationError, match="session_action_id_missing"):
        validate_session_output(missing_field, expected_action_ids=("wait",))

    unknown = tmp_path / "unknown"
    _write_valid_session(unknown, workflow_action_ids=("unexpected",))
    with pytest.raises(SessionValidationError, match="session_action_id_unknown"):
        validate_session_output(unknown, expected_action_ids=("wait",))

    incomplete = tmp_path / "incomplete"
    _write_valid_session(incomplete, workflow_action_ids=("first",))
    with pytest.raises(
        SessionValidationError,
        match="session_action_id_coverage_missing",
    ):
        validate_session_output(
            incomplete,
            expected_action_ids=("first", "second"),
        )


def test_session_validation_rejects_malformed_log_and_missing_actions(tmp_path: Path) -> None:
    malformed = tmp_path / "malformed"
    malformed.mkdir()
    (malformed / "session_log_bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(SessionValidationError, match="session_log_invalid"):
        validate_session_output(malformed, expected_action_ids=("wait",))

    no_actions = tmp_path / "no-actions"
    no_actions.mkdir()
    (no_actions / "screen.png").write_bytes(b"image")
    (no_actions / "session_log_empty.json").write_text(
        json.dumps(
            {
                "events": [
                    {
                        "event": "screen",
                        "screenshot": "screen.png",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(SessionValidationError, match="session_actions_missing"):
        validate_session_output(no_actions, expected_action_ids=("wait",))


@pytest.mark.parametrize("kind", ["undecodable", "small", "black", "uniform"])
def test_session_validation_rejects_unusable_screenshot_evidence(
    tmp_path: Path,
    kind: str,
) -> None:
    output = tmp_path / kind
    _write_valid_session(output)
    screenshot = output / "screen.png"
    if kind == "undecodable":
        screenshot.write_bytes(b"not an image")
    elif kind == "small":
        image = Image.new("RGB", (16, 16), color="black")
        ImageDraw.Draw(image).rectangle((4, 4, 12, 12), fill="white")
        image.save(screenshot)
    elif kind == "black":
        Image.new("RGB", (160, 120), color="black").save(screenshot)
    else:
        Image.new("RGB", (160, 120), color=(30, 90, 160)).save(screenshot)

    with pytest.raises(SessionValidationError, match="session_screenshot_invalid"):
        validate_session_output(output, expected_action_ids=("wait",))


def test_session_validation_does_not_follow_screenshot_symlinks(tmp_path: Path) -> None:
    output = tmp_path / "symlink"
    _write_valid_session(output)
    external = tmp_path / "external.png"
    (output / "screen.png").replace(external)
    (output / "screen.png").symlink_to(external)

    with pytest.raises(SessionValidationError, match="session_screenshot_invalid"):
        validate_session_output(output, expected_action_ids=("wait",))
    assert external.is_file()


def test_llm_usage_rollup_includes_thought_tokens_and_exact_cost(tmp_path: Path) -> None:
    usage = tmp_path / "llm-usage.jsonl"
    records = [
        {
            "provider": "gemini",
            "model": "gemini-3.5-flash-lite",
            "status": "success",
            "prompt_tokens": 100,
            "output_tokens": 20,
            "thought_tokens": 5,
            "cached_tokens": 7,
            "total_tokens": 125,
            "estimated_cost_usd": 0.0000925,
        },
        {
            "provider": "gemini",
            "model": "gemini-3.5-flash-lite",
            "status": "sampled_out",
            "prompt_tokens": 0,
            "output_tokens": 0,
            "thought_tokens": 0,
            "cached_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_usd": 0.0,
        },
    ]
    usage.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )

    rollup = rollup_llm_usage(usage)

    assert rollup.records == 2
    assert rollup.successful_records == 1
    assert rollup.prompt_tokens == 100
    assert rollup.output_tokens == 20
    assert rollup.thought_tokens == 5
    assert rollup.estimated_cost_usd == pytest.approx(0.0000925)


def test_environment_sanitization_and_diagnostic_redaction() -> None:
    environment = {
        "PATH": "/usr/bin",
        "HOME": "/safe-home",
        "GEMINI_API_KEY": "gemini-secret",
        "SYNTH_TARGET_AUTH_TOKEN": "target-secret",
        "AWS_SECRET_ACCESS_KEY": "aws-secret",
        "SYNTH_PYTHON_EXECUTABLE": "/attacker/python",
        "UNRELATED": "discarded",
    }

    deterministic = sanitized_child_environment(environment, "deterministic")
    verified = sanitized_child_environment(environment, "verified")

    assert deterministic["PATH"] == "/usr/bin"
    assert deterministic["HOME"] == "/safe-home"
    assert "GEMINI_API_KEY" not in deterministic
    assert "SYNTH_TARGET_AUTH_TOKEN" not in deterministic
    assert "AWS_SECRET_ACCESS_KEY" not in deterministic
    assert "SYNTH_PYTHON_EXECUTABLE" not in deterministic
    assert verified["GEMINI_API_KEY"] == "gemini-secret"
    assert "SYNTH_TARGET_AUTH_TOKEN" not in verified
    assert "AWS_SECRET_ACCESS_KEY" not in verified
    assert "SYNTH_PYTHON_EXECUTABLE" not in verified

    redacted = redact_message(
        "GEMINI_API_KEY=gemini-secret\n"
        "Bearer target-secret at https://private.example.invalid/path",
        environment,
    )
    assert "gemini-secret" not in redacted
    assert "target-secret" not in redacted
    assert "private.example.invalid" not in redacted
    assert "\n" not in redacted


def test_launch_failure_records_only_redacted_controlled_reason(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path, count=1)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    launcher = FakeLauncher(
        config.desktop_executable,
        ["raise-secret"],
        secret="launch-secret",
    )
    environment = {
        "PATH": "/usr/bin",
        "GEMINI_API_KEY": "launch-secret",
    }

    outcomes = Worker(
        config,
        dependencies=_dependencies(clock, launcher, [], environ=environment),
    ).run(max_rotations=1)

    assert outcomes[0].reason == "process_launch_failed"
    serialized = (config.output_root / "outcomes.jsonl").read_text(encoding="utf-8")
    serialized += (config.output_root / "state.jsonl").read_text(encoding="utf-8")
    assert "launch-secret" not in serialized
    assert "private.example.invalid" not in serialized
    assert "process_launch_failed" in serialized
    assert _jsonl(config.output_root / "cost.jsonl")[0]["estimated_cost_usd"] == 0.0


def test_process_tree_teardown_uses_platform_specific_boundaries() -> None:
    windows_process = FakeProcess(None)
    commands: list[list[str]] = []

    def command_runner(command: list[str], **_kwargs: object) -> object:
        commands.append(command)
        return SimpleNamespace(returncode=0)

    terminate_process_tree(
        windows_process,
        0.0,
        platform_name="windows",
        command_runner=command_runner,
    )
    assert commands == [
        ["taskkill", "/PID", str(windows_process.pid), "/T"],
        ["taskkill", "/PID", str(windows_process.pid), "/T", "/F"],
    ]
    assert windows_process.kill_count == 1

    graceful_windows_process = FakeProcess(None)
    graceful_commands: list[list[str]] = []

    def graceful_command_runner(command: list[str], **_kwargs: object) -> object:
        graceful_commands.append(command)
        graceful_windows_process.exit_code = 0
        return SimpleNamespace(returncode=0)

    terminate_process_tree(
        graceful_windows_process,
        1.0,
        platform_name="windows",
        command_runner=graceful_command_runner,
    )
    assert graceful_commands == [
        ["taskkill", "/PID", str(graceful_windows_process.pid), "/T"],
    ]
    assert graceful_windows_process.kill_count == 0

    unix_process = FakeProcess(None)
    signals: list[tuple[int, int]] = []
    terminate_process_tree(
        unix_process,
        0.0,
        platform_name="posix",
        kill_group=lambda pid, selected_signal: signals.append((pid, selected_signal)),
    )
    assert signals == [
        (unix_process.pid, signal.SIGTERM),
        (unix_process.pid, signal.SIGKILL),
    ]
    assert unix_process.kill_count == 1


def test_process_group_default_is_import_safe_without_os_killpg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(os, "killpg", raising=False)

    with pytest.raises(OSError, match="unavailable"):
        worker_module._default_kill_group(1234, signal.SIGTERM)


def test_preflight_failure_stops_before_manifest_or_gui(tmp_path: Path) -> None:
    root = _build_catalog(tmp_path)
    config = _worker_config(tmp_path, root)
    clock = FakeClock()
    launcher = FakeLauncher(config.desktop_executable, [])
    failure = SimpleNamespace(name="free_disk")

    worker = Worker(
        config,
        dependencies=_dependencies(
            clock,
            launcher,
            [],
            preflight=lambda _config: SimpleNamespace(
                passed=False,
                failures=(failure,),
            ),
        ),
    )

    with pytest.raises(WorkerError, match="preflight_failed") as captured:
        worker.run(max_rotations=1)
    assert captured.value.detail == "free_disk"
    assert launcher.commands == []
    events = _jsonl(config.output_root / "state.jsonl")
    assert [event["event"] for event in events] == [
        "worker_started",
        "preflight_failed",
        "fatal_error",
        "worker_stopped",
    ]
    released_lock = FileInstanceLock.acquire(config.output_root / ".worker.lock")
    released_lock.release()
