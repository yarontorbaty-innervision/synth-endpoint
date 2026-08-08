"""
Command-line interface for the Innervision Analyzer.
"""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import nullcontext, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any, Optional

import click

from analyzer.config import AnalyzerConfig
from analyzer.pipeline import AnalysisPipeline
from analyzer.variation_catalog import (
    CANONICAL_PHASE_ZERO_CATALOG_COUNT,
    DEFAULT_ENTRY_WEIGHT,
    DEFAULT_SEED,
    DEFAULT_TARGET_ENVIRONMENTS,
)


@click.group()
@click.version_option(version="0.1.0")
def main():
    """Innervision Analyzer - Extract workflows from screen recordings."""
    pass


@main.group()
def catalog() -> None:
    """Build immutable deterministic workflow catalogs."""


def _catalog_cli_summary(
    result: dict[str, Any],
    *,
    output: Path,
    dry_run: bool,
) -> dict[str, Any]:
    enrichment = result.get("enrichment")
    if not isinstance(enrichment, dict):
        enrichment = {}
    entries = result.get("entries")
    first_entry = entries[0] if isinstance(entries, list) and entries else {}
    expected_duration = result["total_expected_duration_seconds"]
    summary = {
        "algorithm_version": result["algorithm_version"],
        "cache_hits": enrichment.get("cache_hits", 0),
        "catalog_format": result["catalog_format"],
        "catalog_sha256": None if dry_run else result["catalog_sha256"],
        "count": result["count"],
        "dry_run": dry_run,
        "duration_estimate_phase": "pre_enrichment" if dry_run else "final",
        "enrichment_enabled": enrichment.get("enabled", False),
        "enrichment_status": enrichment.get("status", "disabled"),
        "fallback_batches": enrichment.get("fallback_batches", 0),
        "manifest": None if dry_run else str(output / "manifest.json"),
        "materialized_apps": result["materialized_apps"],
        "model": enrichment.get("model"),
        "model_calls": enrichment.get("calls", 0),
        "output": str(output),
        "projected_batches": enrichment.get("batches", 0),
        "projected_calls": enrichment.get("projected_calls", 0),
        "reserved_max_usd": enrichment.get("reserved_max_usd", 0.0),
        "slots": enrichment.get("slots", 0),
        "status": "planned" if dry_run else "built",
        "target_environments": result["target_environments"],
        "total_expected_duration_seconds": expected_duration,
        "weight": first_entry.get("weight", result.get("weight")),
    }
    if dry_run:
        summary["pre_enrichment_total_expected_duration_seconds"] = expected_duration
    return summary


def _format_catalog_cli_summary(summary: dict[str, Any]) -> str:
    action = "Catalog build plan (dry run)" if summary["dry_run"] else "Built immutable catalog"
    duration_label = (
        "Pre-enrichment expected duration"
        if summary["dry_run"]
        else "Expected duration"
    )
    lines = [
        action,
        f"Output: {summary['output']}",
        f"Workflows: {summary['count']}",
        f"Electron apps: {'yes' if summary['materialized_apps'] else 'no'}",
        f"Target environments: {', '.join(summary['target_environments'])}",
        f"Entry weight: {summary['weight']}",
        f"{duration_label}: {summary['total_expected_duration_seconds']} seconds total",
    ]
    if summary["dry_run"]:
        if summary["enrichment_enabled"]:
            lines.extend(
                [
                    f"Enrichment model: {summary['model']}",
                    f"Enrichment slots: {summary['slots']}",
                    (
                        "Enrichment batches: "
                        f"{summary['projected_batches']} projected, "
                        f"{summary['cache_hits']} cache hits, "
                        f"{summary['projected_calls']} projected calls, "
                        f"{summary['fallback_batches']} fallback"
                    ),
                    f"Reserved maximum cost: ${summary['reserved_max_usd']:.8f}",
                    f"Enrichment status: {summary['enrichment_status']}",
                ]
            )
        else:
            lines.append("Enrichment: disabled")
        lines.append("No files were written and no model calls were made.")
    else:
        lines.extend(
            [
                (
                    f"Enrichment: {summary['enrichment_status']} "
                    f"({summary['model_calls']} model calls)"
                ),
                f"Manifest: {summary['manifest']}",
                f"Catalog SHA-256: {summary['catalog_sha256']}",
            ]
        )
    return "\n".join(lines)


