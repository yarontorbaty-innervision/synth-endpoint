"""Workflow-matching fixture contracts and execution support."""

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
from .runner import (
    ExactFixtureRunner,
    FixtureRunError,
    FixtureRunItem,
    FixtureRunPlan,
    build_fixture_run_plan,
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
    "FixtureRunError",
    "FixtureRunItem",
    "FixtureRunPlan",
    "TruthStatus",
    "Verdict",
    "build_fixture_run_plan",
    "load_fixture_registry",
]
