"""Portable immutable artifact bundles for exact fixture executions."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import yaml

from analyzer.worker import CatalogEntry, Outcome

from .runner import FixtureRunError, FixtureRunItem, FixtureRunPlan

BUNDLE_FORMAT = "innervision-synth-fixture-bundle/v1"
MANIFEST_FORMAT = "innervision-synth-artifact-manifest/v1"
EXECUTION_FORMAT = "innervision-synth-fixture-execution/v1"
MAX_COPY_BYTES = 2 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class FixtureBundle:
    path: Path
    sha256: str
    repetition_hashes: Mapping[str, str]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_files(root: Path) -> tuple[Path, ...]:
    files: list[Path] = []
    total = 0
    for current_root, directories, names in os.walk(root, followlinks=False):
        current = Path(current_root)
        for directory in tuple(directories):
            candidate = current / directory
            if candidate.is_symlink():
                raise FixtureRunError("bundle_source_link_forbidden")
        for name in names:
            candidate = current / name
            if candidate.is_symlink() or not candidate.is_file():
                raise FixtureRunError("bundle_source_link_forbidden")
            total += candidate.stat().st_size
            if total > MAX_COPY_BYTES:
                raise FixtureRunError("bundle_source_too_large")
            files.append(candidate)
    return tuple(sorted(files))


def _copy_file(source: Path, destination: Path) -> None:
    if source.is_symlink() or not source.is_file():
        raise FixtureRunError("bundle_source_file_invalid")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as reader, destination.open("xb") as writer:
        shutil.copyfileobj(reader, writer, length=1024 * 1024)


def _tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in _safe_files(root):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(bytes.fromhex(_sha256_file(path)))
    return digest.hexdigest()


def _write_json(path: Path, value: object) -> None:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
        sort_keys=True,
    ) + "\n"
    path.write_text(payload, encoding="utf-8")


def _final_outcomes(outcomes: Sequence[Outcome]) -> tuple[Outcome, ...]:
    by_rotation: dict[int, Outcome] = {}
    order: list[int] = []
    for outcome in outcomes:
        if outcome.rotation not in by_rotation:
            order.append(outcome.rotation)
        by_rotation[outcome.rotation] = outcome
    return tuple(by_rotation[rotation] for rotation in order)


def _find_attempt_output(output_root: Path, outcome: Outcome) -> Path:
    path = (
        output_root
        / "runs"
        / f"{outcome.rotation:06d}-{outcome.scenario_id}"
        / f"attempt-{outcome.attempt:03d}"
        / "synth-output"
    )
    if path.is_symlink() or not path.is_dir():
        raise FixtureRunError("fixture_attempt_output_missing")
    return path


def _copy_leaf(
    *,
    item: FixtureRunItem,
    outcome: Outcome,
    entry: CatalogEntry | None,
    output_root: Path,
    destination: Path,
) -> dict[str, object]:
    if not outcome.successful:
        raise FixtureRunError("fixture_attempt_not_successful")
    attempt_output = _find_attempt_output(output_root, outcome)
    if item.catalog_entry_id.startswith("record_only_"):
        marker = attempt_output / "capture_window.json"
        if marker.is_symlink() or not marker.is_file():
            raise FixtureRunError("record_only_marker_missing")
        destination.mkdir(parents=True, exist_ok=False)
        _copy_file(marker, destination / "capture_window.json")
        return {
            "case_id": item.case_id,
            "variant_id": item.variant_id,
            "repetition": item.repetition,
            "segment_id": item.segment_id,
            "catalog_entry_id": item.catalog_entry_id,
            "catalog_workflow_sha256": None,
            "catalog_app_sha256": None,
            "rotation": outcome.rotation,
            "attempt": outcome.attempt,
            "started_at": outcome.started_at.astimezone(timezone.utc).isoformat(),
            "ended_at": outcome.ended_at.astimezone(timezone.utc).isoformat(),
            "action_count": 0,
            "frame_count": 0,
            "leaf_path": destination.as_posix(),
        }
    if entry is None:
        raise FixtureRunError("fixture_catalog_entry_missing")
    session_logs = sorted(attempt_output.glob("session_log_*.json"))
    if len(session_logs) != 1:
        raise FixtureRunError("fixture_session_log_ambiguous")

    destination.mkdir(parents=True, exist_ok=False)
    _copy_file(entry.workflow_path, destination / "workflow.json")
    _copy_file(session_logs[0], destination / "session_log.json")
    frames = destination / "frames"
    frames.mkdir()
    frame_sources = tuple(
        path
        for path in _safe_files(attempt_output)
        if path.suffix.casefold() in {".png", ".jpg", ".jpeg"}
    )
    if not frame_sources:
        raise FixtureRunError("fixture_frames_missing")
    for index, source in enumerate(frame_sources, start=1):
        _copy_file(source, frames / f"frame-{index:06d}{source.suffix.casefold()}")

    return {
        "case_id": item.case_id,
        "variant_id": item.variant_id,
        "repetition": item.repetition,
        "segment_id": item.segment_id,
        "catalog_entry_id": entry.id,
        "catalog_workflow_sha256": entry.workflow_sha256,
        "catalog_app_sha256": entry.app_sha256,
        "rotation": outcome.rotation,
        "attempt": outcome.attempt,
        "started_at": outcome.started_at.astimezone(timezone.utc).isoformat(),
        "ended_at": outcome.ended_at.astimezone(timezone.utc).isoformat(),
        "action_count": outcome.action_count,
        "frame_count": len(frame_sources),
        "leaf_path": destination.as_posix(),
    }


def write_fixture_bundle(
    *,
    plan: FixtureRunPlan,
    outcomes: Sequence[Outcome],
    entries: Sequence[CatalogEntry],
    output_root: Path,
    bundle_root: Path,
    code_revision: str,
    environment: str,
    agent_version: str,
) -> FixtureBundle:
    """Publish a complete case bundle through a same-volume atomic rename."""

    safe_revision = code_revision.strip()
    if not safe_revision or len(safe_revision) > 128:
        raise FixtureRunError("code_revision_invalid")
    final_outcomes = _final_outcomes(outcomes)
    if len(final_outcomes) != len(plan.items):
        raise FixtureRunError("fixture_outcome_count_mismatch")
    if any(not outcome.successful for outcome in final_outcomes):
        raise FixtureRunError("fixture_outcome_failed")
    entries_by_id = {entry.id: entry for entry in entries}
    required_catalog_ids = {
        entry_id
        for entry_id in plan.catalog_entry_ids
        if not entry_id.startswith("record_only_")
    }
    if required_catalog_ids - set(entries_by_id):
        raise FixtureRunError("fixture_catalog_entry_missing")

    root = Path(bundle_root)
    if root.is_symlink():
        raise FixtureRunError("bundle_root_invalid")
    root.mkdir(parents=True, exist_ok=True)
    case_root = root / plan.case.id
    case_root.mkdir(parents=True, exist_ok=True)
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex}"
    staging = root / f".staging-{run_id}"
    target = case_root / run_id
    if staging.exists() or target.exists():
        raise FixtureRunError("bundle_target_exists")
    staging.mkdir()

    repetition_hashes: dict[str, str] = {}
    execution_records: list[dict[str, object]] = []
    try:
        case_payload = plan.case.model_dump(mode="json")
        (staging / "case.yaml").write_text(
            yaml.safe_dump(case_payload, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

        for item, outcome in zip(plan.items, final_outcomes):
            relative_leaf = Path("variants") / item.variant_id / (
                f"repetition-{item.repetition:03d}"
            ) / item.segment_id
            leaf = staging / relative_leaf
            record = _copy_leaf(
                item=item,
                outcome=outcome,
                entry=entries_by_id.get(item.catalog_entry_id),
                output_root=Path(output_root),
                destination=leaf,
            )
            record["leaf_path"] = relative_leaf.as_posix()
            variant = next(v for v in plan.case.variants if v.id == item.variant_id)
            record["seed"] = variant.seed
            record["principal_role"] = variant.principal_role
            record["execution_id"] = uuid.uuid4().hex
            record["logical_step_ids"] = [
                step.logical_step_id for step in variant.logical_steps
            ]
            leaf_hash = _tree_hash(leaf)
            record["leaf_sha256"] = leaf_hash
            repetition_key = f"{item.variant_id}/repetition-{item.repetition:03d}/{item.segment_id}"
            repetition_hashes[repetition_key] = leaf_hash
            execution_records.append(record)

        _write_json(
            staging / "execution.json",
            {
                "format": EXECUTION_FORMAT,
                "case_id": plan.case.id,
                "source_revision": plan.case.source.revision,
                "code_revision": safe_revision,
                "environment": environment,
                "agent_version": agent_version,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "executions": execution_records,
            },
        )
        _write_json(
            staging / "artifact_manifest.json",
            {
                "format": MANIFEST_FORMAT,
                "bundle_format": BUNDLE_FORMAT,
                "case_id": plan.case.id,
                "source_revision": plan.case.source.revision,
                "truth_status": plan.case.truth_status.value,
                "expected_instance_count": plan.case.expected_instance_count,
                "assertions": [
                    assertion.model_dump(mode="json")
                    for assertion in plan.case.assertions
                ],
                "repetition_hashes": dict(sorted(repetition_hashes.items())),
            },
        )

        checksum_lines = []
        for path in _safe_files(staging):
            relative = path.relative_to(staging).as_posix()
            checksum_lines.append(f"{_sha256_file(path)}  {relative}")
        checksums = staging / "checksums.sha256"
        checksums.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")
        bundle_hash = _sha256_file(checksums)
        os.replace(staging, target)
        return FixtureBundle(
            path=target,
            sha256=bundle_hash,
            repetition_hashes=dict(sorted(repetition_hashes.items())),
        )
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise
