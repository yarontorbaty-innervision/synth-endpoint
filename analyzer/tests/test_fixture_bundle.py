from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from analyzer.fixtures.bundle import write_fixture_bundle
from analyzer.fixtures.runner import build_fixture_run_plan
from analyzer.fixtures.schema import load_fixture_registry
from analyzer.worker import CatalogEntry, Outcome, OutcomeStatus

FIXTURE_PATH = Path(__file__).parents[1] / "analyzer" / "fixtures" / "matrix.yaml"


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _entry(tmp_path: Path) -> CatalogEntry:
    workflow = tmp_path / "catalog" / "workflow.json"
    app = tmp_path / "catalog" / "app"
    workflow.parent.mkdir()
    app.mkdir()
    workflow_bytes = b'{"actions":[{"id":"action_001"}]}\n'
    workflow.write_bytes(workflow_bytes)
    (app / "package.json").write_text("{}\n", encoding="utf-8")
    return CatalogEntry(
        id="entry-0",
        index=0,
        name="Entry 0",
        workflow_path=workflow,
        app_path=app,
        workflow_sha256=_sha(workflow_bytes),
        app_sha256="1" * 64,
        expected_duration_seconds=1.0,
        weight=1.0,
        target_environments=("stage",),
        logical_action_ids=("action_001",),
        logical_action_count=1,
        workflow_iterations=1,
    )


def _outcome(output_root: Path, rotation: int) -> Outcome:
    attempt_output = (
        output_root
        / "runs"
        / f"{rotation:06d}-entry-0"
        / "attempt-001"
        / "synth-output"
    )
    attempt_output.mkdir(parents=True)
    (attempt_output / "session_log_20260825_000000.json").write_text(
        json.dumps({"events": [{"event": "action", "action_id": "action_001"}]}),
        encoding="utf-8",
    )
    (attempt_output / "screenshot_001.png").write_bytes(b"not-a-real-png-but-captured")
    now = datetime(2026, 8, 25, tzinfo=timezone.utc)
    return Outcome(
        rotation=rotation,
        scenario_id="entry-0",
        attempt=1,
        status=OutcomeStatus.SUCCESS,
        reason="validated_completion",
        started_at=now,
        ended_at=now,
        duration_seconds=1.0,
        process_exit_code=0,
        session_log="session_log_20260825_000000.json",
        action_count=1,
        screenshot_count=1,
    )


def _record_only_outcome(output_root: Path, rotation: int, scenario_id: str) -> Outcome:
    attempt_output = (
        output_root
        / "runs"
        / f"{rotation:06d}-{scenario_id}"
        / "attempt-001"
        / "synth-output"
    )
    attempt_output.mkdir(parents=True)
    (attempt_output / "capture_window.json").write_text(
        json.dumps(
            {
                "format": "innervision-synth-record-only/v1",
                "scenario_id": scenario_id,
                "duration_seconds": 30.0,
                "expected_action_count": 0,
            }
        ),
        encoding="utf-8",
    )
    now = datetime(2026, 8, 25, tzinfo=timezone.utc)
    return Outcome(
        rotation=rotation,
        scenario_id=scenario_id,
        attempt=1,
        status=OutcomeStatus.SUCCESS,
        reason="record_only_completed",
        started_at=now,
        ended_at=now,
        duration_seconds=30.0,
        process_exit_code=0,
        session_log=None,
        action_count=0,
        screenshot_count=0,
    )


def test_bundle_is_portable_checksummed_and_keeps_repetitions(tmp_path: Path) -> None:
    entry = _entry(tmp_path)
    registry = load_fixture_registry(FIXTURE_PATH)
    plan = build_fixture_run_plan(registry, (entry,), "M1")
    output_root = tmp_path / "output"
    outcomes = tuple(_outcome(output_root, rotation) for rotation in range(1, 5))

    bundle = write_fixture_bundle(
        plan=plan,
        outcomes=outcomes,
        entries=(entry,),
        output_root=output_root,
        bundle_root=tmp_path / "bundles",
        code_revision="deadbeef",
        environment="stage",
        agent_version="0.3.6",
    )

    assert bundle.path.parent.name == "M1"
    assert len(bundle.sha256) == 64
    assert len(bundle.repetition_hashes) == 4
    assert (bundle.path / "case.yaml").is_file()
    assert (bundle.path / "execution.json").is_file()
    assert (bundle.path / "artifact_manifest.json").is_file()
    assert (bundle.path / "checksums.sha256").is_file()
    execution = json.loads((bundle.path / "execution.json").read_text(encoding="utf-8"))
    assert len(execution["executions"]) == 4
    assert all(not Path(item["leaf_path"]).is_absolute() for item in execution["executions"])
    assert {item["seed"] for item in execution["executions"]} == {517}
    manifest = json.loads(
        (bundle.path / "artifact_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["source_revision"] == "workflow-matching-matrix v1.0"
    assert "similarity" not in json.dumps(manifest).casefold()


def test_bundle_does_not_collapse_retries(tmp_path: Path) -> None:
    entry = _entry(tmp_path)
    registry = load_fixture_registry(FIXTURE_PATH)
    plan = build_fixture_run_plan(registry, (entry,), "M1")
    output_root = tmp_path / "output"
    outcomes = []
    for rotation in range(1, 5):
        failed = _outcome(output_root, rotation)
        outcomes.append(
            Outcome(
                **{
                    **failed.__dict__,
                    "attempt": 0,
                    "status": OutcomeStatus.FAILED,
                    "reason": "first_attempt_failed",
                }
            )
        )
        outcomes.append(failed)

    bundle = write_fixture_bundle(
        plan=plan,
        outcomes=outcomes,
        entries=(entry,),
        output_root=output_root,
        bundle_root=tmp_path / "bundles",
        code_revision="deadbeef",
        environment="stage",
        agent_version="0.3.6",
    )

    assert bundle.path.is_dir()


def test_record_only_bundle_contains_capture_windows_without_catalog(
    tmp_path: Path,
) -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    plan = build_fixture_run_plan(registry, (), "D3")
    output_root = tmp_path / "output"
    outcomes = tuple(
        _record_only_outcome(output_root, rotation, item.catalog_entry_id)
        for rotation, item in enumerate(plan.items, start=1)
    )

    bundle = write_fixture_bundle(
        plan=plan,
        outcomes=outcomes,
        entries=(),
        output_root=output_root,
        bundle_root=tmp_path / "bundles",
        code_revision="deadbeef",
        environment="stage",
        agent_version="0.3.6",
    )

    markers = tuple(bundle.path.glob("variants/*/repetition-*/record-only/capture_window.json"))
    assert len(markers) == 4
    execution = json.loads((bundle.path / "execution.json").read_text(encoding="utf-8"))
    assert {record["action_count"] for record in execution["executions"]} == {0}
    assert {record["frame_count"] for record in execution["executions"]} == {0}
