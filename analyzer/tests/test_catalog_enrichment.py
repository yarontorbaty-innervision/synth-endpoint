"""Focused tests for bounded catalog realism enrichment."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from analyzer.catalog_enrichment import (
    ALLOWED_FILE_TECH_EXTENSIONS,
    CatalogEnricher,
    EnrichmentClientError,
    EnrichmentConfig,
    EnrichmentError,
    EnrichmentNetworkError,
    EnrichmentSlot,
    GeminiUsage,
    StructuredGeneration,
    _fallback_value,
    apply_enrichment_replacements,
    assert_safe_visible_content,
    detect_enrichment_slots,
    deterministic_fallback_replacements,
    estimate_usage_cost_usd,
    iter_user_visible_strings,
    plan_catalog_enrichment,
    validate_typed_action_value,
    validate_visible_value,
)
from analyzer.variation_catalog import (
    generate_variation_catalog,
    generate_workflow_variation,
    plan_variation_catalog,
    validate_workflow_integrity,
)


def _workflow() -> dict[str, Any]:
    return {
        "id": "workflow_001",
        "name": "Ledgerline",
        "description": "Coordinate invoice records in Ledgerline for regional operations.",
        "source_application": "Ledgerline",
        "start_screen_id": "screen_01",
        "style": "modern web",
        "screens": [
            {
                "id": "screen_01",
                "name": "Invoice Review",
                "description": "Review the invoice and assign an owner.",
                "width": 1024,
                "height": 768,
                "elements": [
                    {
                        "id": "contact_email",
                        "type": "text_input",
                        "label": "Contact Email",
                        "placeholder": "Enter contact email",
                        "bounds": {"x": 40, "y": 80, "width": 260, "height": 36},
                    },
                    {
                        "id": "approval_status",
                        "type": "dropdown",
                        "label": "Approval Status",
                        "options": ["Awaiting Approval", "Approved"],
                        "value": "Awaiting Approval",
                        "bounds": {"x": 40, "y": 140, "width": 260, "height": 36},
                    },
                    {
                        "id": "save_button",
                        "type": "button",
                        "label": "Save Changes",
                        "text": "Save Changes",
                        "bounds": {"x": 40, "y": 200, "width": 140, "height": 36},
                    },
                ],
            }
        ],
        "actions": [
            {
                "id": "action_001",
                "type": "type",
                "screen_id": "screen_01",
                "element_id": "contact_email",
                "value": "nora.castillo@alderridge.internal",
                "delay_before": 200,
            },
            {
                "id": "action_002",
                "type": "select",
                "screen_id": "screen_01",
                "element_id": "approval_status",
                "value": "Awaiting Approval",
                "delay_before": 250,
            },
            {
                "id": "action_003",
                "type": "wait",
                "screen_id": "screen_01",
                "duration": 500,
                "delay_before": 0,
            },
        ],
        "catalog": {"business_profile": "finance", "fake_data_only": True},
    }


def _base_workflow() -> dict[str, Any]:
    return {
        "id": "source",
        "name": "Source",
        "screens": [
            {
                "id": "source_screen",
                "name": "Source Screen",
                "elements": [
                    {"id": "source_email", "type": "text", "label": "Email"},
                    {
                        "id": "source_status",
                        "type": "select",
                        "label": "Status",
                        "options": ["Open", "Closed"],
                    },
                    {"id": "source_save", "type": "button", "label": "Save"},
                ],
            }
        ],
        "actions": [
            {
                "id": "source_action_1",
                "type": "type",
                "screen_id": "source_screen",
                "element_id": "source_email",
                "value": "source@public.invalid",
            },
            {
                "id": "source_action_2",
                "type": "select",
                "screen_id": "source_screen",
                "element_id": "source_status",
                "value": "Open",
            },
        ],
    }


class MockStructuredClient:
    def __init__(
        self,
        *,
        usage: GeminiUsage | None = None,
        forbidden: bool = False,
        first_value: str | None = None,
        replacement_values: dict[str, str] | None = None,
    ) -> None:
        self.calls = 0
        self.usage = usage or GeminiUsage()
        self.forbidden = forbidden
        self.first_value = first_value
        self.replacement_values = replacement_values or {}

    def generate(
        self,
        *,
        prompt: str,
        response_schema: dict[str, Any],
        max_output_tokens: int,
    ) -> StructuredGeneration:
        del prompt, max_output_tokens
        self.calls += 1
        slot_ids = response_schema["properties"]["replacements"]["items"]["properties"]["slot_id"][
            "enum"
        ]
        replacements = []
        for index, slot_id in enumerate(slot_ids):
            value = (
                self.replacement_values[slot_id]
                if slot_id in self.replacement_values
                else (
                    self.first_value
                    if self.first_value is not None and index == 0
                    else (
                        "Demo Record"
                        if self.forbidden and index == 0
                        else f"Operations Value {slot_id}"
                    )
                )
            )
            replacements.append({"slot_id": slot_id, "value": value})
        return StructuredGeneration(
            payload={"replacements": replacements},
            usage=self.usage,
            attempts=1,
        )


class SequencedStructuredClient(MockStructuredClient):
    def __init__(self, outcomes: list[str]) -> None:
        super().__init__()
        self.outcomes = outcomes

    def generate(
        self,
        *,
        prompt: str,
        response_schema: dict[str, Any],
        max_output_tokens: int,
    ) -> StructuredGeneration:
        outcome_index = self.calls
        if outcome_index < len(self.outcomes) and self.outcomes[outcome_index] == "error":
            self.calls += 1
            raise EnrichmentClientError("isolated structured output failure")
        if outcome_index < len(self.outcomes) and self.outcomes[outcome_index] == "network":
            self.calls += 1
            raise EnrichmentNetworkError("bounded transport failure")
        return super().generate(
            prompt=prompt,
            response_schema=response_schema,
            max_output_tokens=max_output_tokens,
        )


def _config(tmp_path: Path, **overrides: Any) -> EnrichmentConfig:
    values: dict[str, Any] = {
        "batch_size": 50,
        "cache_dir": tmp_path / "cache",
        "max_usd": 1.0,
    }
    values.update(overrides)
    return EnrichmentConfig(**values)


def test_slot_detection_scans_only_visible_allowlist_and_links_select_values() -> None:
    workflow = _workflow()
    slots = detect_enrichment_slots(workflow)
    paths = {slot.path for slot in slots}

    assert ("name",) in paths
    assert ("screens", 0, "elements", 0, "label") in paths
    assert ("screens", 0, "elements", 1, "options", 0) in paths
    assert ("actions", 0, "value") in paths
    assert all("id" not in slot.path for slot in slots)
    assert all("bounds" not in slot.path for slot in slots)
    assert all("duration" not in slot.path for slot in slots)

    option = next(
        slot for slot in slots if slot.path == ("screens", 0, "elements", 1, "options", 0)
    )
    element_value = next(
        slot for slot in slots if slot.path == ("screens", 0, "elements", 1, "value")
    )
    action_value = next(slot for slot in slots if slot.path == ("actions", 1, "value"))
    assert element_value.linked_slot_id == option.slot_id
    assert action_value.linked_slot_id == option.slot_id


def test_structured_apply_is_transactional_and_preserves_select_references() -> None:
    workflow = _workflow()
    original = copy.deepcopy(workflow)
    slots = detect_enrichment_slots(workflow)
    replacements = deterministic_fallback_replacements(workflow, slots, seed=912)
    option_slots = [slot for slot in slots if slot.kind == "element_option"]
    replacements[option_slots[0].slot_id] = "Awaiting Finance Review"
    replacements[option_slots[1].slot_id] = "Finance Approved"

    enriched = apply_enrichment_replacements(workflow, slots, replacements)

    assert workflow == original
    assert enriched["id"] == original["id"]
    assert enriched["screens"][0]["id"] == original["screens"][0]["id"]
    assert (
        enriched["screens"][0]["elements"][0]["bounds"]
        == original["screens"][0]["elements"][0]["bounds"]
    )
    assert enriched["actions"][2] == original["actions"][2]
    options = enriched["screens"][0]["elements"][1]["options"]
    assert enriched["screens"][0]["elements"][1]["value"] == options[0]
    assert enriched["actions"][1]["value"] == options[0]
    validate_workflow_integrity(enriched)


def test_disk_cache_avoids_repeat_model_calls(tmp_path: Path) -> None:
    workflow = _workflow()
    first_client = MockStructuredClient()
    first = CatalogEnricher(_config(tmp_path), client=first_client)
    first_result, first_report = first.enrich_workflow(workflow, fallback_seed=4)

    second_client = MockStructuredClient()
    second = CatalogEnricher(_config(tmp_path), client=second_client)
    second_result, second_report = second.enrich_workflow(workflow, fallback_seed=4)

    assert first_client.calls == 1
    assert first_report.calls == 1
    assert second_client.calls == 0
    assert second_report.cache_hits == 1
    assert second_report.status == "cache_hit"
    assert second_result == first_result


def test_transaction_invalid_select_batches_are_not_cached_and_recover(
    tmp_path: Path,
) -> None:
    workflow = _workflow()
    slots = detect_enrichment_slots(workflow)
    option_slot_ids = [
        slot.slot_id for slot in slots if slot.kind == "element_option" and slot.is_primary
    ]
    assert len(option_slot_ids) == 2
    config = _config(tmp_path, batch_size=1)
    invalid_client = MockStructuredClient(
        replacement_values={slot_id: "Unified Queue" for slot_id in option_slot_ids}
    )

    invalid_result, invalid_report = CatalogEnricher(
        config,
        client=invalid_client,
    ).enrich_workflow(workflow, fallback_seed=4)

    assert invalid_report.status == "fallback"
    assert invalid_report.model_success_batches == invalid_client.calls
    assert invalid_result["screens"][0]["elements"][1]["options"] != [
        "Unified Queue",
        "Unified Queue",
    ]
    assert not config.cache_dir.exists()

    valid_client = MockStructuredClient()
    valid_result, valid_report = CatalogEnricher(
        config,
        client=valid_client,
    ).enrich_workflow(workflow, fallback_seed=4)
    assert valid_report.status == "complete"
    assert valid_client.calls == invalid_client.calls

    cached_client = MockStructuredClient()
    cached_result, cached_report = CatalogEnricher(
        config,
        client=cached_client,
    ).enrich_workflow(workflow, fallback_seed=4)
    assert cached_client.calls == 0
    assert cached_report.status == "cache_hit"
    assert cached_result == valid_result


def test_transaction_invalid_typed_batch_is_not_cached(tmp_path: Path) -> None:
    workflow = _workflow()
    typed_slot = next(
        slot for slot in detect_enrichment_slots(workflow) if slot.path == ("actions", 0, "value")
    )
    config = _config(tmp_path)
    client = MockStructuredClient(
        replacement_values={typed_slot.slot_id: "Zoë Rivera"},
    )

    _, report = CatalogEnricher(config, client=client).enrich_workflow(
        workflow,
        fallback_seed=4,
    )

    assert report.status == "fallback"
    assert not config.cache_dir.exists()


def test_deterministic_fallback_is_safe_and_repeatable() -> None:
    workflow = _workflow()
    slots = detect_enrichment_slots(workflow)
    first = deterministic_fallback_replacements(workflow, slots, seed=77)
    second = deterministic_fallback_replacements(workflow, slots, seed=77)

    assert first == second
    first_workflow = apply_enrichment_replacements(workflow, slots, first)
    second_workflow = apply_enrichment_replacements(workflow, slots, second)
    assert first_workflow == second_workflow
    assert_safe_visible_content(first_workflow)
    visible = " ".join(iter_user_visible_strings(first_workflow)).lower()
    assert ".internal" in visible


def test_fallback_hint_matching_uses_word_boundaries() -> None:
    description = EnrichmentSlot(
        slot_id="description",
        path=("screens", 0, "description"),
        kind="element_value",
        current="x",
        hint="description",
    )
    coordinator = EnrichmentSlot(
        slot_id="coordinator",
        path=("screens", 0, "elements", 0, "value"),
        kind="element_value",
        current="x",
        hint="coordinator",
    )
    hourly = EnrichmentSlot(
        slot_id="hourly",
        path=("screens", 0, "elements", 1, "value"),
        kind="element_value",
        current="x",
        hint="hourly",
    )

    description_value = _fallback_value(description, seed=11, known_brands=())
    coordinator_value = _fallback_value(coordinator, seed=11, known_brands=())
    hourly_value = _fallback_value(hourly, seed=11, known_brands=())

    assert not description_value.startswith("2031-")
    assert not coordinator_value.startswith("PO-")
    assert not hourly_value.startswith("https://")


def test_fallback_rewrites_forbidden_source_content() -> None:
    workflow = _workflow()
    workflow["name"] = "Demo Invoice Example"
    workflow["screens"][0]["name"] = "Synthetic Test Screen"
    workflow["screens"][0]["elements"][0]["label"] = "Sample Contact Email"
    workflow["actions"][0]["value"] = "owner@example.test"
    workflow["screens"][0]["elements"][1]["options"] = [
        "Demo Pending",
        "Test Approved",
    ]
    workflow["screens"][0]["elements"][1]["value"] = "Demo Pending"
    workflow["actions"][1]["value"] = "Demo Pending"
    slots = detect_enrichment_slots(workflow)

    replacements = deterministic_fallback_replacements(workflow, slots, seed=81)
    enriched = apply_enrichment_replacements(workflow, slots, replacements)

    assert_safe_visible_content(enriched)
    assert enriched["actions"][0]["value"].endswith(".internal")
    options = enriched["screens"][0]["elements"][1]["options"]
    assert enriched["screens"][0]["elements"][1]["value"] in options
    assert enriched["actions"][1]["value"] in options


def test_safety_rejection_falls_back_without_partial_mutation(tmp_path: Path) -> None:
    workflow = _workflow()
    slots = detect_enrichment_slots(workflow)
    unsafe = deterministic_fallback_replacements(workflow, slots, seed=1)
    unsafe[next(iter(unsafe))] = "Demo Customer"
    with pytest.raises(EnrichmentError, match="forbidden"):
        apply_enrichment_replacements(workflow, slots, unsafe)

    client = MockStructuredClient(forbidden=True)
    enricher = CatalogEnricher(_config(tmp_path), client=client)
    enriched, report = enricher.enrich_workflow(workflow, fallback_seed=1)
    assert report.status == "fallback"
    assert workflow == _workflow()
    assert_safe_visible_content(enriched)

    with pytest.raises(EnrichmentError, match="known brand"):
        validate_visible_value("Google Operations")
    with pytest.raises(EnrichmentError, match="known brand"):
        validate_visible_value("Coca-Cola Procurement")
    with pytest.raises(EnrichmentError, match=r"\.internal"):
        validate_visible_value("owner@public.com")
    with pytest.raises(EnrichmentError, match=r"\.internal"):
        validate_visible_value("Review https://portal.public.com/orders")
    with pytest.raises(EnrichmentError, match="public IP"):
        validate_visible_value("Connect to 8.8.8.8")
    with pytest.raises(EnrichmentError, match="credential-like"):
        validate_visible_value("api_key=sk-live-abcdefghijklmnop")

    assert validate_visible_value("Connect to 192.0.2.25") == "Connect to 192.0.2.25"
    assert validate_visible_value("Amelia Hart") == "Amelia Hart"


@pytest.mark.parametrize(
    "value",
    [
        "invoice.pdf",
        "report.csv",
        "Node.js",
        "data.json",
        "schema.xml",
        "archive.tar",
        "settings.yaml",
        "processor.py",
    ],
)
def test_file_and_technology_extensions_are_not_treated_as_domains(value: str) -> None:
    extension = value.rsplit(".", 1)[1].lower()
    assert extension in ALLOWED_FILE_TECH_EXTENSIONS
    assert validate_visible_value(value) == value


@pytest.mark.parametrize("value", ["portal.com", "service.io", "company.co.uk"])
def test_genuine_bare_public_domains_remain_rejected(value: str) -> None:
    with pytest.raises(EnrichmentError, match=r"\.internal"):
        validate_visible_value(value)


def test_bare_internal_domain_remains_allowed() -> None:
    assert validate_visible_value("portal.operations.internal") == "portal.operations.internal"


@pytest.mark.parametrize(
    "value",
    [
        "https://invoice.pdf",
        "owner@report.csv",
        "Connect to 8.8.8.8",
    ],
)
def test_extension_allowlist_does_not_weaken_network_checks(value: str) -> None:
    with pytest.raises(EnrichmentError):
        validate_visible_value(value)


def test_known_brand_blocklist_supports_configured_extensions(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        additional_known_brands=("Northwind Dynamics", "  Contoso Labs  "),
    )

    assert "northwind dynamics" in config.known_brands
    assert "contoso labs" in config.known_brands
    with pytest.raises(EnrichmentError, match="known brand"):
        validate_visible_value(
            "Northwind Dynamics Procurement",
            known_brands=config.known_brands,
        )

    client = MockStructuredClient(first_value="Northwind Dynamics Procurement")
    enricher = CatalogEnricher(config, client=client)
    enriched, report = enricher.enrich_workflow(_workflow(), fallback_seed=22)
    assert report.status == "fallback"
    assert_safe_visible_content(enriched, known_brands=config.known_brands)


def test_enriched_typed_values_require_printable_ascii() -> None:
    workflow = _workflow()
    slots = detect_enrichment_slots(workflow)
    replacements = deterministic_fallback_replacements(workflow, slots, seed=14)
    typed_slot = next(slot for slot in slots if slot.path == ("actions", 0, "value"))
    replacements[typed_slot.slot_id] = "Zoë Rivera"

    with pytest.raises(EnrichmentError, match="printable ASCII"):
        apply_enrichment_replacements(workflow, slots, replacements)
    with pytest.raises(EnrichmentError, match="printable ASCII"):
        validate_typed_action_value("Zoë Rivera")

    assert validate_typed_action_value("Zoe Rivera-42") == "Zoe Rivera-42"


def test_typed_value_fallback_replaces_unsupported_unicode() -> None:
    workflow = _workflow()
    workflow["actions"][0]["value"] = "Zoë Rivera"
    slots = detect_enrichment_slots(workflow)
    replacements = deterministic_fallback_replacements(workflow, slots, seed=21)
    typed_slot = next(slot for slot in slots if slot.path == ("actions", 0, "value"))

    assert replacements[typed_slot.slot_id].isascii()
    enriched = apply_enrichment_replacements(workflow, slots, replacements)
    assert enriched["actions"][0]["value"].isascii()


def test_missing_environment_key_falls_back_without_a_model_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    enricher = CatalogEnricher(_config(tmp_path))

    enriched, report = enricher.enrich_workflow(_workflow(), fallback_seed=5)

    assert report.calls == 0
    assert report.status == "fallback"
    assert_safe_visible_content(enriched)


def test_budget_exhaustion_reports_partial_when_a_cache_batch_survives(
    tmp_path: Path,
) -> None:
    workflow = _workflow()
    warm_client = MockStructuredClient()
    warm = CatalogEnricher(
        _config(tmp_path, batch_size=1, max_requests=1),
        client=warm_client,
    )
    warm.enrich_workflow(workflow, fallback_seed=2)
    assert warm_client.calls == 1

    no_call_client = MockStructuredClient()
    bounded = CatalogEnricher(
        _config(tmp_path, batch_size=1, max_usd=0),
        client=no_call_client,
    )
    enriched, report = bounded.enrich_workflow(workflow, fallback_seed=2)

    assert no_call_client.calls == 0
    assert report.cache_hits == 1
    assert report.budget_exhausted is True
    assert report.status == "partial_budget"
    assert_safe_visible_content(enriched)


def test_isolated_model_errors_do_not_disable_the_client(tmp_path: Path) -> None:
    client = SequencedStructuredClient(["error", "success", "error", "success"])
    enricher = CatalogEnricher(
        _config(tmp_path, batch_size=1),
        client=client,
    )

    _, report = enricher.enrich_workflow(_workflow(), fallback_seed=15)
    summary = enricher.manifest_summary()

    assert report.batches > 8
    assert client.calls == report.batches
    assert report.fallback_batches == 2
    assert report.model_success_batches == report.batches - 2
    assert report.status == "partial"
    assert summary["fallback_batches"] == 2
    assert summary["model_success_batches"] == report.batches - 2


def test_eight_consecutive_model_errors_disable_the_client(tmp_path: Path) -> None:
    client = SequencedStructuredClient(["error"] * 20)
    enricher = CatalogEnricher(
        _config(tmp_path, batch_size=1),
        client=client,
    )

    _, report = enricher.enrich_workflow(_workflow(), fallback_seed=16)

    assert report.batches > 8
    assert client.calls == 8
    assert report.model_success_batches == 0
    assert report.fallback_batches == report.batches
    assert enricher.manifest_summary()["max_consecutive_model_errors"] == 8


def test_network_error_disables_the_client_immediately(tmp_path: Path) -> None:
    client = SequencedStructuredClient(["network", "success"])
    enricher = CatalogEnricher(
        _config(tmp_path, batch_size=1),
        client=client,
    )

    _, report = enricher.enrich_workflow(_workflow(), fallback_seed=17)

    assert client.calls == 1
    assert report.fallback_batches == report.batches
    assert report.model_success_batches == 0


def test_usage_tokens_and_usd_are_accounted_in_jsonl(tmp_path: Path) -> None:
    usage = GeminiUsage(
        prompt_tokens=120,
        output_tokens=40,
        total_tokens=165,
        cached_tokens=7,
        thought_tokens=5,
    )
    usage_path = tmp_path / "usage.jsonl"
    client = MockStructuredClient(usage=usage)
    enricher = CatalogEnricher(
        _config(tmp_path, usage_path=usage_path),
        client=client,
    )
    _, report = enricher.enrich_workflow(_workflow(), fallback_seed=9)

    expected_cost = estimate_usage_cost_usd("gemini-3.5-flash-lite", usage)
    assert report.tokens == usage
    assert report.cost_usd == pytest.approx(expected_cost)
    records = [json.loads(line) for line in usage_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    assert records[0]["tokens"] == usage.to_dict()
    assert records[0]["cost_usd"] == round(expected_cost, 8)
    assert "api_key" not in json.dumps(records).lower()


def test_static_and_fallback_output_have_no_forbidden_visible_tokens() -> None:
    workflows = [
        generate_workflow_variation(_base_workflow(), index=index, seed=615) for index in range(30)
    ]
    for workflow in workflows:
        assert workflow["catalog"]["fake_data_only"] is True
        assert workflow["catalog"]["fake_data_only_deprecated"] is True
        assert workflow["catalog"]["content_origin"] == "generated"
        assert workflow["catalog"]["customer_input_pii_sourced"] is False
        assert workflow["catalog"]["real_entity_non_collision_guaranteed"] is False
        assert "no customer or input PII" in workflow["catalog"]["fake_data_only_definition"]
        assert_safe_visible_content(workflow)

    visible = " ".join(
        value for workflow in workflows for value in iter_user_visible_strings(workflow)
    ).lower()
    for word in ("demo", "test", "sample", "synthetic", "example", "fictional"):
        assert word not in visible.split()
    assert ".internal" in visible
    assert ".example" not in visible
    assert ".test" not in visible


def test_manifest_records_enrichment_hash_usage_and_status(
    tmp_path: Path,
) -> None:
    base_path = tmp_path / "base.json"
    base_path.write_text(json.dumps(_base_workflow()), encoding="utf-8")
    client = MockStructuredClient(
        usage=GeminiUsage(prompt_tokens=10, output_tokens=5, total_tokens=15)
    )
    output = tmp_path / "catalog"
    manifest = generate_variation_catalog(
        output,
        count=2,
        seed=42,
        base_workflow_paths=[base_path],
        enrichment_config=_config(tmp_path),
        enrichment_client=client,
    )

    assert manifest["fake_data_only"] is True
    assert manifest["fake_data_only_deprecated"] is True
    assert manifest["content_origin"] == "generated"
    assert manifest["customer_input_pii_sourced"] is False
    assert manifest["real_entity_non_collision_guaranteed"] is False
    assert manifest["enrichment"]["model"] == "gemini-3.5-flash-lite"
    assert manifest["enrichment"]["calls"] == client.calls
    assert manifest["enrichment"]["tokens"]["total"] == 30
    assert manifest["enrichment"]["status"] == "complete"
    assert manifest["enrichment"]["model_success_batches"] == client.calls
    assert manifest["enrichment"]["fallback_batches"] == 0
    assert (output / "enrichment-usage.jsonl").is_file()
    for entry in manifest["entries"]:
        assert len(entry["enrichment_sha256"]) == 64
        assert entry["enrichment"]["enrichment_sha256"] == entry["enrichment_sha256"]


def test_plan_is_read_only_and_reports_bounded_requests(tmp_path: Path) -> None:
    workflow = _workflow()
    cache_path = tmp_path / "not-created"
    plan = plan_catalog_enrichment(
        [workflow, workflow],
        _config(tmp_path, cache_dir=cache_path, batch_size=2, max_usd=0),
    )

    assert plan["dry_run"] is True
    assert plan["batches"] == plan["projected_batches"]
    assert plan["projected_calls"] == 0
    assert plan["fallback_batches"] > 0
    assert plan["fallback_batches"] == plan["projected_batches"]
    assert plan["status"] == "fallback"
    assert not cache_path.exists()


def test_full_catalog_plan_fits_explicit_request_and_slot_limits(tmp_path: Path) -> None:
    plan = plan_variation_catalog(
        count=300,
        enrichment_config=_config(
            tmp_path,
            batch_size=20,
            max_requests=2_500,
            max_slots=50_000,
            max_slots_per_workflow=512,
            max_usd=10,
        ),
    )

    assert plan["workflow_count"] == 300
    assert plan["slots"] <= 50_000
    assert plan["projected_calls"] <= 2_500
    assert max(workflow["slots"] for workflow in plan["workflows"]) <= 512
    assert plan["fallback_batches"] == 0
    assert plan["status"] == "ready"
