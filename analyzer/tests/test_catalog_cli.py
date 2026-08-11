"""Focused contracts for the immutable catalog Click command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from analyzer import catalog_enrichment
from analyzer import variation_catalog as variation_catalog_module
from analyzer.cli import main


def _write_base(path: Path) -> Path:
    workflow: dict[str, Any] = {
        "id": "source",
        "name": "Source Workflow",
        "screens": [
            {
                "id": "source_screen",
                "name": "Source Screen",
                "elements": [
                    {"id": "source_input", "type": "text", "label": "Account"},
                    {
                        "id": "source_status",
                        "type": "select",
                        "label": "Status",
                        "options": ["Pending", "Complete"],
                    },
                ],
            }
        ],
        "actions": [
            {
                "id": "source_action_1",
                "type": "type",
                "screen_id": "source_screen",
                "element_id": "source_input",
                "value": "SOURCE-1",
            },
            {
                "id": "source_action_2",
                "type": "select",
                "screen_id": "source_screen",
                "element_id": "source_status",
                "value": "Pending",
            },
            {
                "id": "source_action_3",
                "type": "wait",
                "screen_id": "source_screen",
                "duration": 500,
            },
        ],
    }
    path.write_text(json.dumps(workflow), encoding="utf-8")
    return path


def test_catalog_dry_run_writes_nothing_and_never_calls_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _write_base(tmp_path / "base.json")
    output = tmp_path / "catalog"
    cache = tmp_path / "cache"

    def unexpected_model_call(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("dry-run must not call Gemini")

    monkeypatch.setattr(
        catalog_enrichment.GeminiStructuredClient,
        "generate",
        unexpected_model_call,
    )
    result = CliRunner().invoke(
        main,
        [
            "catalog",
            "build",
            "--dry-run",
            "--json",
            "--count",
            "2",
            "--base-workflow",
            str(base),
            "--output",
            str(output),
            "--enrich",
            "--budget",
            "0",
            "--cache",
            str(cache),
        ],
        env={"GEMINI_API_KEY": "environment-only-secret"},
    )

    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    assert summary["status"] == "planned"
    assert summary["dry_run"] is True
    assert summary["count"] == 2
    assert summary["target_environments"] == ["stage"]
    assert summary["model"] == "gemini-3.5-flash-lite"
    assert summary["slots"] > 0
    assert summary["projected_batches"] > 0
    assert summary["cache_hits"] == 0
    assert summary["projected_calls"] == 0
    assert summary["fallback_batches"] == summary["projected_batches"]
    assert summary["reserved_max_usd"] == 0.0
    assert summary["duration_estimate_phase"] == "pre_enrichment"
    assert (
        summary["pre_enrichment_total_expected_duration_seconds"]
        == summary["total_expected_duration_seconds"]
    )
    assert "environment-only-secret" not in result.output
    assert not output.exists()
    assert not cache.exists()


@pytest.mark.parametrize(
    "layout",
    ["same", "cache-under-output", "output-under-cache"],
)
def test_catalog_build_rejects_output_cache_overlap_before_catalog_activity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    layout: str,
) -> None:
    base = _write_base(tmp_path / "base.json")
    shared = tmp_path / "shared"
    if layout == "same":
        output = shared
        cache = shared
    elif layout == "cache-under-output":
        output = shared
        cache = shared / "cache"
    else:
        output = shared / "catalog"
        cache = shared

    def unexpected_activity(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("overlap must fail before catalog, cache, or model activity")

    monkeypatch.setattr(
        variation_catalog_module,
        "_load_templates",
        unexpected_activity,
    )
    monkeypatch.setattr(
        catalog_enrichment._DiskCache,
        "get",
        unexpected_activity,
    )
    monkeypatch.setattr(
        catalog_enrichment.GeminiStructuredClient,
        "generate",
        unexpected_activity,
    )

    result = CliRunner().invoke(
        main,
        [
            "catalog",
            "build",
            "--count",
            "1",
            "--base-workflow",
            str(base),
            "--output",
            str(output),
            "--enrich",
            "--cache",
            str(cache),
        ],
    )

    assert result.exit_code != 0
    assert "must not overlap" in result.output
    assert not shared.exists()


def test_catalog_build_defaults_to_ten_immutable_scenarios(tmp_path: Path) -> None:
    base = _write_base(tmp_path / "base.json")
    output = tmp_path / "catalog"

    result = CliRunner().invoke(
        main,
        [
            "catalog",
            "build",
            "--json",
            "--base-workflow",
            str(base),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert summary["count"] == 10
    assert manifest["count"] == 10
    assert manifest["immutable_output"] is True
    assert len(manifest["entries"]) == 10
    assert {
        "clinic",
        "crm",
        "facilities",
        "finance",
        "hr",
        "inventory",
        "logistics",
        "order_entry",
        "reporting",
    } <= {entry["business_profile"] for entry in manifest["entries"]}


def test_catalog_build_emits_json_and_refuses_to_replace_output(tmp_path: Path) -> None:
    base = _write_base(tmp_path / "base.json")
    output = tmp_path / "catalog"
    runner = CliRunner()
    arguments = [
        "catalog",
        "build",
        "--json",
        "--count",
        "2",
        "--seed",
        "812",
        "--apps",
        "--base-workflow",
        str(base),
        "--output",
        str(output),
        "--target-environment",
        "qa",
        "--target-environment",
        "stage",
        "--weight",
        "2.5",
    ]

    first = runner.invoke(main, arguments)

    assert first.exit_code == 0, first.output
    summary = json.loads(first.output)
    assert summary["status"] == "built"
    assert summary["dry_run"] is False
    assert summary["materialized_apps"] is True
    assert summary["target_environments"] == ["qa", "stage"]
    assert summary["weight"] == 2.5
    manifest_path = output / "manifest.json"
    original_manifest = manifest_path.read_bytes()
    manifest = json.loads(original_manifest)
    assert manifest["immutable_output"] is True
    assert manifest["target_environments"] == ["qa", "stage"]
    assert all(entry["weight"] == 2.5 for entry in manifest["entries"])

    second = runner.invoke(main, [*arguments, "--seed", "999"])

    assert second.exit_code != 0
    assert "Refusing to replace immutable catalog output" in second.output
    assert manifest_path.read_bytes() == original_manifest
    assert not list(tmp_path.glob(".catalog.variation-catalog-*"))


def test_catalog_build_failure_leaves_no_partial_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _write_base(tmp_path / "base.json")
    output = tmp_path / "catalog"
    original_write_json = variation_catalog_module._write_json

    def fail_manifest_write(path: Path, value: Any) -> None:
        if path.name == "manifest.json":
            raise OSError("controlled manifest failure")
        original_write_json(path, value)

    monkeypatch.setattr(variation_catalog_module, "_write_json", fail_manifest_write)
    result = CliRunner().invoke(
        main,
        [
            "catalog",
            "build",
            "--count",
            "1",
            "--base-workflow",
            str(base),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code != 0
    assert "controlled manifest failure" in result.output
    assert not output.exists()
    assert not list(tmp_path.glob(".catalog.variation-catalog-*"))


def test_catalog_build_human_plan_summary_is_explicit(tmp_path: Path) -> None:
    base = _write_base(tmp_path / "base.json")
    output = tmp_path / "catalog"
    result = CliRunner().invoke(
        main,
        [
            "catalog",
            "build",
            "--plan",
            "--count",
            "1",
            "--base-workflow",
            str(base),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Catalog build plan (dry run)" in result.output
    assert "Target environments: stage" in result.output
    assert "No files were written and no model calls were made." in result.output
    assert not output.exists()


def test_catalog_build_enriched_human_plan_preserves_bounded_details(
    tmp_path: Path,
) -> None:
    base = _write_base(tmp_path / "base.json")
    output = tmp_path / "catalog"
    cache = tmp_path / "cache"
    result = CliRunner().invoke(
        main,
        [
            "catalog",
            "build",
            "--plan",
            "--count",
            "1",
            "--base-workflow",
            str(base),
            "--output",
            str(output),
            "--enrich",
            "--budget",
            "0",
            "--cache",
            str(cache),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Pre-enrichment expected duration:" in result.output
    assert "Enrichment model: gemini-3.5-flash-lite" in result.output
    assert "Enrichment slots:" in result.output
    assert "Enrichment batches:" in result.output
    assert "cache hits" in result.output
    assert "projected calls" in result.output
    assert "fallback" in result.output
    assert "Reserved maximum cost: $0.00000000" in result.output
    assert "No files were written and no model calls were made." in result.output
    assert not output.exists()
    assert not cache.exists()


@pytest.mark.parametrize(
    "arguments",
    [
        ["catalog", "build", "--api-key=argv-secret"],
        ["catalog", "build", "--gemini-key", "argv-secret"],
        ["catalog", "build", "-kargv-secret"],
    ],
)
def test_catalog_build_rejects_secret_arguments_without_echoing_values(
    arguments: list[str],
) -> None:
    result = CliRunner().invoke(main, arguments)

    assert result.exit_code == 2
    assert "No such option" in result.output
    assert "argv-secret" not in result.output