@catalog.command("build")
@click.option(
    "--output",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("variation-catalog"),
    show_default=True,
    help="New catalog directory; an existing path is never replaced.",
)
@click.option(
    "--count",
    type=click.IntRange(min=1),
    default=CANONICAL_PHASE_ZERO_CATALOG_COUNT,
    show_default=True,
    help="Number of workflow variations; larger values are explicit stress/rotation builds.",
)
@click.option(
    "--seed",
    type=int,
    default=DEFAULT_SEED,
    show_default=True,
    help="Deterministic catalog seed.",
)
@click.option(
    "--base-workflow",
    "base_workflow_paths",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    multiple=True,
    help="Base workflow JSON; repeat to provide multiple templates.",
)
@click.option(
    "--apps/--no-apps",
    "materialize_apps",
    default=False,
    show_default=True,
    help="Materialize an Electron source app for every workflow.",
)
@click.option(
    "--enrich/--no-enrich",
    default=False,
    show_default=True,
    help="Enable bounded generation-time Gemini enrichment.",
)
@click.option(
    "--model",
    type=str,
    default=None,
    help="Priced Gemini enrichment model; credentials remain environment-only.",
)
@click.option(
    "--budget",
    type=click.FloatRange(min=0.0),
    default=None,
    metavar="USD",
    help="Maximum reserved enrichment spend in USD.",
)
@click.option(
    "--cache",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Content-addressed enrichment cache directory.",
)
@click.option(
    "--target-environment",
    "target_environments",
    type=str,
    multiple=True,
    default=DEFAULT_TARGET_ENVIRONMENTS,
    show_default=True,
    help="Allowed target environment; repeat for additional environments.",
)
@click.option(
    "--weight",
    type=click.FloatRange(min=0.0, min_open=True),
    default=DEFAULT_ENTRY_WEIGHT,
    show_default=True,
    help="Positive scheduling weight assigned to every entry.",
)
@click.option(
    "--dry-run",
    "--plan",
    is_flag=True,
    help="Print a read-only plan without files, cache writes, or model calls.",
)
@click.option("--json", "json_output", is_flag=True, help="Emit a JSON summary.")
def catalog_build(
    output: Path,
    count: int,
    seed: int,
    base_workflow_paths: tuple[Path, ...],
    materialize_apps: bool,
    enrich: bool,
    model: str | None,
    budget: float | None,
    cache: Path | None,
    target_environments: tuple[str, ...],
    weight: float,
    dry_run: bool,
    json_output: bool,
) -> None:
    """Plan or atomically publish one immutable catalog."""

    from analyzer.catalog_enrichment import EnrichmentConfig
    from analyzer.variation_catalog import (
        generate_variation_catalog,
        plan_variation_catalog,
        validate_catalog_output_cache_separation,
    )

    if not enrich and any(value is not None for value in (model, budget, cache)):
        raise click.ClickException("--model, --budget, and --cache require --enrich.")

    enrichment_config = None
    if enrich:
        enrichment_options: dict[str, Any] = {}
        if model is not None:
            enrichment_options["model"] = model
        if budget is not None:
            enrichment_options["max_usd"] = budget
        if cache is not None:
            enrichment_options["cache_dir"] = cache
        try:
            enrichment_config = EnrichmentConfig(**enrichment_options)
        except ValueError as error:
            raise click.ClickException(str(error)) from error

    resolved_output = output.expanduser().resolve()
    try:
        if enrichment_config is not None:
            validate_catalog_output_cache_separation(
                resolved_output,
                enrichment_config.cache_dir,
            )
        output_context = redirect_stdout(StringIO()) if json_output else nullcontext()
        with output_context:
            if dry_run:
                result = plan_variation_catalog(
                    count=count,
                    seed=seed,
                    base_workflow_paths=base_workflow_paths or None,
                    enrichment_config=enrichment_config,
                    materialize_apps=materialize_apps,
                    target_environments=target_environments,
                    weight=weight,
                )
            else:
                result = generate_variation_catalog(
                    resolved_output,
                    count=count,
                    seed=seed,
                    base_workflow_paths=base_workflow_paths or None,
                    materialize_apps=materialize_apps,
                    enrichment_config=enrichment_config,
                    target_environments=target_environments,
                    weight=weight,
                    immutable_output=True,
                )
    except (FileExistsError, FileNotFoundError, OSError, ValueError) as error:
        raise click.ClickException(str(error)) from error

    summary = _catalog_cli_summary(result, output=resolved_output, dry_run=dry_run)
    click.echo(
        json.dumps(summary, sort_keys=True)
        if json_output
        else _format_catalog_cli_summary(summary)
    )


@main.group()
def worker() -> None:
    """Run the fail-closed self-healing workflow worker."""


def _worker_cli_summary(
    outcomes: list[Any],
    *,
    output_root: Path,
    stop_marker: Path,
    max_rotations: int,
) -> dict[str, Any]:
    statuses = []
    rotations = set()
    final_status_by_rotation: dict[int, str] = {}
    for outcome in outcomes:
        status = getattr(outcome, "status", "unknown")
        normalized_status = str(getattr(status, "value", status))
        statuses.append(normalized_status)
        rotation = getattr(outcome, "rotation", None)
        if isinstance(rotation, int):
            rotations.add(rotation)
            final_status_by_rotation[rotation] = normalized_status
    completed = (
        len(rotations) == max_rotations
        and max_rotations > 0
        and all(status == "success" for status in final_status_by_rotation.values())
    )
    return {
        "attempts": len(outcomes),
        "failed": statuses.count("failed"),
        "max_rotations": max_rotations,
        "output_root": str(output_root),
        "rotations": len(rotations),
        "status": "completed" if completed else "failed",
        "stop_marker": str(stop_marker),
        "stopped": statuses.count("stopped"),
        "success": statuses.count("success"),
        "timeout": statuses.count("timeout"),
    }


def _format_worker_cli_summary(summary: dict[str, Any]) -> str:
    outcome = "completed" if summary["status"] == "completed" else "failed"
    return "\n".join(
        [
            (
                f"Worker run {outcome}: {summary['rotations']}/{summary['max_rotations']} "
                f"rotations, {summary['attempts']} attempts."
            ),
            (
                f"Outcomes: success={summary['success']}, failed={summary['failed']}, "
                f"timeout={summary['timeout']}, stopped={summary['stopped']}"
            ),
            f"Output: {summary['output_root']}",
            f"STOP marker: {summary['stop_marker']}",
        ]
    )


