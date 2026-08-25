from __future__ import annotations

from pathlib import Path

import pytest

from analyzer.fixtures.runner import FixtureRunError, build_fixture_run_plan
from analyzer.fixtures.schema import load_fixture_registry
from analyzer.worker import CatalogEntry

FIXTURE_PATH = Path(__file__).parents[1] / "analyzer" / "fixtures" / "matrix.yaml"


def _entry(index: int) -> CatalogEntry:
    return CatalogEntry(
        id=f"entry-{index}",
        index=index,
        name=f"Entry {index}",
        workflow_path=Path(f"workflow-{index}.json"),
        app_path=Path(f"app-{index}"),
        workflow_sha256="0" * 64,
        app_sha256="1" * 64,
        expected_duration_seconds=1.0,
        weight=1.0,
        target_environments=("stage",),
        logical_action_ids=("action_001",),
        logical_action_count=1,
        workflow_iterations=1,
    )


def test_m1_plan_is_exact_and_keeps_repetitions_separate() -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    plan = build_fixture_run_plan(registry, (_entry(0), _entry(1)), "M1")

    assert len(plan.items) == 4
    assert [item.variant_id for item in plan.items] == [
        "twin-a", "twin-a", "twin-b", "twin-b"
    ]
    assert plan.catalog_entry_ids == ("entry-0",) * 4
    assert [item.repetition for item in plan.items] == [1, 2, 1, 2]


def test_exact_variant_selection_remains_allowlisted() -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    plan = build_fixture_run_plan(
        registry,
        (_entry(0), _entry(1)),
        "M1",
        variant_ids=("twin-b",),
    )

    assert plan.catalog_entry_ids == ("entry-0", "entry-0")


def test_unknown_case_and_variant_fail_closed() -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    with pytest.raises(FixtureRunError, match="fixture_case_unknown"):
        build_fixture_run_plan(registry, (_entry(0),), "M9")
    with pytest.raises(FixtureRunError, match="fixture_variant_unknown"):
        build_fixture_run_plan(
            registry,
            (_entry(0),),
            "M1",
            variant_ids=("../../arbitrary",),
        )


def test_unresolved_catalog_selector_fails_closed() -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    with pytest.raises(FixtureRunError, match="catalog_selector_unresolved"):
        build_fixture_run_plan(registry, (_entry(1),), "M1")


def test_record_only_plan_needs_no_catalog_entry() -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    plan = build_fixture_run_plan(registry, (), "D3")

    assert len(plan.items) == 4
    assert [item.variant_id for item in plan.items] == [
        "idle-a", "idle-a", "idle-b", "idle-b"
    ]
    assert all(item.segment_id == "record-only" for item in plan.items)
    assert all(item.catalog_entry_id.startswith("record_only_D3_") for item in plan.items)
