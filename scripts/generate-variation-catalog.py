#!/usr/bin/env python3
"""Generate a deterministic, fake-data workflow variation catalog."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ANALYZER_ROOT = REPOSITORY_ROOT / "analyzer"
if str(ANALYZER_ROOT) not in sys.path:
    sys.path.insert(0, str(ANALYZER_ROOT))

from analyzer.variation_catalog import (  # noqa: E402
    DEFAULT_SEED,
    default_example_paths,
    generate_variation_catalog,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Generate seeded workflow variations from local JSON templates. "
            "All generated values come from built-in fake-data pools."
        )
    )
    parser.add_argument(
        "base_workflows",
        metavar="BASE_WORKFLOW",
        nargs="*",
        type=Path,
        help="Base workflow JSON paths; repository examples are used when omitted.",
    )
    parser.add_argument(
        "--base-workflow",
        action="append",
        default=[],
        dest="additional_base_workflows",
        metavar="PATH",
        type=Path,
        help="Additional base workflow path; may be specified more than once.",
    )
    parser.add_argument(
        "--count",
        default=300,
        type=int,
        help="Number of workflows (default: 300).",
    )
    parser.add_argument(
        "--seed",
        default=DEFAULT_SEED,
        type=int,
        help="Deterministic integer seed.",
    )
    parser.add_argument(
        "--output",
        default=Path("variation-catalog"),
        metavar="DIR",
        type=Path,
        help="Catalog output directory (default: ./variation-catalog).",
    )
    apps = parser.add_mutually_exclusive_group()
    apps.add_argument(
        "--apps",
        action="store_true",
        dest="materialize_apps",
        help="Generate Electron source for every workflow (required by the rotator).",
    )
    apps.add_argument(
        "--no-apps",
        action="store_false",
        dest="materialize_apps",
        help="Generate workflows only (the default).",
    )
    parser.set_defaults(materialize_apps=False)
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--count must be at least 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    requested_paths = [*args.base_workflows, *args.additional_base_workflows]
    base_paths = requested_paths or list(default_example_paths())
    try:
        manifest = generate_variation_catalog(
            args.output,
            count=args.count,
            seed=args.seed,
            base_workflow_paths=base_paths,
            materialize_apps=args.materialize_apps,
        )
    except (FileExistsError, FileNotFoundError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    output = args.output.expanduser().resolve()
    mode = "workflows and Electron source apps" if args.materialize_apps else "workflows only"
    print(f"Generated {manifest['count']} {mode}.")
    print(f"Manifest: {output / 'manifest.json'}")
    print(f"Catalog SHA-256: {manifest['catalog_sha256']}")
    if not args.materialize_apps:
        print("Run again with --apps before using scripts/windows-synth-24x7.ps1.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