@worker.command("run")
@click.option(
    "--catalog-root",
    type=click.Path(file_okay=False, path_type=Path),
    required=True,
    help="Immutable generated catalog root.",
)
@click.option(
    "--output-root",
    type=click.Path(file_okay=False, path_type=Path),
    required=True,
    help="Worker telemetry, checkpoint, and run-artifact directory.",
)
@click.option(
    "--manifest",
    "--manifest-path",
    "manifest_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Catalog manifest path; relative paths are resolved under the catalog root.",
)
@click.option(
    "--electron-executable",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="Shared Electron executable used to launch generated source apps.",
)
@click.option(
    "--desktop-executable",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    envvar="SYNTH_DESKTOP_EXECUTABLE",
    help="Innervision Desktop executable (or set SYNTH_DESKTOP_EXECUTABLE).",
)
@click.option(
    "--target-environment",
    type=str,
    required=True,
    help="Deployment environment that every selected catalog entry must allow.",
)
@click.option(
    "--playback-mode",
    type=click.Choice(["deterministic", "verified"]),
    default="deterministic",
    show_default=True,
    help="Local deterministic playback or sampled Gemini verification.",
)
@click.option(
    "--gemini-model",
    type=str,
    default=None,
    help="Gemini model ID required by verified mode; GEMINI_API_KEY stays environment-only.",
)
@click.option(
    "--verify-sample-rate",
    type=click.FloatRange(min=0.0, max=1.0),
    default=0.10,
    show_default=True,
    help="Fraction of eligible actions verified in verified mode.",
)
@click.option(
    "--random-seed",
    type=click.IntRange(min=0),
    default=1,
    show_default=True,
    help="Deterministic scenario-selection and cooldown seed.",
)
@click.option(
    "--recent-history-count",
    type=click.IntRange(min=0),
    default=12,
    show_default=True,
    help="Recent scenario IDs excluded when alternatives are eligible.",
)
@click.option(
    "--max-attempts-per-scenario",
    type=click.IntRange(min=1),
    default=3,
    show_default=True,
    help="Maximum attempts in one selected scenario rotation.",
)
@click.option(
    "--retry-backoff-initial-seconds",
    type=click.FloatRange(min=0.0),
    default=1.0,
    show_default=True,
    help="Initial retry backoff.",
)
@click.option(
    "--retry-backoff-max-seconds",
    type=click.FloatRange(min=0.0, min_open=True),
    default=30.0,
    show_default=True,
    help="Maximum exponential retry backoff.",
)
@click.option(
    "--quarantine-after-failures",
    type=click.IntRange(min=1),
    default=3,
    show_default=True,
    help="Consecutive failed rotations before scenario quarantine.",
)
@click.option(
    "--quarantine-seconds",
    type=click.FloatRange(min=0.0),
    default=900.0,
    show_default=True,
    help="Scenario quarantine duration.",
)
@click.option(
    "--completion-timeout-multiplier",
    type=click.FloatRange(min=0.0, min_open=True),
    default=2.0,
    show_default=True,
    help="Multiplier applied to each catalog duration estimate.",
)
@click.option(
    "--completion-grace-seconds",
    type=click.FloatRange(min=0.0),
    default=30.0,
    show_default=True,
    help="Grace added to each estimated completion deadline.",
)
@click.option(
    "--max-completion-seconds",
    type=click.FloatRange(min=0.0, min_open=True),
    default=3600.0,
    show_default=True,
    help="Hard cap for one attempt completion deadline.",
)
@click.option(
    "--poll-interval-seconds",
    type=click.FloatRange(min=0.0, min_open=True),
    default=0.5,
    show_default=True,
    help="Process, deadline, and STOP polling interval.",
)
@click.option(
    "--heartbeat-interval-seconds",
    type=click.FloatRange(min=0.0, min_open=True),
    default=15.0,
    show_default=True,
    help="Maximum interval between worker heartbeat records.",
)
@click.option(
    "--cooldown-min-seconds",
    type=click.FloatRange(min=0.0),
    default=30.0,
    show_default=True,
    help="Minimum cooldown between rotations.",
)
@click.option(
    "--cooldown-max-seconds",
    type=click.FloatRange(min=0.0),
    default=90.0,
    show_default=True,
    help="Maximum cooldown between rotations.",
)
@click.option(
    "--process-termination-grace-seconds",
    type=click.FloatRange(min=0.0, min_open=True),
    default=5.0,
    show_default=True,
    help="Grace before forcefully terminating a child process tree.",
)
@click.option(
    "--desktop-startup-stability-seconds",
    type=click.FloatRange(min=0.0),
    default=10.0,
    show_default=True,
    help="Required healthy Desktop startup or reuse window.",
)
@click.option(
    "--retention-max-age-seconds",
    type=click.FloatRange(min=0.0),
    default=604800.0,
    show_default=True,
    help="Maximum retained run-artifact age.",
)
@click.option(
    "--retention-max-bytes",
    type=click.IntRange(min=0),
    default=20 * 1024 * 1024 * 1024,
    show_default=True,
    help="Maximum retained run-artifact bytes.",
)
@click.option(
    "--playback-speed",
    type=click.FloatRange(min=0.0, min_open=True),
    default=1.0,
    show_default=True,
    help="Orchestrator playback speed multiplier.",
)
@click.option(
    "--behavior-profile",
    type=str,
    default="normal",
    show_default=True,
    help="Orchestrator human-behavior profile.",
)
@click.option(
    "--max-rotations",
    type=click.IntRange(min=0),
    default=None,
    help="Stop after this many rotations; omit to run until the STOP marker appears.",
)
@click.option(
    "--stop-marker",
    "--stop-path",
    "stop_marker",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Operator-created graceful STOP marker (default: OUTPUT_ROOT/STOP).",
)
@click.option(
    "--min-free-gb",
    type=click.FloatRange(min=0.0),
    default=10.0,
    show_default=True,
    help="Required free space on the output volume in GiB.",
)
@click.option(
    "--min-display-width",
    type=click.IntRange(min=1),
    default=1920,
    show_default=True,
    help="Required primary-display width in pixels.",
)
@click.option(
    "--min-display-height",
    type=click.IntRange(min=1),
    default=1080,
    show_default=True,
    help="Required primary-display height in pixels.",
)
@click.option(
    "--target-auth-url",
    type=str,
    default=None,
    envvar="SYNTH_TARGET_AUTH_URL",
    help="Optional HTTPS auth probe URL (or set SYNTH_TARGET_AUTH_URL).",
)
@click.option(
    "--target-auth-token-env",
    type=str,
    default="SYNTH_TARGET_AUTH_TOKEN",
    show_default=True,
    help="Environment-variable name containing the target bearer token; never the token value.",
)
@click.option(
    "--preflight-timeout-seconds",
    "--probe-timeout-seconds",
    "preflight_timeout_seconds",
    type=click.FloatRange(min=0.0, min_open=True),
    default=5.0,
    show_default=True,
    help="Timeout for each optional HTTP preflight probe.",
)
@click.option("--json", "json_output", is_flag=True, help="Emit a bounded-run JSON summary.")
def worker_run(
    catalog_root: Path,
    output_root: Path,
    manifest_path: Path | None,
    electron_executable: Path,
    desktop_executable: Path,
    target_environment: str,
    playback_mode: str,
    gemini_model: str | None,
    verify_sample_rate: float,
    random_seed: int,
    recent_history_count: int,
    max_attempts_per_scenario: int,
    retry_backoff_initial_seconds: float,
    retry_backoff_max_seconds: float,
    quarantine_after_failures: int,
    quarantine_seconds: float,
    completion_timeout_multiplier: float,
    completion_grace_seconds: float,
    max_completion_seconds: float,
    poll_interval_seconds: float,
    heartbeat_interval_seconds: float,
    cooldown_min_seconds: float,
    cooldown_max_seconds: float,
    process_termination_grace_seconds: float,
    desktop_startup_stability_seconds: float,
    retention_max_age_seconds: float,
    retention_max_bytes: int,
    playback_speed: float,
    behavior_profile: str,
    max_rotations: int | None,
    stop_marker: Path | None,
    min_free_gb: float,
    min_display_width: int,
    min_display_height: int,
    target_auth_url: str | None,
    target_auth_token_env: str,
    preflight_timeout_seconds: float,
    json_output: bool,
) -> None:
    """Run continuously until STOP, or print a summary after a bounded run."""

    from analyzer.preflight import PreflightConfig
    from analyzer.worker import Worker, WorkerConfig, WorkerError

    if playback_mode == "deterministic" and gemini_model is not None:
        raise click.ClickException("--gemini-model requires --playback-mode verified.")

    try:
        preflight_config = PreflightConfig(
            disk_path=output_root,
            minimum_free_gb=min_free_gb,
            minimum_display_width=min_display_width,
            minimum_display_height=min_display_height,
            desktop_executable=desktop_executable,
            target_auth_url=target_auth_url,
            target_auth_token_env=target_auth_token_env,
            timeout_seconds=preflight_timeout_seconds,
        )
        config = WorkerConfig(
            catalog_root=catalog_root,
            output_root=output_root,
            manifest_path=manifest_path,
            electron_executable=electron_executable,
            desktop_executable=desktop_executable,
            target_environment=target_environment,
            preflight_config=preflight_config,
            stop_marker=stop_marker,
            playback_mode=playback_mode,
            gemini_model=gemini_model,
            random_seed=random_seed,
            recent_history_count=recent_history_count,
            max_attempts_per_scenario=max_attempts_per_scenario,
            retry_backoff_initial_seconds=retry_backoff_initial_seconds,
            retry_backoff_max_seconds=retry_backoff_max_seconds,
            quarantine_after_failures=quarantine_after_failures,
            quarantine_seconds=quarantine_seconds,
            completion_timeout_multiplier=completion_timeout_multiplier,
            completion_grace_seconds=completion_grace_seconds,
            max_completion_seconds=max_completion_seconds,
            poll_interval_seconds=poll_interval_seconds,
            heartbeat_interval_seconds=heartbeat_interval_seconds,
            cooldown_min_seconds=cooldown_min_seconds,
            cooldown_max_seconds=cooldown_max_seconds,
            process_termination_grace_seconds=process_termination_grace_seconds,
            desktop_startup_stability_seconds=desktop_startup_stability_seconds,
            retention_max_age_seconds=retention_max_age_seconds,
            retention_max_bytes=retention_max_bytes,
            playback_speed=playback_speed,
            behavior_profile=behavior_profile,
            verify_sample_rate=verify_sample_rate,
            max_rotations=max_rotations,
        )
        outcomes = Worker(config).run()
    except ValueError as error:
        raise click.ClickException(str(error)) from None
    except WorkerError as error:
        raise click.ClickException(error.reason) from None

    if max_rotations is not None:
        summary = _worker_cli_summary(
            outcomes,
            output_root=config.output_root,
            stop_marker=config.resolved_stop_marker,
            max_rotations=max_rotations,
        )
        click.echo(
            json.dumps(summary, sort_keys=True)
            if json_output
            else _format_worker_cli_summary(summary)
        )
        if summary["status"] != "completed":
            raise click.exceptions.Exit(1)


