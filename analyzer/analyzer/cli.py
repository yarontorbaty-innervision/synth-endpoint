"""
Command-line interface for the Innervision Analyzer.
"""

from __future__ import annotations
import asyncio
import os
from pathlib import Path
from typing import Optional

import click

from analyzer.pipeline import AnalysisPipeline
from analyzer.config import AnalyzerConfig


@click.group()
@click.version_option(version="0.1.0")
def main():
    """Innervision Analyzer - Extract workflows from screen recordings."""
    pass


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
