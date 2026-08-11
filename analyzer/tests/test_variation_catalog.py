"""Focused tests for deterministic static workflow variation catalogs."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest

from analyzer import variation_catalog as variation_catalog_module
from analyzer.variation_catalog import (
    ALGORITHM_VERSION,
    DURATION_ESTIMATION_VERSION,
    MAX_WAIT_MS,
    MIN_WAIT_MS,
    duration_estimation_contract,
    estimate_expected_duration_seconds,
    generate_variation_catalog,
    generate_workflow_variation,
    iter_catalog_workflows,
    publish_directory_no_replace,
    sha256_file,
    sha256_tree,
    validate_workflow_integrity,
)

TARGETED_ACTIONS = {
    "click",
    "double_click",
    "right_click",
    "type",
    "select",
    "check",
    "uncheck",
    "toggle",
    "drag",
    "drop",
    "hover",
    "focus",
    "blur",
    "submit",
}


def _base_workflow() -> dict[str, Any]:
    return {
        "id": "real_source_identifier",
        "name": "Acme Real Operations",
        "source_application": "RealCorp Portal",
        "screens": [
            {
                "id": "source_login",
                "name": "Real Login",
                "elements": [
                    {"id": "real_username", "type": "text", "label": "Corporate Email"},
                    {"id": "real_password", "type": "password", "label": "Password"},
                    {
                        "id": "real_role",
                        "type": "select",
                        "label": "Role",
                        "options": ["Real Administrator", "Real Auditor"],
                    },
                    {"id": "real_login_button", "type": "button", "label": "Sign In"},
                ],
            },
            {
                "id": "source_detail",
                "name": "Real Detail",
                "elements": [
                    {"id": "real_reference", "type": "text", "label": "Real Reference"},
                    {
                        "id": "real_status",
                        "type": "dropdown",
                        "label": "Real Status",
                        "options": ["Real Open", "Real Closed"],
                    },
                    {"id": "real_save", "type": "button", "label": "Save"},
                ],
            },
            {
                "id": "source_confirmation",
                "name": "Real Confirmation",
                "elements": [
                    {"id": "real_done", "type": "button", "label": "Done"},
                ],
            },
        ],
        "actions": [
            {
                "id": "source_action_1",
                "type": "click",
                "screen_id": "source_login",
                "element_id": "real_username",
            },
            {
                "id": "source_action_2",
                "type": "type",
                "screen_id": "source_login",
                "value": "secret.user@realcorp.example",
            },
            {
                "id": "source_action_3",
                "type": "select",
                "screen_id": "source_login",
                "element_id": "real_role",
                "value": "Real Administrator",
            },
            {
                "id": "source_action_4",
                "type": "navigate",
                "screen_id": "source_login",
            },
            {
                "id": "source_action_5",
                "type": "click",
                "screen_id": "source_detail",
                "element_id": "missing_element",
            },
            {
                "id": "source_action_6",
                "type": "wait",
                "screen_id": "source_detail",
                "duration": 999_999,
            },
            {
                "id": "source_action_7",
                "type": "select",
                "screen_id": "source_detail",
                "element_id": "real_status",
                "value": "not-an-option",
            },
            {
                "id": "source_action_8",
                "type": "navigate",
                "screen_id": "source_detail",
                "to_screen": "source_confirmation",
            },
        ],
        "settings": {
            "applications": [
                {
                    "name": "RealCorp Portal",
                    "url": "https://internal.realcorp.example",
                }
            ]
        },
    }


def _write_base(path: Path) -> Path:
    path.write_text(json.dumps(_base_workflow(), indent=2), encoding="utf-8")
    return path


def _canonical(workflow: dict[str, Any]) -> str:
    return json.dumps(workflow, separators=(",", ":"), sort_keys=True)


def _resolve_generated_auto_run_provider(
    node: str,
    main_js: Path,
    *cli_args: str,
) -> str:
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const start = source.indexOf('// Parse CLI args');
const end = source.indexOf('// Safe IPC send');
if (start < 0 || end < 0) {
  throw new Error('Generated CLI parser markers are missing');
}
const context = {
  app: { commandLine: { hasSwitch: () => false } },
  console: { log: () => {} },
  process: { argv: process.argv.slice(2) },
};
const parser = source.slice(start, end);
vm.runInNewContext(parser + '\nthis.provider = autoRunOptions.provider;', context);
process.stdout.write(context.provider);
"""
    result = subprocess.run(
        [node, "-e", harness, str(main_js), "--auto-run", *cli_args],
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_tree_hash_uses_cross_platform_casefolded_path_order(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    nested = root / "orchestrator"
    nested.mkdir(parents=True)
    (nested / "README.md").write_text("readme", encoding="utf-8")
    (nested / "orchestrator_bundle.py").write_text("bundle", encoding="utf-8")

    digest = hashlib.sha256()
    for relative in ("orchestrator/orchestrator_bundle.py", "orchestrator/README.md"):
        relative_bytes = relative.encode("utf-8")
        digest.update(len(relative_bytes).to_bytes(4, "big"))
        digest.update(relative_bytes)
        digest.update(hashlib.sha256((root / relative).read_bytes()).digest())

    assert sha256_tree(root) == digest.hexdigest()


def test_hundreds_are_unique_and_seeded_generation_is_deterministic() -> None:
    base = _base_workflow()
    first = [
        generate_workflow_variation(base, index=index, seed=771)
        for index in range(300)
    ]
    repeated = [
        generate_workflow_variation(base, index=index, seed=771)
        for index in range(300)
    ]

    assert first == repeated
    assert len({workflow["id"] for workflow in first}) == 300
    assert len({_canonical(workflow) for workflow in first}) == 300
    assert generate_workflow_variation(base, index=0, seed=772) != first[0]


def test_default_ten_scenarios_cover_required_business_profiles() -> None:
    workflows = [
        generate_workflow_variation(_base_workflow(), index=index) for index in range(10)
    ]
    profiles = {workflow["catalog"]["business_profile"] for workflow in workflows}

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
    } <= profiles


def test_actions_repair_to_valid_screens_targets_options_and_waits() -> None:
    for index in range(25):
        workflow = generate_workflow_variation(_base_workflow(), index=index, seed=90210)
        validate_workflow_integrity(workflow)
        screen_ids = {screen["id"] for screen in workflow["screens"]}
        elements_by_screen = {
            screen["id"]: {element["id"]: element for element in screen["elements"]}
            for screen in workflow["screens"]
        }

        for action in workflow["actions"]:
            assert action["screen_id"] in screen_ids
            if action["type"] in TARGETED_ACTIONS:
                target = elements_by_screen[action["screen_id"]][action["element_id"]]
                assert not target.get("catalog_extra", False)
            if action["type"] == "select":
                target = elements_by_screen[action["screen_id"]][action["element_id"]]
                assert action["value"] in target["options"]
            if action["type"] == "navigate":
                assert action["target_screen_id"] in screen_ids
                assert action["next_screen_id"] == action["target_screen_id"]
            if action["type"] == "wait":
                assert MIN_WAIT_MS <= action["duration"] <= MAX_WAIT_MS


def test_unrepairable_navigate_is_filtered() -> None:
    one_screen = {
        "name": "Single Source Screen",
        "screens": [{"id": "only", "name": "Only", "elements": []}],
        "actions": [{"type": "navigate", "screen_id": "only"}],
    }
    workflow = generate_workflow_variation(one_screen, index=0, seed=3)

    assert all(action["type"] != "navigate" for action in workflow["actions"])
    assert any(action["type"] == "wait" for action in workflow["actions"])


def test_generated_content_uses_only_curated_fake_values() -> None:
    workflows = [
        generate_workflow_variation(_base_workflow(), index=index, seed=615)
        for index in range(40)
    ]
    serialized = json.dumps(workflows).lower()

    for source_value in (
        "acme",
        "realcorp",
        "real administrator",
        "real auditor",
        "real open",
        "secret.user",
        "internal.realcorp",
    ):
        assert source_value not in serialized
    assert all(workflow["catalog"]["fake_data_only"] for workflow in workflows)

    email_addresses = re.findall(r"[\w.+-]+@[\w.-]+", serialized)
    assert email_addresses
    assert all(address.endswith(".internal") for address in email_addresses)
    urls = re.findall(r"https://[^\" ]+", serialized)
    assert urls
    assert all(".internal" in url for url in urls)


def test_extra_fields_and_requested_dimensions_vary_without_becoming_targets() -> None:
    workflows = [
        generate_workflow_variation(_base_workflow(), index=index, seed=44)
        for index in range(40)
    ]
    extra_counts: set[int] = set()
    screen_orders: set[tuple[int, ...]] = set()
    labels: set[str] = set()
    placeholders: set[str] = set()
    dropdown_options: set[tuple[str, ...]] = set()
    action_values: set[str] = set()
    targeted_ids: set[str] = set()

    for workflow in workflows:
        screen_orders.add(
            tuple(screen["catalog"]["template_screen_index"] for screen in workflow["screens"])
        )
        for action in workflow["actions"]:
            if action.get("element_id"):
                targeted_ids.add(action["element_id"])
            if action.get("value") is not None:
                action_values.add(str(action["value"]))
        for screen in workflow["screens"]:
            extras = [
                element for element in screen["elements"] if element.get("catalog_extra")
            ]
            assert 2 <= len(extras) <= 6
            extra_counts.add(len(extras))
            for element in screen["elements"]:
                if element.get("label"):
                    labels.add(element["label"])
                if element.get("placeholder"):
                    placeholders.add(element["placeholder"])
                if element.get("options"):
                    dropdown_options.add(tuple(element["options"]))
                if element.get("catalog_extra"):
                    assert element["id"] not in targeted_ids

    assert len(extra_counts) > 1
    assert len(screen_orders) > 1
    assert len({workflow["catalog"]["business_profile"] for workflow in workflows}) > 1
    assert len({workflow["style"] for workflow in workflows}) > 1
    assert len({workflow["source_application"] for workflow in workflows}) > 1
    company_names = {
        company
        for profile in variation_catalog_module._BUSINESS_PROFILES
        for company in profile["companies"]
    }
    for workflow in workflows:
        application = workflow["source_application"]
        organization = workflow["catalog"]["organization"]
        assert workflow["name"] == application
        assert organization in company_names
        assert workflow["catalog"]["workflow_kind"]
        assert application not in company_names
        assert organization != workflow["name"]
    assert len(labels) > 20
    assert len(placeholders) > 10
    assert len(dropdown_options) > 5
    assert len(action_values) > 10


def test_catalog_manifest_and_files_repeat_for_the_same_seed(tmp_path: Path) -> None:
    base_path = _write_base(tmp_path / "base.json")
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"

    first_manifest = generate_variation_catalog(
        first_dir,
        count=12,
        seed=1234,
        base_workflow_paths=[base_path],
    )
    second_manifest = generate_variation_catalog(
        second_dir,
        count=12,
        seed=1234,
        base_workflow_paths=[base_path],
    )

    assert first_manifest == second_manifest
    assert first_manifest["algorithm_version"] == ALGORITHM_VERSION
    assert first_manifest["duration_estimation"]["version"] == DURATION_ESTIMATION_VERSION
    assert first_manifest["target_environments"] == ["stage"]
    assert first_manifest["count"] == 12
    assert len({entry["workflow_sha256"] for entry in first_manifest["entries"]}) == 12
    assert list(iter_catalog_workflows(first_dir)) == list(
        iter_catalog_workflows(second_dir)
    )
    for entry in first_manifest["entries"]:
        workflow_path = first_dir / entry["workflow_path"]
        assert sha256_file(workflow_path) == entry["workflow_sha256"]
        assert entry["expected_duration_seconds"] > 0
        assert entry["target_environments"] == ["stage"]
        assert entry["weight"] == 1.0


def test_expected_duration_is_deterministic_and_tracks_timing_inputs() -> None:
    workflow = {
        "actions": [
            {"type": "wait", "duration": 1_250, "delay_before": 0},
            {
                "type": "type",
                "value": "Regional account, west",
                "typing_speed": 40,
                "delay_before": 500,
            },
            {"type": "select", "delay_before": 250},
            {"type": "click", "delay_before": 300},
        ]
    }
    slower = json.loads(json.dumps(workflow))
    slower["actions"][1]["typing_speed"] = 25
    longer = json.loads(json.dumps(workflow))
    longer["actions"][1]["value"] += " with additional notes"

    estimate = estimate_expected_duration_seconds(workflow)

    assert estimate == estimate_expected_duration_seconds(workflow)
    assert estimate_expected_duration_seconds(slower) > estimate
    assert estimate_expected_duration_seconds(longer) > estimate
    assert estimate > 1.25 + 0.5 + 0.25 + 0.3
    assert estimate_expected_duration_seconds(
        {"actions": [{"type": "wait", "duration": 10}]}
    ) == 1
    assert duration_estimation_contract()["rounding"] == "ceiling_seconds"


@pytest.mark.parametrize(
    ("target_environments", "weight", "message"),
    [
        ([], 1.0, "at least one"),
        ([""], 1.0, "1 to 64"),
        (["../prod"], 1.0, "letters, digits"),
        (["stage"], 0.0, "positive"),
        (["stage"], float("inf"), "positive"),
    ],
)
def test_catalog_rejects_invalid_environment_allowlists_and_weights_before_writing(
    tmp_path: Path,
    target_environments: list[str],
    weight: float,
    message: str,
) -> None:
    base_path = _write_base(tmp_path / "base.json")
    output = tmp_path / "catalog"

    with pytest.raises(ValueError, match=message):
        generate_variation_catalog(
            output,
            count=1,
            base_workflow_paths=[base_path],
            target_environments=target_environments,
            weight=weight,
        )

    assert not output.exists()


def test_catalog_records_custom_environment_allowlist_and_weight(tmp_path: Path) -> None:
    base_path = _write_base(tmp_path / "base.json")
    manifest = generate_variation_catalog(
        tmp_path / "catalog",
        count=2,
        base_workflow_paths=[base_path],
        target_environments=["qa", "stage", "qa"],
        weight=2.5,
    )
    other_manifest = generate_variation_catalog(
        tmp_path / "other-catalog",
        count=2,
        base_workflow_paths=[base_path],
        target_environments=["stage"],
        weight=1.0,
    )

    assert manifest["target_environments"] == ["qa", "stage"]
    assert all(entry["target_environments"] == ["qa", "stage"] for entry in manifest["entries"])
    assert all(entry["weight"] == 2.5 for entry in manifest["entries"])
    assert manifest["catalog_sha256"] != other_manifest["catalog_sha256"]
    catalog_identity = {
        "algorithm_version": manifest["algorithm_version"],
        "entries": [
            {
                "app_sha256": entry["app_sha256"],
                "expected_duration_seconds": entry["expected_duration_seconds"],
                "id": entry["id"],
                "target_environments": entry["target_environments"],
                "weight": entry["weight"],
                "workflow_sha256": entry["workflow_sha256"],
            }
            for entry in manifest["entries"]
        ],
        "materialized_apps": manifest["materialized_apps"],
        "target_environments": manifest["target_environments"],
    }
    assert manifest["catalog_sha256"] == hashlib.sha256(
        json.dumps(
            catalog_identity,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    catalog_identity["target_environments"] = ["stage"]
    assert manifest["catalog_sha256"] != hashlib.sha256(
        json.dumps(
            catalog_identity,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    assert manifest["total_expected_duration_seconds"] == sum(
        entry["expected_duration_seconds"] for entry in manifest["entries"]
    )


def test_publish_directory_no_replace_preserves_existing_destination(
    tmp_path: Path,
) -> None:
    staging = tmp_path / "staging"
    destination = tmp_path / "catalog"
    staging.mkdir()
    destination.mkdir()
    (staging / "manifest.json").write_text("staged", encoding="utf-8")
    sentinel = destination / "sentinel.txt"
    sentinel.write_text("preserve", encoding="utf-8")

    with pytest.raises(FileExistsError, match="Refusing to replace immutable"):
        publish_directory_no_replace(staging, destination)

    assert staging.is_dir()
    assert sentinel.read_text(encoding="utf-8") == "preserve"
    assert not (destination / "manifest.json").exists()


def test_immutable_publish_never_replaces_destination_created_during_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_path = _write_base(tmp_path / "base.json")
    output = tmp_path / "catalog"
    build_started = threading.Event()
    allow_build_to_finish = threading.Event()
    original_generate = variation_catalog_module.generate_workflow_variation

    def blocked_generate(*args: Any, **kwargs: Any) -> dict[str, Any]:
        build_started.set()
        if not allow_build_to_finish.wait(timeout=10):
            raise AssertionError("test did not release the catalog build")
        return original_generate(*args, **kwargs)

    monkeypatch.setattr(
        variation_catalog_module,
        "generate_workflow_variation",
        blocked_generate,
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            generate_variation_catalog,
            output,
            count=1,
            base_workflow_paths=[base_path],
            immutable_output=True,
        )
        assert build_started.wait(timeout=10)
        output.mkdir()
        sentinel = output / "concurrent-owner.txt"
        sentinel.write_text("preserve", encoding="utf-8")
        allow_build_to_finish.set()
        with pytest.raises(FileExistsError, match="Refusing to replace immutable"):
            future.result(timeout=10)

    assert sentinel.read_text(encoding="utf-8") == "preserve"
    assert not (output / "manifest.json").exists()
    assert not list(tmp_path.glob(".catalog.variation-catalog-*"))


def test_workflows_only_regeneration_preserves_materialized_apps(tmp_path: Path) -> None:
    base_path = _write_base(tmp_path / "base.json")
    catalog_dir = tmp_path / "catalog"
    materialized_manifest = generate_variation_catalog(
        catalog_dir,
        count=1,
        seed=807,
        base_workflow_paths=[base_path],
        materialize_apps=True,
    )
    app_dir = catalog_dir / materialized_manifest["entries"][0]["app_path"]
    app_sentinel = app_dir / "recovery-sentinel.txt"
    app_sentinel.write_text("keep for recovery", encoding="utf-8")
    stale_workflow = catalog_dir / "workflows" / "stale-workflow.json"
    stale_workflow.write_text("{}", encoding="utf-8")

    workflows_only_manifest = generate_variation_catalog(
        catalog_dir,
        count=2,
        seed=808,
        base_workflow_paths=[base_path],
        materialize_apps=False,
    )

    assert app_sentinel.read_text(encoding="utf-8") == "keep for recovery"
    assert not stale_workflow.exists()
    assert len(list((catalog_dir / "workflows").glob("*.json"))) == 2
    assert json.loads((catalog_dir / "manifest.json").read_text(encoding="utf-8")) == (
        workflows_only_manifest
    )
    assert workflows_only_manifest["materialized_apps"] is False
    assert all(
        entry["app_path"] is None and entry["app_sha256"] is None
        for entry in workflows_only_manifest["entries"]
    )


def test_generated_auto_run_defaults_to_local_and_honors_gemini(
    tmp_path: Path,
) -> None:
    base_path = _write_base(tmp_path / "base.json")
    catalog_dir = tmp_path / "catalog"
    manifest = generate_variation_catalog(
        catalog_dir,
        count=1,
        seed=809,
        base_workflow_paths=[base_path],
        materialize_apps=True,
    )
    main_js = catalog_dir / manifest["entries"][0]["app_path"] / "src/main/index.js"
    source = main_js.read_text(encoding="utf-8")

    assert "provider: getArgValue('--provider') || 'local'," in source
    node = shutil.which("node")
    if node:
        assert _resolve_generated_auto_run_provider(node, main_js) == "local"
        assert (
            _resolve_generated_auto_run_provider(node, main_js, "--provider", "gemini")
            == "gemini"
        )
        assert _resolve_generated_auto_run_provider(node, main_js, "--provider=gemini") == "gemini"


def test_small_catalog_generates_hashed_electron_source_with_valid_syntax(
    tmp_path: Path,
) -> None:
    base_path = _write_base(tmp_path / "base.json")
    catalog_dir = tmp_path / "catalog"
    manifest = generate_variation_catalog(
        catalog_dir,
        count=2,
        seed=808,
        base_workflow_paths=[base_path],
        materialize_apps=True,
    )

    assert manifest["materialized_apps"] is True
    for entry in manifest["entries"]:
        app_dir = catalog_dir / entry["app_path"]
        assert entry["app_sha256"] == sha256_tree(app_dir)
        package = json.loads((app_dir / "package.json").read_text(encoding="utf-8"))
        assert package["main"] == "src/main/index.js"
        assert (app_dir / "src/renderer/workflow.json").is_file()
        assert (app_dir / "orchestrator/orchestrator_bundle.py").is_file()

        node = shutil.which("node")
        if node:
            for script in (
                app_dir / "src/main/index.js",
                app_dir / "src/renderer/renderer.js",
            ):
                result = subprocess.run(
                    [node, "--check", str(script)],
                    capture_output=True,
                    check=False,
                    text=True,
                )
                assert result.returncode == 0, result.stderr
