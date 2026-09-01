"""Exact fixture selection and production-worker execution."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from analyzer.worker import CatalogEntry, Outcome, Worker, WorkerConfig, load_manifest

from .schema import FixtureCase, FixtureRegistry, FixtureVariant, load_fixture_registry

if TYPE_CHECKING:
    from .bundle import FixtureBundle


class FixtureRunError(RuntimeError):
    """Safe fixture planning or execution failure."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class FixtureRunItem:
    case_id: str
    variant_id: str
    repetition: int
    segment_id: str
    catalog_entry_id: str


@dataclass(frozen=True)
class FixtureRunPlan:
    case: FixtureCase
    items: tuple[FixtureRunItem, ...]

    @property
    def catalog_entry_ids(self) -> tuple[str, ...]:
        return tuple(item.catalog_entry_id for item in self.items)


@dataclass(frozen=True)
class FixtureExecutionResult:
    plan: FixtureRunPlan
    outcomes: tuple[Outcome, ...]
    bundle: FixtureBundle


def _select_catalog_entry(
    variant: FixtureVariant,
    segment_index: int,
    entries: Sequence[CatalogEntry],
    bound_variants: dict[str, tuple[str, ...]],
) -> CatalogEntry:
    segment = variant.plan.segments[segment_index]
    selector = segment.catalog
    by_id = {entry.id: entry for entry in entries}
    by_index = {entry.index: entry for entry in entries}
    if selector.entry_id is not None:
        entry = by_id.get(selector.entry_id)
    elif selector.index is not None:
        entry = by_index.get(selector.index)
    else:
        assert selector.same_as_variant is not None
        prior = bound_variants.get(selector.same_as_variant)
        if prior is None or segment_index >= len(prior):
            raise FixtureRunError("catalog_same_as_variant_unresolved")
        entry = by_id.get(prior[segment_index])
    if entry is None:
        raise FixtureRunError("catalog_selector_unresolved")
    return entry


def build_fixture_run_plan(
    registry: FixtureRegistry,
    entries: Sequence[CatalogEntry],
    case_id: str,
    *,
    variant_ids: Sequence[str] | None = None,
) -> FixtureRunPlan:
    """Resolve a case to an exact ordered sequence from a verified manifest."""

    try:
        case = registry.get(case_id)
    except KeyError:
        raise FixtureRunError("fixture_case_unknown") from None
    requested = set(variant_ids or ())
    known = {variant.id for variant in case.variants}
    if requested - known:
        raise FixtureRunError("fixture_variant_unknown")

    if requested and not any(variant.id in requested for variant in case.variants):
        raise FixtureRunError("fixture_variant_missing")

    bound_variants: dict[str, tuple[str, ...]] = {}
    items: list[FixtureRunItem] = []
    for variant in case.variants:
        if variant.plan.mode == "record_only":
            bound_variants[variant.id] = ()
            if not requested or variant.id in requested:
                for repetition in range(1, variant.repetitions + 1):
                    items.append(
                        FixtureRunItem(
                            case_id=case.id,
                            variant_id=variant.id,
                            repetition=repetition,
                            segment_id="record-only",
                            catalog_entry_id=f"record_only_{case.id}_{variant.id}".replace(
                                "-", "_"
                            ),
                        )
                    )
            continue
        resolved = tuple(
            _select_catalog_entry(variant, index, entries, bound_variants)
            for index in range(len(variant.plan.segments))
        )
        bound_variants[variant.id] = tuple(entry.id for entry in resolved)
        if requested and variant.id not in requested:
            continue
        for repetition in range(1, variant.repetitions + 1):
            for segment, entry in zip(variant.plan.segments, resolved):
                items.append(
                    FixtureRunItem(
                        case_id=case.id,
                        variant_id=variant.id,
                        repetition=repetition,
                        segment_id=segment.id,
                        catalog_entry_id=entry.id,
                    )
                )
    return FixtureRunPlan(case=case, items=tuple(items))


class ExactFixtureRunner:
    """Resolve committed fixture truth and execute only verified catalog IDs."""

    def __init__(self, config: WorkerConfig, registry_path: Path):
        self.config = config
        self.registry_path = Path(registry_path)

    def plan(
        self,
        case_id: str,
        *,
        variant_ids: Sequence[str] | None = None,
    ) -> FixtureRunPlan:
        registry = load_fixture_registry(self.registry_path)
        entries = load_manifest(self.config)
        return build_fixture_run_plan(
            registry,
            entries,
            case_id,
            variant_ids=variant_ids,
        )

    def run(
        self,
        case_id: str,
        *,
        variant_ids: Sequence[str] | None = None,
    ) -> tuple[FixtureRunPlan, list[Outcome]]:
        plan = self.plan(case_id, variant_ids=variant_ids)
        if plan.case.capture_primitive.value != "synth_single_app":
            raise FixtureRunError("fixture_capture_primitive_not_supported")
        if not plan.items:
            raise FixtureRunError("fixture_execution_plan_empty")
        worker = Worker(self.config)
        outcomes = worker.run_exact(plan.catalog_entry_ids)
        return plan, outcomes

    def run_and_bundle(
        self,
        case_id: str,
        *,
        bundle_root: Path,
        code_revision: str,
        agent_version: str,
        variant_ids: Sequence[str] | None = None,
        on_prepared: Callable[
            [FixtureRunPlan, Sequence[CatalogEntry]],
            None,
        ]
        | None = None,
    ) -> FixtureExecutionResult:
        from .bundle import write_fixture_bundle
        from .materialize import materialize_fixture_plan

        plan = self.plan(case_id, variant_ids=variant_ids)
        if plan.case.capture_primitive.value == "record_only":
            if on_prepared is not None:
                on_prepared(plan, ())
            durations = []
            variants = {variant.id: variant for variant in plan.case.variants}
            for item in plan.items:
                duration = variants[item.variant_id].plan.idle_seconds
                durations.append((item.catalog_entry_id, duration))
            outcomes = Worker(self.config).run_record_only(durations)
            bundle = write_fixture_bundle(
                plan=plan,
                outcomes=outcomes,
                entries=(),
                output_root=self.config.output_root,
                bundle_root=bundle_root,
                code_revision=code_revision,
                environment=self.config.target_environment,
                agent_version=agent_version,
            )
            return FixtureExecutionResult(
                plan=plan,
                outcomes=tuple(outcomes),
                bundle=bundle,
            )
        if plan.case.capture_primitive.value != "synth_single_app":
            raise FixtureRunError("fixture_capture_primitive_not_supported")
        source_entries = load_manifest(self.config)
        materialized = materialize_fixture_plan(
            config=self.config,
            plan=plan,
            source_entries=source_entries,
        )
        try:
            if on_prepared is not None:
                on_prepared(materialized.plan, materialized.entries)
            worker = Worker(materialized.config)
            outcomes = worker.run_exact(materialized.plan.catalog_entry_ids)
            bundle = write_fixture_bundle(
                plan=materialized.plan,
                outcomes=outcomes,
                entries=materialized.entries,
                output_root=self.config.output_root,
                bundle_root=bundle_root,
                code_revision=code_revision,
                environment=self.config.target_environment,
                agent_version=agent_version,
            )
            return FixtureExecutionResult(
                plan=materialized.plan,
                outcomes=tuple(outcomes),
                bundle=bundle,
            )
        finally:
            materialized.cleanup()
