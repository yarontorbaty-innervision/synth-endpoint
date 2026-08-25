from __future__ import annotations

import hashlib
import json
from pathlib import Path

from analyzer.fixtures.materialize import materialize_fixture_plan
from analyzer.fixtures.runner import build_fixture_run_plan
from analyzer.fixtures.schema import load_fixture_registry
from analyzer.variation_catalog import sha256_tree
from analyzer.worker import CatalogEntry, WorkerConfig

FIXTURE_PATH = Path(__file__).parents[1] / "analyzer" / "fixtures" / "matrix.yaml"


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _source_entry(tmp_path: Path, index: int) -> CatalogEntry:
    root = tmp_path / f"source-{index}"
    workflow_path = root / "workflow.json"
    app_path = root / "app"
    embedded = app_path / "src" / "renderer" / "workflow.json"
    embedded.parent.mkdir(parents=True)
    actions = [
        {"id": f"action_{position:03d}", "type": "click"}
        for position in range(1, 7)
    ]
    workflow = {"id": f"source-{index}", "name": f"Source {index}", "actions": actions}
    workflow_path.write_text(json.dumps(workflow), encoding="utf-8")
    embedded.write_text(json.dumps(workflow), encoding="utf-8")
    (app_path / "package.json").write_text("{}", encoding="utf-8")
    return CatalogEntry(
        id=f"source-{index}",
        index=index,
        name=f"Source {index}",
        workflow_path=workflow_path,
        app_path=app_path,
        workflow_sha256=_hash(workflow_path),
        app_sha256="0" * 64,
        expected_duration_seconds=6.0,
        weight=1.0,
        target_environments=("stage",),
        logical_action_ids=tuple(action["id"] for action in actions),
        logical_action_count=len(actions),
        workflow_iterations=1,
    )


def _config(tmp_path: Path) -> WorkerConfig:
    catalog = tmp_path / "catalog"
    output = tmp_path / "output"
    catalog.mkdir()
    output.mkdir()
    electron = tmp_path / "electron.exe"
    desktop = tmp_path / "desktop.exe"
    electron.write_bytes(b"electron")
    desktop.write_bytes(b"desktop")
    return WorkerConfig(
        catalog_root=catalog,
        output_root=output,
        electron_executable=electron,
        desktop_executable=desktop,
        target_environment="stage",
    )


def test_materialization_applies_volume_and_rework_transforms(tmp_path: Path) -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    entries = (_source_entry(tmp_path, 0), _source_entry(tmp_path, 1))
    config = _config(tmp_path)

    volume_plan = build_fixture_run_plan(registry, entries, "M4")
    volume = materialize_fixture_plan(
        config=config,
        plan=volume_plan,
        source_entries=entries,
    )
    try:
        iterations = {
            json.loads(entry.workflow_path.read_text(encoding="utf-8"))["iterations"]
            for entry in volume.entries
        }
        assert iterations == {3, 30}
        assert len(volume.plan.items) == 4
    finally:
        volume.cleanup()

    rework_plan = build_fixture_run_plan(registry, entries, "L2")
    rework = materialize_fixture_plan(
        config=config,
        plan=rework_plan,
        source_entries=entries,
    )
    try:
        workflows = {
            entry.id: json.loads(entry.workflow_path.read_text(encoding="utf-8"))
            for entry in rework.entries
        }
        rework_actions = next(
            workflow["actions"]
            for entry_id, workflow in workflows.items()
            if "_rework_" in entry_id
        )
        assert any(action["id"] == "action_004__rework_1" for action in rework_actions)
    finally:
        rework.cleanup()


def test_materialized_catalog_is_verified_and_label_collision_is_authored(
    tmp_path: Path,
) -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    entries = (_source_entry(tmp_path, 0), _source_entry(tmp_path, 1))
    plan = build_fixture_run_plan(registry, entries, "D2")
    materialized = materialize_fixture_plan(
        config=_config(tmp_path),
        plan=plan,
        source_entries=entries,
    )
    try:
        assert not materialized.root.is_relative_to(materialized.config.output_root)
        assert not materialized.config.output_root.is_relative_to(materialized.root)
        names = {
            json.loads(entry.workflow_path.read_text(encoding="utf-8"))["name"]
            for entry in materialized.entries
        }
        assert names == {"Colliding source label"}
        assert len(materialized.entries) == 2
        assert all(len(entry.workflow_sha256) == 64 for entry in materialized.entries)
        assert all(len(entry.app_sha256) == 64 for entry in materialized.entries)
        assert all(
            entry.app_sha256 == sha256_tree(entry.app_path)
            for entry in materialized.entries
        )
        assert all(
            "url.pathname === '/screenshot'"
            in (entry.app_path / "src" / "main" / "index.js").read_text(
                encoding="utf-8"
            )
            for entry in materialized.entries
        )
    finally:
        materialized.cleanup()