@main.command()
@click.option(
    "--disk-path",
    type=click.Path(path_type=Path),
    default=".",
    show_default=True,
    help="Filesystem path whose free space must be checked.",
)
@click.option(
    "--min-free-gb",
    type=click.FloatRange(min=0.0),
    default=10.0,
    show_default=True,
    help="Required free disk space in GiB.",
)
@click.option(
    "--min-display-width",
    type=click.IntRange(min=1),
    default=1920,
    show_default=True,
    help="Required primary-display width in pixels.",
)
@click.option(
    "--min-display-height",
    type=click.IntRange(min=1),
    default=1080,
    show_default=True,
    help="Required primary-display height in pixels.",
)
@click.option(
    "--desktop-executable",
    type=click.Path(path_type=Path),
    envvar="SYNTH_DESKTOP_EXECUTABLE",
    help="Innervision Desktop executable (or set SYNTH_DESKTOP_EXECUTABLE).",
)
@click.option(
    "--target-auth-url",
    type=str,
    envvar="SYNTH_TARGET_AUTH_URL",
    help="Optional HTTPS auth probe URL (or set SYNTH_TARGET_AUTH_URL).",
)
@click.option(
    "--target-auth-token-env",
    type=str,
    default="SYNTH_TARGET_AUTH_TOKEN",
    show_default=True,
    help="Name of the environment variable containing the target bearer token.",
)
@click.option(
    "--provider",
    type=click.Choice(["ollama", "openai", "gemini"]),
    default=None,
    help="Optional provider whose model availability must be checked.",
)
@click.option(
    "--model",
    type=str,
    default=None,
    help="Provider model to check (defaults to the provider's supported default).",
)
@click.option(
    "--ollama-host",
    type=str,
    envvar="OLLAMA_HOST",
    default=None,
    help="Optional Ollama host URL (or set OLLAMA_HOST).",
)
@click.option(
    "--timeout",
    "timeout_seconds",
    type=click.FloatRange(min=0.1),
    default=5.0,
    show_default=True,
    help="HTTP probe timeout in seconds.",
)
@click.option("--json", "json_output", is_flag=True, help="Emit machine-readable JSON.")
def preflight(
    disk_path: Path,
    min_free_gb: float,
    min_display_width: int,
    min_display_height: int,
    desktop_executable: Path | None,
    target_auth_url: str | None,
    target_auth_token_env: str,
    provider: str | None,
    model: str | None,
    ollama_host: str | None,
    timeout_seconds: float,
    json_output: bool,
):
    """Fail closed unless required host, auth, and provider probes pass."""
    from analyzer.preflight import (
        PreflightConfig,
        Provider,
        format_human_report,
        run_preflight,
    )

    report = run_preflight(
        PreflightConfig(
            disk_path=disk_path,
            minimum_free_gb=min_free_gb,
            minimum_display_width=min_display_width,
            minimum_display_height=min_display_height,
            desktop_executable=desktop_executable,
            target_auth_url=target_auth_url,
            target_auth_token_env=target_auth_token_env,
            provider=Provider(provider) if provider else None,
            model=model,
            timeout_seconds=timeout_seconds,
            ollama_host=ollama_host,
        )
    )
    click.echo(report.to_json() if json_output else format_human_report(report))
    if not report.passed:
        raise click.exceptions.Exit(1)


