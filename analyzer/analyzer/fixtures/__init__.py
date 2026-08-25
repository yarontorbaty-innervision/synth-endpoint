"""Workflow-matching fixture contracts and execution support."""

from .bundle import FixtureBundle, write_fixture_bundle
from .materialize import MaterializedFixture, materialize_fixture_plan
from .runner import (
    ExactFixtureRunner,
    FixtureExecutionResult,
    FixtureRunError,
    FixtureRunItem,
    FixtureRunPlan,
    build_fixture_run_plan,
)
from .schema import (
    Assertion,
    AssertionKind,
    AssertionScope,
    CapturePrimitive,
    FixtureCase,
    FixtureRegistry,
    FixtureSchemaError,
    TruthStatus,
    Verdict,
    load_fixture_registry,
)

__all__ = [
    "Assertion",
    "AssertionKind",
    "AssertionScope",
    "CapturePrimitive",
    "FixtureCase",
    "FixtureRegistry",
    "FixtureSchemaError",
    "ExactFixtureRunner",
    "FixtureExecutionResult",
    "FixtureRunError",
    "FixtureRunItem",
    "FixtureRunPlan",
    "FixtureBundle",
    "MaterializedFixture",
    "TruthStatus",
    "Verdict",
    "build_fixture_run_plan",
    "load_fixture_registry",
    "materialize_fixture_plan",
    "write_fixture_bundle",
]
