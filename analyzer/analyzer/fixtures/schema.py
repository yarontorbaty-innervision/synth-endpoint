"""Strict, versioned source contract for Synth workflow-matching fixtures."""

from __future__ import annotations

import re
from enum import Enum
from pathlib import Path
from typing import Annotated, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

REGISTRY_SCHEMA = "innervision-synth-fixture-registry/v1"
CASE_SCHEMA = "innervision-synth-fixture/v1"
SOURCE_REVISION = "workflow-matching-matrix v1.0"
MAX_FIXTURE_BYTES = 2 * 1024 * 1024

SafeId = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"),
]
CaseId = Annotated[str, StringConstraints(pattern=r"^[MLGD][1-6]$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class FixtureSchemaError(ValueError):
    """Raised when a fixture source cannot be safely loaded or validated."""


class StrictModel(BaseModel):
    """Base model that rejects silently ignored fixture truth."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class CapturePrimitive(str, Enum):
    SINGLE_APP = "synth_single_app"
    COMPOSITE = "synth_composite"
    MULTI_IDENTITY = "multi_identity"
    RECORD_ONLY = "record_only"


class Readiness(str, Enum):
    RAW_RECORDABLE = "raw_recordable"
    DETERMINISTIC_WORK_REQUIRED = "deterministic_fixture_work_required"
    RUNTIME_REQUIRED = "runtime_not_implemented"
    MANUAL_TODAY = "manual_or_agent_only_today"


class TruthStatus(str, Enum):
    DRAFT = "draft"
    RATIFIED = "ratified"


class AssertionKind(str, Enum):
    INTENT = "intent"
    COMPOSITIONAL = "compositional"


class AssertionScope(str, Enum):
    WORKFLOW = "workflow"
    SUBGRAPH = "subgraph"
    STEP = "step"


class Verdict(str, Enum):
    EQUIVALENT = "equivalent"
    NOT_EQUIVALENT = "not_equivalent"


class IdentityRole(str, Enum):
    CORE = "core"
    PRELUDE = "prelude"
    EXCURSION = "excursion"


class SourceReference(StrictModel):
    revision: Literal["workflow-matching-matrix v1.0"] = SOURCE_REVISION
    published: Literal["2026-08-18"] = "2026-08-18"
    url: Annotated[str, StringConstraints(pattern=r"^https://app\.notion\.com/p/[0-9a-f]{32}$")]


class CatalogSelector(StrictModel):
    """Deterministic selection from a cryptographically verified worker catalog."""

    entry_id: Optional[SafeId] = None
    index: Optional[int] = Field(default=None, ge=0)
    same_as_variant: Optional[SafeId] = None
    business_profile: Optional[SafeId] = None

    @model_validator(mode="after")
    def exactly_one_primary_selector(self) -> CatalogSelector:
        supplied = sum(
            value is not None
            for value in (self.entry_id, self.index, self.same_as_variant)
        )
        if supplied != 1:
            raise ValueError(
                "catalog selector needs exactly one of entry_id, index, same_as_variant"
            )
        return self


class WorkflowTransform(StrictModel):
    """Allowlisted logical transformations applied to a copied catalog workflow."""

    iterations: Optional[int] = Field(default=None, ge=1, le=100)
    action_order: tuple[SafeId, ...] = ()
    omit_actions: tuple[SafeId, ...] = ()
    duplicate_actions: tuple[SafeId, ...] = ()
    label_override: Optional[
        Annotated[str, StringConstraints(min_length=1, max_length=200)]
    ] = None

    @model_validator(mode="after")
    def distinct_transform_actions(self) -> WorkflowTransform:
        for values, label in (
            (self.action_order, "action_order"),
            (self.omit_actions, "omit_actions"),
            (self.duplicate_actions, "duplicate_actions"),
        ):
            if len(set(values)) != len(values):
                raise ValueError(f"{label} cannot contain duplicates")
        if set(self.omit_actions) & set(self.duplicate_actions):
            raise ValueError("an action cannot be both omitted and duplicated")
        return self


class ExecutionSegment(StrictModel):
    id: SafeId
    app_instance_id: SafeId
    catalog: CatalogSelector
    transform: WorkflowTransform = Field(default_factory=WorkflowTransform)
    action_start: Optional[int] = Field(default=None, ge=0)
    action_end: Optional[int] = Field(default=None, ge=1)
    pause_before_seconds: float = Field(default=0.0, ge=0.0, le=300.0)
    pause_after_seconds: float = Field(default=0.0, ge=0.0, le=300.0)
    identity_role: IdentityRole = IdentityRole.CORE

    @model_validator(mode="after")
    def valid_action_slice(self) -> ExecutionSegment:
        if self.action_start is not None and self.action_end is not None:
            if self.action_start >= self.action_end:
                raise ValueError("action_start must be less than action_end")
        return self


class ExecutionPlan(StrictModel):
    mode: Literal["single_app", "composite", "multi_identity", "record_only"]
    segments: tuple[ExecutionSegment, ...] = ()
    interleave: tuple[SafeId, ...] = ()
    idle_seconds: float = Field(default=0.0, ge=0.0, le=1800.0)

    @model_validator(mode="after")
    def validate_mode(self) -> ExecutionPlan:
        segment_ids = [segment.id for segment in self.segments]
        if len(set(segment_ids)) != len(segment_ids):
            raise ValueError("execution segment ids must be unique")
        if self.mode == "record_only":
            if self.segments or self.interleave or self.idle_seconds <= 0:
                raise ValueError("record_only requires idle_seconds and no segments")
        elif not self.segments:
            raise ValueError("non-record-only execution requires at least one segment")
        if self.mode == "composite":
            app_instances = {segment.app_instance_id for segment in self.segments}
            if len(app_instances) < 2:
                raise ValueError("composite execution requires at least two app instances")
            if not self.interleave or set(self.interleave) != set(segment_ids):
                raise ValueError("composite interleave must reference every segment")
        elif self.interleave:
            raise ValueError("interleave is valid only for composite execution")
        return self


class LogicalStep(StrictModel):
    logical_step_id: SafeId
    node_identity: Annotated[str, StringConstraints(min_length=1, max_length=512)]
    effect_signature: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    identity_role: IdentityRole = IdentityRole.CORE
    rework_of: Optional[SafeId] = None


class FixtureVariant(StrictModel):
    id: SafeId
    label: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    seed: int = Field(ge=0, le=2**31 - 1)
    repetitions: int = Field(default=2, ge=2, le=20)
    principal_role: Optional[SafeId] = None
    plan: ExecutionPlan
    logical_steps: tuple[LogicalStep, ...] = ()

    @model_validator(mode="after")
    def validate_logical_steps(self) -> FixtureVariant:
        ids = [step.logical_step_id for step in self.logical_steps]
        if len(set(ids)) != len(ids):
            raise ValueError("logical_step_id values must be unique within a variant")
        known = set(ids)
        for step in self.logical_steps:
            if step.rework_of is not None and step.rework_of not in known:
                raise ValueError("rework_of must resolve inside the variant")
        return self


class AssertionEndpoint(StrictModel):
    variant: SafeId
    logical_step_ids: tuple[SafeId, ...] = ()


class AllowedAmbiguity(StrictModel):
    verdict: Verdict
    deciding_evidence: Annotated[str, StringConstraints(min_length=1, max_length=2048)]


class Assertion(StrictModel):
    id: SafeId
    kind: AssertionKind
    scope: AssertionScope
    left: AssertionEndpoint
    right: AssertionEndpoint
    verdict: Verdict
    deciding_evidence: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    allowed_ambiguity: tuple[AllowedAmbiguity, ...] = ()
    status: TruthStatus = TruthStatus.RATIFIED


class FixtureCase(StrictModel):
    schema_version: Literal["innervision-synth-fixture/v1"] = CASE_SCHEMA
    id: CaseId
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    source: SourceReference
    capture_primitive: CapturePrimitive
    readiness: Readiness
    truth_status: TruthStatus
    expected_instance_count: int = Field(ge=0, le=20)
    prerequisites: tuple[Annotated[str, StringConstraints(min_length=1, max_length=512)], ...] = ()
    variants: tuple[FixtureVariant, ...] = Field(min_length=1)
    assertions: tuple[Assertion, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_case_truth(self) -> FixtureCase:
        variant_ids = [variant.id for variant in self.variants]
        if len(set(variant_ids)) != len(variant_ids):
            raise ValueError("variant ids must be unique")
        known_variants = set(variant_ids)
        assertion_ids = [assertion.id for assertion in self.assertions]
        if len(set(assertion_ids)) != len(assertion_ids):
            raise ValueError("assertion ids must be unique")
        for assertion in self.assertions:
            for endpoint in (assertion.left, assertion.right):
                if endpoint.variant not in known_variants:
                    raise ValueError("assertion endpoint references an unknown variant")
                logical_ids = {
                    step.logical_step_id
                    for variant in self.variants
                    if variant.id == endpoint.variant
                    for step in variant.logical_steps
                }
                if not set(endpoint.logical_step_ids).issubset(logical_ids):
                    raise ValueError("assertion endpoint references an unknown logical_step_id")
        if self.capture_primitive is CapturePrimitive.RECORD_ONLY:
            if self.expected_instance_count != 0:
                raise ValueError("record-only fixtures must expect zero instances")
            if any(variant.plan.mode != "record_only" for variant in self.variants):
                raise ValueError("record-only fixtures require record-only plans")
        if self.capture_primitive is CapturePrimitive.COMPOSITE:
            if any(variant.plan.mode != "composite" for variant in self.variants):
                raise ValueError("composite fixtures require composite plans")
        if self.capture_primitive is CapturePrimitive.MULTI_IDENTITY:
            principals = {variant.principal_role for variant in self.variants}
            if None in principals or len(principals) < 2:
                raise ValueError("multi-identity fixtures require two principal roles")
            if any(variant.plan.mode != "multi_identity" for variant in self.variants):
                raise ValueError("multi-identity fixtures require multi_identity plans")
        if self.id == "G1" and self.expected_instance_count != 2:
            raise ValueError("G1 must expect exactly two instances")
        if self.id in {"M4", "G2"} and self.expected_instance_count != 1:
            raise ValueError(f"{self.id} must expect exactly one instance")
        if self.id == "D3" and self.expected_instance_count != 0:
            raise ValueError("D3 must expect zero instances")
        return self


class FixtureRegistry(StrictModel):
    schema_version: Literal["innervision-synth-fixture-registry/v1"] = REGISTRY_SCHEMA
    source_revision: Literal["workflow-matching-matrix v1.0"] = SOURCE_REVISION
    cases: tuple[FixtureCase, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_registry(self) -> FixtureRegistry:
        ids = [case.id for case in self.cases]
        if len(set(ids)) != len(ids):
            raise ValueError("fixture case ids must be unique")
        expected = {
            "M1", "M2", "M3", "M4", "M5", "M6",
            "L1", "L2", "L3", "G1", "G2", "D1", "D2", "D3",
        }
        if set(ids) != expected:
            missing = sorted(expected - set(ids))
            extra = sorted(set(ids) - expected)
            raise ValueError(
                "registry must contain exactly the 14 matrix cells; "
                f"missing={missing}, extra={extra}"
            )
        return self

    def get(self, case_id: str) -> FixtureCase:
        for case in self.cases:
            if case.id == case_id:
                return case
        raise KeyError(case_id)


def load_fixture_registry(path: Path) -> FixtureRegistry:
    """Load a bounded, link-free YAML registry with strict schema validation."""

    fixture_path = Path(path)
    if fixture_path.is_symlink() or not fixture_path.is_file():
        raise FixtureSchemaError("fixture_registry_path_invalid")
    try:
        size = fixture_path.stat().st_size
    except OSError:
        raise FixtureSchemaError("fixture_registry_unreadable") from None
    if size <= 0 or size > MAX_FIXTURE_BYTES:
        raise FixtureSchemaError("fixture_registry_size_invalid")
    try:
        raw_text = fixture_path.read_text(encoding="utf-8")
        if re.search(r"(^|\s)[&*][A-Za-z0-9_-]+", raw_text):
            raise FixtureSchemaError("fixture_registry_alias_forbidden")
        raw = yaml.safe_load(raw_text)
    except FixtureSchemaError:
        raise
    except (OSError, UnicodeError, yaml.YAMLError):
        raise FixtureSchemaError("fixture_registry_yaml_invalid") from None
    try:
        return FixtureRegistry.model_validate(raw)
    except ValueError as error:
        raise FixtureSchemaError(f"fixture_registry_schema_invalid: {error}") from None