@main.command()
@click.option(
    "--input", "-i",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to input video file"
)
@click.option(
    "--output", "-o",
    type=click.Path(path_type=Path),
    required=True,
    help="Path to output workflow definition file"
)
@click.option(
    "--config", "-c",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Path to configuration file"
)
@click.option(
    "--format", "-f",
    type=click.Choice(["json", "yaml"]),
    default="json",
    help="Output format for workflow definition"
)
@click.option(
    "--verbose", "-v",
    is_flag=True,
    help="Enable verbose output"
)
def analyze(
    input: Path,
    output: Path,
    config: Optional[Path],
    format: str,
    verbose: bool
):
    """Analyze a video recording and extract workflow definition."""
    click.echo(f"🎬 Analyzing video: {input}")
    
    # Load configuration
    analyzer_config = AnalyzerConfig.from_file(config) if config else AnalyzerConfig()
    
    # Run analysis pipeline
    pipeline = AnalysisPipeline(config=analyzer_config, verbose=verbose)
    workflow = pipeline.process(input)
    
    # Export workflow
    workflow.export(output, format=format)
    
    click.echo(f"✅ Workflow exported to: {output}")
    click.echo(f"   - {len(workflow.screens)} screens detected")
    click.echo(f"   - {len(workflow.actions)} actions captured")


@main.command()
@click.option(
    "--input", "-i",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to input video file"
)
@click.option(
    "--output-dir", "-o",
    type=click.Path(path_type=Path),
    required=True,
    help="Directory to save extracted frames"
)
@click.option(
    "--fps", "-r",
    type=float,
    default=None,
    help="Frames per second to extract (e.g., 30 for 30 FPS)"
)
@click.option(
    "--interval", "-n",
    type=float,
    default=None,
    help="Interval between frames in seconds (alternative to --fps)"
)
def extract_frames(
    input: Path,
    output_dir: Path,
    fps: Optional[float],
    interval: Optional[float]
):
    """Extract frames from a video at regular intervals or specific FPS."""
    from analyzer.extractors.frame_extractor import FrameExtractor
    from analyzer.config import FrameExtractionConfig
    
    # Determine extraction rate
    if fps is not None:
        config = FrameExtractionConfig(fps=fps)
        click.echo(f"🎞️  Extracting frames at {fps} FPS from: {input}")
    elif interval is not None:
        config = FrameExtractionConfig(interval=interval)
        click.echo(f"🎞️  Extracting frames every {interval}s from: {input}")
    else:
        config = FrameExtractionConfig(fps=30)  # Default to 30 FPS
        click.echo(f"🎞️  Extracting frames at 30 FPS from: {input}")
    
    extractor = FrameExtractor(config)
    frames = extractor.extract(input)
    
    output_dir.mkdir(parents=True, exist_ok=True)
    for i, frame in enumerate(frames):
        frame_path = output_dir / f"frame_{i:05d}.png"
        frame.save(frame_path)
    
    click.echo(f"✅ Extracted {len(frames)} frames to: {output_dir}")


@main.command()
@click.option(
    "--workflow", "-w",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to workflow definition file"
)
def validate(workflow: Path):
    """Validate a workflow definition file."""
    from analyzer.models.workflow import WorkflowDefinition
    
    click.echo(f"🔍 Validating workflow: {workflow}")
    
    try:
        definition = WorkflowDefinition.from_file(workflow)
        click.echo("✅ Workflow is valid!")
        click.echo(f"   - Name: {definition.name}")
        click.echo(f"   - Screens: {len(definition.screens)}")
        click.echo(f"   - Actions: {len(definition.actions)}")
    except Exception as e:
        click.echo(f"❌ Validation failed: {e}", err=True)
        raise SystemExit(1)


