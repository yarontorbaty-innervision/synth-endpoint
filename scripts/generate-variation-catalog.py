#!/usr/bin/env python3
"""Generate a deterministic invented-data workflow variation catalog."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ANALYZER_ROOT = REPOSITORY_ROOT / "analyzer"
if str(ANALYZER_ROOT) not in sys.path:
    sys.path.insert(0, str(ANALYZER_ROOT))

from analyzer.catalog_enrichment import (  # noqa: E402
    DEFAULT_ENRICHMENT_BATCH_SIZE,
    DEFAULT_ENRICHMENT_MAX_USD,
    DEFAULT_ENRICHMENT_MODEL,
    DEFAULT_MAX_REQUESTS,
    DEFAULT_MAX_SLOTS,
    DEFAULT_MAX_SLOTS_PER_WORKFLOW,
    EnrichmentConfig,
    default_enrichment_cache_dir,
)
from analyzer.variation_catalog import (  # noqa: E402
    DEFAULT_SEED,
    default_example_paths,
    generate_variation_catalog,
    plan_variation_catalog,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Generate seeded workflow variations from local JSON templates. "
            "Values use built-in invented-data pools unless bounded generation-time "
            "Gemini enrichment is explicitly enabled."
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
    parser.add_argument(
        "--enrich",
        action="store_true",
        help=(
            "Enable bounded Gemini realism enrichment during catalog generation only. "
            "GEMINI_API_KEY must come from the environment."
        ),
    )
    parser.add_argument(
        "--enrichment-model",
        default=DEFAULT_ENRICHMENT_MODEL,
        metavar="MODEL",
        help=f"Gemini enrichment model (default: {DEFAULT_ENRICHMENT_MODEL}).",
    )
    parser.add_argument(
        "--enrichment-cache",
        default=None,
        metavar="DIR",
        type=Path,
        help=f"Disk cache directory (default: {default_enrichment_cache_dir()}).",
    )
    parser.add_argument(
        "--enrichment-max-usd",
        default=DEFAULT_ENRICHMENT_MAX_USD,
        metavar="USD",
        type=float,
        help=f"Maximum reserved enrichment spend (default: {DEFAULT_ENRICHMENT_MAX_USD}).",
    )
    parser.add_argument(
        "--enrichment-batch-size",
        default=DEFAULT_ENRICHMENT_BATCH_SIZE,
        metavar="SLOTS",
        type=int,
        help=f"Visible-string slots per request (default: {DEFAULT_ENRICHMENT_BATCH_SIZE}).",
    )
    parser.add_argument(
        "--enrichment-max-requests",
        default=DEFAULT_MAX_REQUESTS,
        metavar="COUNT",
        type=int,
        help=f"Maximum model requests (default: {DEFAULT_MAX_REQUESTS}).",
    )
    parser.add_argument(
        "--enrichment-max-slots",
        default=DEFAULT_MAX_SLOTS,
        metavar="COUNT",
        type=int,
        help=f"Maximum visible slots across the catalog (default: {DEFAULT_MAX_SLOTS}).",
    )
    parser.add_argument(
        "--enrichment-max-slots-per-workflow",
        default=DEFAULT_MAX_SLOTS_PER_WORKFLOW,
        metavar="COUNT",
        type=int,
        help=(
            f"Maximum visible slots in one workflow (default: {DEFAULT_MAX_SLOTS_PER_WORKFLOW})."
        ),
    )
    parser.add_argument(
        "--dry-run",
        "--plan",
        action="store_true",
        dest="enrichment_plan",
        help=(
            "Print a read-only enrichment slot/cache/cost plan; write nothing and make "
            "no model calls."
        ),
    )
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--count must be at least 1")
    if args.enrichment_max_usd < 0:
        parser.error("--enrichment-max-usd must be non-negative")
    if args.enrichment_max_requests < 1:
        parser.error("--enrichment-max-requests must be at least 1")
    if args.enrichment_max_slots < 1:
        parser.error("--enrichment-max-slots must be at least 1")
    if args.enrichment_max_slots_per_workflow < 1:
        parser.error("--enrichment-max-slots-per-workflow must be at least 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    requested_paths = [*args.base_workflows, *args.additional_base_workflows]
    base_paths = requested_paths or list(default_example_paths())
    enrichment_config = None
    if args.enrich or args.enrichment_plan:
        enrichment_kwargs = {
            "batch_size": args.enrichment_batch_size,
            "max_usd": args.enrichment_max_usd,
            "max_requests": args.enrichment_max_requests,
            "max_slots": args.enrichment_max_slots,
            "max_slots_per_workflow": args.enrichment_max_slots_per_workflow,
            "model": args.enrichment_model,
        }
        if args.enrichment_cache is not None:
            enrichment_kwargs["cache_dir"] = args.enrichment_cache
        try:
            enrichment_config = EnrichmentConfig(**enrichment_kwargs)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2

    if args.enrichment_plan:
        try:
            plan = plan_variation_catalog(
                count=args.count,
                seed=args.seed,
                base_workflow_paths=base_paths,
                enrichment_config=enrichment_config,
            )
        except (FileNotFoundError, OSError, ValueError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        print(json.dumps(plan, indent=2, sort_keys=True))
        return 0

    try:
        manifest = generate_variation_catalog(
            args.output,
            count=args.count,
            seed=args.seed,
            base_workflow_paths=base_paths,
            materialize_apps=args.materialize_apps,
            enrichment_config=enrichment_config,
        )
    except (FileExistsError, FileNotFoundError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    output = args.output.expanduser().resolve()
    mode = "workflows and Electron source apps" if args.materialize_apps else "workflows only"
    print(f"Generated {manifest['count']} {mode}.")
    print(f"Manifest: {output / 'manifest.json'}")
    print(f"Catalog SHA-256: {manifest['catalog_sha256']}")
    if args.enrich:
        enrichment = manifest["enrichment"]
        print(
            "Enrichment: "
            f"{enrichment['status']} "
            f"({enrichment['calls']} calls, {enrichment['cache_hits']} cache hits, "
            f"{enrichment['model_success_batches']} model batches, "
            f"{enrichment['fallback_batches']} fallback batches, "
            f"${enrichment['cost_usd']:.8f})"
        )
    if not args.materialize_apps:
        print("Run again with --apps before using scripts/windows-synth-24x7.ps1.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
