from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from analyzer.fixtures.schema import (
    CapturePrimitive,
    FixtureRegistry,
    FixtureSchemaError,
    SOURCE_REVISION,
    TruthStatus,
    load_fixture_registry,
)

FIXTURE_PATH = Path(__file__).parents[1] / "analyzer" / "fixtures" / "matrix.yaml"


def test_committed_matrix_registry_contains_all_ratified_cells() -> None:
    registry = load_fixture_registry(FIXTURE_PATH)

    assert registry.source_revision == SOURCE_REVISION
    assert {case.id for case in registry.cases} == {
        "M1", "M2", "M3", "M4", "M5", "M6",
        "L1", "L2", "L3", "G1", "G2", "D1", "D2", "D3",
    }
    assert all(variant.repetitions >= 2 for case in registry.cases for variant in case.variants)
    assert registry.get("G1").expected_instance_count == 2
    assert registry.get("G2").expected_instance_count == 1
    assert registry.get("D3").expected_instance_count == 0
    assert registry.get("M5").capture_primitive is CapturePrimitive.MULTI_IDENTITY


def test_only_ratified_draft_exceptions_are_present() -> None:
    registry = load_fixture_registry(FIXTURE_PATH)
    draft_assertions = {
        (case.id, assertion.id)
        for case in registry.cases
        for assertion in case.assertions
        if assertion.status is TruthStatus.DRAFT
    }

    assert draft_assertions == {
        ("M2", "workflow-composition"),
        ("M4", "workflow-composition"),
        ("M6", "workflow-intent"),
        ("M6", "substitution-localization"),
    }


def test_schema_rejects_fixture_level_scoring_fields() -> None:
    raw = yaml.safe_load(FIXTURE_PATH.read_text(encoding="utf-8"))
    raw["cases"][0]["similarity_threshold"] = 0.9

    with pytest.raises(ValueError, match="similarity_threshold"):
        FixtureRegistry.model_validate(raw)


def test_schema_rejects_unresolved_assertion_variant() -> None:
    raw = yaml.safe_load(FIXTURE_PATH.read_text(encoding="utf-8"))
    raw["cases"][0]["assertions"][0]["right"]["variant"] = "missing"

    with pytest.raises(ValueError, match="unknown variant"):
        FixtureRegistry.model_validate(raw)


def test_schema_rejects_single_capture_release_bar() -> None:
    raw = yaml.safe_load(FIXTURE_PATH.read_text(encoding="utf-8"))
    raw["cases"][0]["variants"][0]["repetitions"] = 1

    with pytest.raises(ValueError, match="greater than or equal to 2"):
        FixtureRegistry.model_validate(raw)


def test_loader_rejects_yaml_aliases(tmp_path: Path) -> None:
    fixture = tmp_path / "matrix.yaml"
    fixture.write_text(
        "schema_version: &schema innervision-synth-fixture-registry/v1\n"
        "source_revision: workflow-matching-matrix v1.0\n"
        "cases: *schema\n",
        encoding="utf-8",
    )

    with pytest.raises(FixtureSchemaError, match="alias_forbidden"):
        load_fixture_registry(fixture)


def test_loader_rejects_symlink(tmp_path: Path) -> None:
    target = tmp_path / "target.yaml"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "link.yaml"
    link.symlink_to(target)

    with pytest.raises(FixtureSchemaError, match="path_invalid"):
        load_fixture_registry(link)