@main.command()
@click.option(
    "--input", "-i",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to input video file"
)
@click.option(
    "--output", "-o",
    type=click.Path(path_type=Path),
    required=True,
    help="Path to output workflow definition file"
)
@click.option(
    "--provider", "-p",
    type=click.Choice(["ollama", "openai", "gemini"]),
    default="ollama",
    help="VLM provider to use"
)
@click.option(
    "--model", "-m",
    type=str,
    default=None,
    help=(
        "Model name (default: llava:13b for ollama, gpt-4o for openai, "
        "gemini-3.5-flash-lite for gemini)"
    )
)
@click.option(
    "--frame-interval", "-f",
    type=float,
    default=None,
    help="Interval between frames to analyze (seconds). Ignored if --fps is set."
)
@click.option(
    "--fps",
    type=float,
    default=1.0,
    help="Frames per second to extract (default: 1 FPS)"
)
@click.option(
    "--save-frames",
    type=click.Path(path_type=Path),
    default=None,
    help="Directory to save extracted frames as artifacts"
)
@click.option(
    "--verbose", "-v",
    is_flag=True,
    help="Enable verbose output"
)
@click.option(
    "--generate-app", "-g",
    is_flag=True,
    help="Also generate an Electron app from the workflow"
)
@click.option(
    "--app-output", "-a",
    type=click.Path(path_type=Path),
    default=None,
    help="Output directory for generated app"
)
def analyze_vlm(
    input: Path,
    output: Path,
    provider: str,
    model: Optional[str],
    frame_interval: Optional[float],
    fps: float,
    save_frames: Optional[Path],
    verbose: bool,
    generate_app: bool,
    app_output: Optional[Path]
):
    """Analyze a video using Vision Language Models (VLM)."""
    from analyzer.vlm import VLMClient, VLMConfig, VLMAnalyzer
    from analyzer.vlm.client import VLMProvider
    from analyzer.extractors.frame_extractor import FrameExtractor
    from analyzer.config import FrameExtractionConfig
    
    click.echo(f"🎬 VLM-powered video analysis: {input}")
    
    # Configure VLM
    if provider == "ollama":
        # Check if Ollama is running
        if not VLMClient.check_ollama_available():
            click.echo("❌ Ollama is not running. Start it with: ollama serve", err=True)
            click.echo("   Then pull a vision model: ollama pull llava:13b", err=True)
            raise SystemExit(1)
        
        available_models = VLMClient.list_ollama_models()
        vision_models = [m for m in available_models if any(v in m.lower() for v in ["llava", "bakllava", "moondream", "cogvlm"])]
        
        if not vision_models:
            click.echo("❌ No vision models found in Ollama.", err=True)
            click.echo("   Pull one with: ollama pull llava:13b", err=True)
            raise SystemExit(1)
        
        model = model or vision_models[0]
        click.echo(f"   Using local model: {model}")
        vlm_config = VLMConfig.local(model)
        
    elif provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            click.echo(
                "❌ OpenAI API key required. Set OPENAI_API_KEY in the environment.",
                err=True,
            )
            raise SystemExit(1)
        model = model or "gpt-4o"
        click.echo(f"   Using OpenAI: {model}")
        vlm_config = VLMConfig.openai(api_key, model)
        
    elif provider == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            click.echo(
                "❌ Gemini API key required. Set GEMINI_API_KEY in the environment.",
                err=True,
            )
            raise SystemExit(1)
        model = model or "gemini-3.5-flash-lite"
        click.echo(f"   Using Gemini: {model}")
        vlm_config = VLMConfig.gemini(api_key, model)
    
    # Extract frames - FPS takes precedence over interval
    if frame_interval is not None:
        frame_config = FrameExtractionConfig(interval=frame_interval)
        click.echo(f"\n📽️  Extracting frames (every {frame_interval}s)...")
    else:
        frame_config = FrameExtractionConfig(fps=fps)
        click.echo(f"\n📽️  Extracting frames at {fps} FPS...")
    
    extractor = FrameExtractor(frame_config)
    
    # Extract with progress tracking
    def progress_update(current: int, total: int):
        pct = (100 * current // total) if total > 0 else 0
        click.echo(f"   Frame extraction: {current}/{total} ({pct}%)")
    
    frames = extractor.extract(input, progress_callback=progress_update)
    click.echo(f"   ✓ Extracted {len(frames)} frames")
    
    # Save frames if requested
    if save_frames:
        save_frames.mkdir(parents=True, exist_ok=True)
        click.echo(f"\n💾 Saving frames to: {save_frames}")
        for i, frame in enumerate(frames):
            frame_path = save_frames / f"frame_{i:04d}.jpg"
            frame.image.save(frame_path, quality=85)
            if (i + 1) % 50 == 0 or i == len(frames) - 1:
                click.echo(f"   Saved {i + 1}/{len(frames)} frames...")
        click.echo(f"   ✓ Saved {len(frames)} frames")
    
    # Run VLM analysis
    click.echo(f"\n🧠 Running VLM analysis...")
    analyzer = VLMAnalyzer(vlm_config)
    
    # Run async analysis
    workflow = asyncio.run(analyzer.analyze_workflow(frames))
    
    # Export
    output_format = "yaml" if output.suffix in (".yaml", ".yml") else "json"
    workflow.export(output, format=output_format)
    
    click.echo(f"\n✅ Workflow exported to: {output}")
    click.echo(f"   - {len(workflow.screens)} screens detected")
    click.echo(f"   - {len(workflow.actions)} actions captured")
    
    # Generate Electron app if requested
    if generate_app:
        from analyzer.generator import generate_electron_app
        
        if app_output is None:
            # Default to sibling directory of output
            app_output = output.parent / "app"
        
        click.echo(f"\n🏗️  Generating Electron app...")
        try:
            generate_electron_app(
                workflow_path=output,
                output_dir=app_output,
                install_deps=True,
                bundle_orchestrator=True
            )
            click.echo(f"✅ App generated at: {app_output}")
        except Exception as e:
            click.echo(f"⚠️  App generation failed: {e}", err=True)


@main.command()
def check_vlm():
    """Check VLM availability and list available models."""
    from analyzer.vlm import VLMClient
    
    click.echo("🔍 Checking VLM availability...\n")
    
    # Check Ollama
    click.echo("Local (Ollama):")
    if VLMClient.check_ollama_available():
        click.echo("  ✅ Ollama is running")
        models = VLMClient.list_ollama_models()
        vision_models = [m for m in models if any(v in m.lower() for v in ["llava", "bakllava", "moondream", "cogvlm", "minicpm"])]
        if vision_models:
            click.echo(f"  📦 Vision models available:")
            for m in vision_models:
                click.echo(f"     - {m}")
        else:
            click.echo("  ⚠️  No vision models found. Install with:")
            click.echo("     ollama pull llava:13b")
            click.echo("     ollama pull moondream")
    else:
        click.echo("  ❌ Ollama not running")
        click.echo("     Start with: ollama serve")
    
    click.echo("\nCloud APIs:")
    
    # Check OpenAI
    import os
    if os.environ.get("OPENAI_API_KEY"):
        click.echo("  ✅ OPENAI_API_KEY is set")
    else:
        click.echo("  ⚠️  OPENAI_API_KEY not set")
    
    # Check Gemini
    if os.environ.get("GEMINI_API_KEY"):
        click.echo("  ✅ GEMINI_API_KEY is set")
    else:
        click.echo("  ⚠️  GEMINI_API_KEY not set")


# =============================================================================
# Session Generation Commands
# =============================================================================

@main.command()
@click.option(
    "--workflow", "-w",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to base workflow definition file"
)
@click.option(
    "--output", "-o",
    type=click.Path(path_type=Path),
    required=True,
    help="Path to output extended workflow file"
)
@click.option(
    "--duration", "-d",
    type=float,
    default=1.0,
    help="Target duration in hours"
)
@click.option(
    "--variation", "-V",
    type=float,
    default=0.3,
    help="Variation level 0-1 (0=exact repeat, 1=high variation)"
)
@click.option(
    "--no-breaks",
    is_flag=True,
    help="Don't include breaks between iterations"
)
def extend(
    workflow: Path,
    output: Path,
    duration: float,
    variation: float,
    no_breaks: bool,
):
    """
    Extend a base workflow into a multi-hour session.
    
    Takes an existing workflow and creates an extended session by repeating
    the workflow with variations - different data, timing, etc.
    
    With GEMINI_API_KEY in the environment, uses contextual mock data that matches
    the workflow's business context (e.g., restaurant-related vendors for
    a restaurant supply workflow).
    
    Example:
        analyzer extend -w credit-card-workflow.json -o 8h-session.json -d 8
        GEMINI_API_KEY=... analyzer extend -w workflow.json -o session.json -d 4
    """
    from analyzer.session_generator import WorkflowExtender, LLMDataGenerator
    import json
    
    click.echo(f"📼 Loading base workflow: {workflow}")
    
    with open(workflow) as f:
        base = json.load(f)
    
    base_name = base.get("name", workflow.stem)
    click.echo(f"   Name: {base_name}")
    click.echo(f"   Screens: {len(base.get('screens', []))}")
    click.echo(f"   Actions: {len(base.get('actions', []))}")
    
    # Setup LLM generator if key provided
    gemini_key = os.environ.get("GEMINI_API_KEY")
    llm = None
    if gemini_key:
        llm = LLMDataGenerator(api_key=gemini_key)
        click.echo(f"\n🤖 Using Gemini for contextual data generation")
    else:
        click.echo(
            "\n📊 Using static data generation "
            "(set GEMINI_API_KEY in the environment for AI-powered data)"
        )
    
    click.echo(f"\n⏱️  Generating {duration}h extended session...")
    click.echo(f"   Variation level: {variation:.0%}")
    click.echo(f"   Include breaks: {not no_breaks}")
    
    extender = WorkflowExtender(base, llm_generator=llm)
    extended = asyncio.run(extender.generate(
        duration_hours=duration,
        variation_level=variation,
        include_breaks=not no_breaks
    ))
    
    with open(output, "w") as f:
        json.dump(extended, f, indent=2)
    
    click.echo(f"\n✅ Extended workflow saved to: {output}")
    click.echo(f"   Total iterations: {extended.get('iterations', 1)}")
    click.echo(f"   Total actions: {len(extended.get('actions', []))}")
    click.echo(f"   Data source: {extended.get('data_source', 'static')}")


@main.command("from-prompt")
@click.option(
    "--prompt", "-p",
    type=str,
    required=True,
    help="Natural language description of the workflow"
)
@click.option(
    "--output", "-o",
    type=click.Path(path_type=Path),
    required=True,
    help="Path to output workflow file"
)
@click.option(
    "--name", "-n",
    type=str,
    default="Generated Workflow",
    help="Name for the generated workflow/app"
)
@click.option(
    "--iterations", "-i",
    type=int,
    default=3,
    help="Number of workflow iterations with varied data"
)
@click.option(
    "--style", "-s",
    type=str,
    default="modern",
    help="UI style: dos/80s, windows-95/98, sap/2000s, web/modern (default: modern)"
)
@click.option(
    "--llm-structure",
    is_flag=True,
    help="Use LLM to design the entire workflow structure (not just data)"
)
@click.option(
    "--generate-app", "-g",
    is_flag=True,
    help="Also generate an Electron app from the workflow"
)
@click.option(
    "--app-output", "-a",
    type=click.Path(path_type=Path),
    default=None,
    help="Output directory for generated app (default: output/<name>-app)"
)
def from_prompt(
    prompt: str,
    output: Path,
    name: str,
    iterations: int,
    style: str,
    llm_structure: bool,
    generate_app: bool,
    app_output: Optional[Path]
):
    """
    Generate a complete workflow from a text prompt.
    
    No video needed - describe what workflow you want and get a complete
    workflow definition with realistic mock data.
    
    With GEMINI_API_KEY in the environment, uses LLM for contextual data generation.
    With --llm-structure, the LLM also designs the workflow screens and actions.
    
    Examples:
        analyzer from-prompt -p "Login, search for customer, create invoice" -o invoice.json
        
        analyzer from-prompt -p "Payment processing workflow with credit card entry" \\
            -o payment.json --generate-app
        
        analyzer from-prompt -p "Restaurant supply ordering with vendor lookup" \\
            -o restaurant.json --llm-structure
    """
    from analyzer.session_generator import PromptWorkflowGenerator, LLMDataGenerator
    import json
    
    click.echo(f"✨ Generating workflow from prompt:")
    click.echo(f"   \"{prompt[:80]}{'...' if len(prompt) > 80 else ''}\"")
    click.echo(f"\n   Name: {name}")
    click.echo(f"   Iterations: {iterations}")
    click.echo(f"   Style: {style}")
    
    # Setup LLM generator if key provided
    gemini_key = os.environ.get("GEMINI_API_KEY")
    llm = None
    if gemini_key:
        llm = LLMDataGenerator(api_key=gemini_key)
        click.echo(f"   🤖 Using Gemini for {'workflow structure + ' if llm_structure else ''}data generation")
    else:
        click.echo(
            "   📊 Using template-based generation "
            "(set GEMINI_API_KEY in the environment for AI-powered generation)"
        )
    
    async def run_generation():
        generator = PromptWorkflowGenerator(llm_generator=llm)
        
        if llm_structure and llm and llm.available:
            return await generator.generate_full_workflow_with_llm(prompt, name, num_iterations=iterations)
        else:
            return await generator.generate(
                prompt=prompt,
                app_name=name,
                num_iterations=iterations
            )
    
    workflow = asyncio.run(run_generation())
    
    # Add style to workflow
    workflow["style"] = style
    
    with open(output, "w") as f:
        json.dump(workflow, f, indent=2)
    
    click.echo(f"\n✅ Workflow saved to: {output}")
    click.echo(f"   Screens: {len(workflow.get('screens', []))}")
    click.echo(f"   Actions: {len(workflow.get('actions', []))}")
    click.echo(f"   Data source: {workflow.get('data_source', 'static')}")
    
    # Generate app if requested
    if generate_app:
        from analyzer.generator import generate_electron_app
        
        if app_output is None:
            app_name_slug = name.lower().replace(" ", "-")
            app_output = Path(f"../output/{app_name_slug}-app")
        
        click.echo(f"\n🏗️  Generating Electron app...")
        
        try:
            result_path = generate_electron_app(output, app_output)
            click.echo(f"✅ App generated at: {result_path}")
            click.echo("\n   To run the app:")
            click.echo(f"   cd {result_path} && npm install && npm start")
        except Exception as e:
            click.echo(f"⚠️  App generation failed: {e}", err=True)
            click.echo("   You can generate it manually with: npm run generate -- <workflow.json>")


@main.command()
@click.option(
    "--video", "-v",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Path to base video file"
)
@click.option(
    "--output", "-o",
    type=click.Path(path_type=Path),
    required=True,
    help="Path to output extended workflow file"
)
@click.option(
    "--duration", "-d",
    type=float,
    default=1.0,
    help="Target duration in hours"
)
@click.option(
    "--variation", "-V",
    type=float,
    default=0.3,
    help="Variation level 0-1 (0=exact repeat, 1=high variation)"
)
@click.option(
    "--provider", "-p",
    type=click.Choice(["ollama", "openai", "gemini"]),
    default="ollama",
    help="VLM provider for video analysis"
)
@click.option(
    "--model", "-m",
    type=str,
    default=None,
    help="Model name for VLM"
)
@click.option(
    "--generate-app", "-g",
    is_flag=True,
    help="Also generate an Electron app"
)
def extend_video(
    video: Path,
    output: Path,
    duration: float,
    variation: float,
    provider: str,
    model: Optional[str],
    generate_app: bool
):
    """
    Analyze a video and extend it into a multi-hour session.
    
    Combines video analysis with session extension in one command.
    
    Example:
        analyzer extend-video -v recording.mov -o 4h-session.json -d 4 --generate-app
    """
    from analyzer.vlm import VLMClient, VLMConfig, VLMAnalyzer
    from analyzer.extractors.frame_extractor import FrameExtractor
    from analyzer.config import FrameExtractionConfig
    from analyzer.session_generator import WorkflowExtender
    import json
    
    click.echo(f"🎬 Analyzing video: {video}")
    
    # Configure VLM
    if provider == "ollama":
        if not VLMClient.check_ollama_available():
            click.echo("❌ Ollama is not running. Start it with: ollama serve", err=True)
            raise SystemExit(1)
        
        available_models = VLMClient.list_ollama_models()
        vision_models = [m for m in available_models if any(v in m.lower() for v in ["llava", "moondream"])]
        model = model or (vision_models[0] if vision_models else "moondream")
        config = VLMConfig.local(model)
        click.echo(f"   Using local model: {model}")
        
    elif provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            click.echo(
                "❌ OpenAI API key required. Set OPENAI_API_KEY in the environment.",
                err=True,
            )
            raise SystemExit(1)
        model = model or "gpt-4o"
        config = VLMConfig.openai(api_key, model)
        
    elif provider == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            click.echo(
                "❌ Gemini API key required. Set GEMINI_API_KEY in the environment.",
                err=True,
            )
            raise SystemExit(1)
        model = model or "gemini-3.5-flash-lite"
        config = VLMConfig.gemini(api_key, model)
    
    # Extract and analyze
    click.echo("\n📽️  Extracting frames...")
    extractor = FrameExtractor(FrameExtractionConfig(interval=2.0))
    frames = extractor.extract(video)
    click.echo(f"   Extracted {len(frames)} frames")
    
    click.echo("\n🧠 Running VLM analysis...")
    analyzer = VLMAnalyzer(config)
    base_workflow = asyncio.run(analyzer.analyze_workflow(frames))
    
    click.echo(f"   Base workflow: {len(base_workflow.screens)} screens, {len(base_workflow.actions)} actions")
    
    # Extend
    click.echo(f"\n⏱️  Extending to {duration}h session...")
    base_dict = base_workflow.model_dump()
    extender = WorkflowExtender(base_dict)
    extended = extender.generate(
        duration_hours=duration,
        variation_level=variation
    )
    
    with open(output, "w") as f:
        json.dump(extended, f, indent=2)
    
    click.echo(f"\n✅ Extended workflow saved to: {output}")
    click.echo(f"   Total iterations: {extended.get('iterations', 1)}")
    click.echo(f"   Total actions: {len(extended.get('actions', []))}")
    
    if generate_app:
        from analyzer.generator import generate_electron_app
        
        app_output = Path(f"../output/{video.stem}-extended-app")
        click.echo(f"\n🏗️  Generating Electron app at: {app_output}")
        
        try:
            result_path = generate_electron_app(output, app_output)
            click.echo(f"✅ App generated at: {result_path}")
        except Exception as e:
            click.echo(f"⚠️  App generation failed: {e}", err=True)


if __name__ == "__main__":
    main()
