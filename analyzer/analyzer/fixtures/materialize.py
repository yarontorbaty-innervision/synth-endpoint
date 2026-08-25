"""Materialize allowlisted fixture transforms into a verified temporary catalog."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping, Sequence

from analyzer.variation_catalog import ALGORITHM_VERSION, CATALOG_FORMAT
from analyzer.worker import (
    CatalogEntry,
    WorkerConfig,
    load_catalog_entries,
)

from .runner import FixtureRunError, FixtureRunItem, FixtureRunPlan
from .schema import ExecutionSegment, FixtureVariant


def _canonical_hash(value: object) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for current_root, directories, files in os.walk(root, followlinks=False):
        current = Path(current_root)
        for directory in directories:
            if (current / directory).is_symlink():
                raise FixtureRunError("materialized_app_link_forbidden")
        for name in sorted(files):
            path = current / name
            if path.is_symlink() or not path.is_file():
                raise FixtureRunError("materialized_app_link_forbidden")
            relative = path.relative_to(root).as_posix().encode("utf-8")
            digest.update(len(relative).to_bytes(4, "big"))
            digest.update(relative)
            digest.update(bytes.fromhex(_file_hash(path)))
    return digest.hexdigest()


def _copy_tree(source: Path, destination: Path) -> None:
    for current_root, directories, files in os.walk(source, followlinks=False):
        current = Path(current_root)
        relative = current.relative_to(source)
        target = destination / relative
        target.mkdir(parents=True, exist_ok=True)
        for directory in directories:
            if (current / directory).is_symlink():
                raise FixtureRunError("materialized_app_link_forbidden")
        for name in files:
            path = current / name
            if path.is_symlink() or not path.is_file():
                raise FixtureRunError("materialized_app_link_forbidden")
            with path.open("rb") as reader, (target / name).open("xb") as writer:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )


def _transform_workflow(
    workflow: Mapping[str, object],
    segment: ExecutionSegment,
) -> dict[str, object]:
    transformed = json.loads(json.dumps(workflow))
    actions = transformed.get("actions")
    if not isinstance(actions, list) or not actions:
        raise FixtureRunError("fixture_workflow_actions_invalid")
    by_id: dict[str, dict[str, object]] = {}
    for action in actions:
        if not isinstance(action, dict) or not isinstance(action.get("id"), str):
            raise FixtureRunError("fixture_workflow_actions_invalid")
        by_id[action["id"]] = action

    transform = segment.transform
    for requested in (*transform.action_order, *transform.omit_actions, *transform.duplicate_actions):
        if requested not in by_id:
            raise FixtureRunError("fixture_transform_action_unknown")
    if transform.action_order:
        ordered = [by_id[action_id] for action_id in transform.action_order]
        ordered.extend(
            action for action in actions if action.get("id") not in transform.action_order
        )
        actions = ordered
    if transform.omit_actions:
        omitted = set(transform.omit_actions)
        actions = [action for action in actions if action.get("id") not in omitted]
    if transform.duplicate_actions:
        duplicate_ids = set(transform.duplicate_actions)
        expanded: list[dict[str, object]] = []
        for action in actions:
            expanded.append(action)
            action_id = action.get("id")
            if action_id in duplicate_ids:
                copy = json.loads(json.dumps(action))
                copy["id"] = f"{action_id}__rework_1"
                expanded.append(copy)
        actions = expanded

    start = segment.action_start or 0
    end = segment.action_end if segment.action_end is not None else len(actions)
    if start >= len(actions) or end > len(actions) or start >= end:
        raise FixtureRunError("fixture_action_slice_invalid")
    transformed["actions"] = actions[start:end]
    if transform.iterations is not None:
        transformed["iterations"] = transform.iterations
    if transform.label_override is not None:
        transformed["name"] = transform.label_override
    return transformed


@dataclass(frozen=True)
class MaterializedFixture:
    root: Path
    config: WorkerConfig
    plan: FixtureRunPlan
    entries: tuple[CatalogEntry, ...]

    def cleanup(self) -> None:
        if self.root.exists():
            shutil.rmtree(self.root)


def materialize_fixture_plan(
    *,
    config: WorkerConfig,
    plan: FixtureRunPlan,
    source_entries: Sequence[CatalogEntry],
) -> MaterializedFixture:
    """Create and cryptographically validate an ephemeral catalog for a case."""

    by_id = {entry.id: entry for entry in source_entries}
    variants = {variant.id: variant for variant in plan.case.variants}
    segments = {
        (variant.id, segment.id): segment
        for variant in plan.case.variants
        for segment in variant.plan.segments
    }
    token = uuid.uuid4().hex
    root = config.output_root / "fixture-catalogs" / plan.case.id / token
    if root.exists() or root.is_symlink():
        raise FixtureRunError("fixture_materialization_target_invalid")
    root.mkdir(parents=True)
    workflow_root = root / "workflows"
    app_root = root / "apps"
    workflow_root.mkdir()
    app_root.mkdir()

    unique_keys: list[tuple[str, str]] = []
    source_by_key: dict[tuple[str, str], CatalogEntry] = {}
    for item in plan.items:
        key = (item.variant_id, item.segment_id)
        if key not in source_by_key:
            source = by_id.get(item.catalog_entry_id)
            if source is None:
                raise FixtureRunError("fixture_catalog_entry_missing")
            unique_keys.append(key)
            source_by_key[key] = source

    manifest_entries: list[dict[str, object]] = []
    materialized_ids: dict[tuple[str, str], str] = {}
    try:
        for index, key in enumerate(unique_keys):
            variant_id, segment_id = key
            source = source_by_key[key]
            segment = segments[key]
            safe_id = f"fixture_{plan.case.id}_{variant_id}_{segment_id}".replace("-", "_")
            materialized_ids[key] = safe_id
            destination_app = app_root / safe_id
            _copy_tree(source.app_path, destination_app)
            try:
                raw_workflow = json.loads(source.workflow_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                raise FixtureRunError("fixture_workflow_invalid") from None
            if not isinstance(raw_workflow, dict):
                raise FixtureRunError("fixture_workflow_invalid")
            workflow = _transform_workflow(raw_workflow, segment)
            destination_workflow = workflow_root / f"{safe_id}.json"
            _write_json(destination_workflow, workflow)
            embedded = destination_app / "src" / "renderer" / "workflow.json"
            if not embedded.is_file() or embedded.is_symlink():
                raise FixtureRunError("fixture_embedded_workflow_missing")
            _write_json(embedded, workflow)
            action_count = len(workflow["actions"])
            iterations = int(workflow.get("iterations", 1))
            duration_ratio = max(0.05, action_count / max(1, source.logical_action_count))
            manifest_entries.append(
                {
                    "id": safe_id,
                    "index": index,
                    "name": f"{plan.case.id} {variant_id} {segment_id}",
                    "workflow_path": destination_workflow.relative_to(root).as_posix(),
                    "app_path": destination_app.relative_to(root).as_posix(),
                    "workflow_sha256": _file_hash(destination_workflow),
                    "app_sha256": _tree_hash(destination_app),
                    "expected_duration_seconds": max(
                        1.0,
                        source.expected_duration_seconds * duration_ratio * iterations,
                    ),
                    "weight": 1.0,
                    "target_environments": [config.target_environment],
                }
            )

        identity_entries = [
            {
                "app_sha256": entry["app_sha256"],
                "expected_duration_seconds": entry["expected_duration_seconds"],
                "id": entry["id"],
                "target_environments": entry["target_environments"],
                "weight": entry["weight"],
                "workflow_sha256": entry["workflow_sha256"],
            }
            for entry in manifest_entries
        ]
        catalog_identity = {
            "algorithm_version": ALGORITHM_VERSION,
            "entries": identity_entries,
            "materialized_apps": True,
            "target_environments": [config.target_environment],
        }
        _write_json(
            root / "manifest.json",
            {
                "algorithm_version": ALGORITHM_VERSION,
                "catalog_format": CATALOG_FORMAT,
                "catalog_sha256": _canonical_hash(catalog_identity),
                "count": len(manifest_entries),
                "entries": manifest_entries,
                "materialized_apps": True,
                "target_environments": [config.target_environment],
            },
        )
        materialized_config = replace(config, catalog_root=root, manifest_path=None)
        loaded = load_catalog_entries(root, target_environment=config.target_environment)
        rewritten_items = tuple(
            replace(
                item,
                catalog_entry_id=materialized_ids[(item.variant_id, item.segment_id)],
            )
            for item in plan.items
        )
        return MaterializedFixture(
            root=root,
            config=materialized_config,
            plan=replace(plan, items=rewritten_items),
            entries=loaded,
        )
    except Exception:
        if root.exists():
            shutil.rmtree(root)
        raise
