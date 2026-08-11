# Analyzer Pipeline

> Python-based analysis engine for video processing, VLM integration, and workflow extraction.

**Location**: `analyzer/analyzer/`

## Module Overview

| Module | Files | Purpose |
|--------|-------|---------|
| `vlm/` | `client.py`, `analyzer.py`, `prompts.py` | VLM provider abstraction and frame analysis |
| `extractors/` | `frame_extractor.py` | Video → frames at configurable FPS |
| `detectors/` | `ui_detector.py`, `action_detector.py` | UI element and action detection |
| `mappers/` | `workflow_mapper.py` | Detections → workflow JSON |
| `models/` | `workflow.py`, `frame.py`, `detection.py` | Pydantic data models |
| `playback/` | `os_controller.py`, `workflow_player.py`, `coordinated_player.py`, `verified_orchestrator.py` | OS-level automation |
| Catalog | `variation_catalog.py`, `catalog_enrichment.py` | Seeded variations and optional offline realism enrichment |
| Worker | `worker.py` | Fail-closed catalog rotation, supervision, recovery, telemetry, and retention |

## VLM Integration (`vlm/`)

### Supported Providers

| Provider | Models | Use Case |
|----------|--------|----------|
| **Gemini** | `gemini-3.5-flash-lite`, `gemini-3.5-flash` | Supported Gemini defaults |
| **OpenAI** | `gpt-4o`, `gpt-4-vision` | Alternative cloud provider |
| **Ollama** | `moondream`, `llava`, `bakllava` | Local/offline usage |

### VLMClient Interface

```python
client = VLMClient(config)
response = await client.analyze_image(frame, prompt)
response = await client.analyze_images(frames, prompt)
models = VLMClient.list_ollama_models()
```

### Structured Output (pydantic-ai)

Nathan added `pydantic-ai` integration for validated LLM responses:
- Typed discriminated-union models for elements
- Schema validation on LLM output
- Automatic retry on malformed responses

## Frame Extraction

```python
extractor = FrameExtractor(FrameExtractionConfig(fps=1.0))
frames = extractor.extract(video_path)
# Save as artifacts
for i, frame in enumerate(frames):
    frame.image.save(f"frames/frame_{i:04d}.jpg")
```

Default: 1 FPS. Configurable from 0.2 to 10 FPS via CLI or Studio UI.

## Data Models (`models/`)

| Model | Key Fields |
|-------|------------|
| `WorkflowDefinition` | `id`, `name`, `screens[]`, `actions[]`, `iterations`, `style` |
| `Screen` | `id`, `name`, `elements[]`, `description` |
| `UIElement` | `id`, `type`, `label`, `bounds`, `options[]` |
| `Action` | `id`, `type`, `screen_id`, `element_id`, `value`, `x`, `y` |
| `Frame` | `image`, `timestamp`, `metadata` |

## CLI Commands

```bash
# Video analysis
GEMINI_API_KEY=... analyzer analyze-vlm -i video.mov -o workflow.json -p gemini --fps 1.0 --save-frames ./frames

# Frame extraction
analyzer extract-frames -i video.mov -o frames/ --fps 1.0

# Extend workflow
GEMINI_API_KEY=... analyzer extend -w base.json -o session.json -d 8 -V 0.4

# Generate from prompt
GEMINI_API_KEY=... analyzer from-prompt -p "Login, process payment" -o workflow.json -n "Payment" -s sap -g

# Analyze + extend in one step
analyzer extend-video -v recording.mov -o session.json -d 4 -g

# Fail-closed worker viability check
SYNTH_TARGET_AUTH_TOKEN=... GEMINI_API_KEY=... analyzer preflight \
  --desktop-executable "/Applications/Innervision Desktop.app/Contents/MacOS/Innervision Desktop" \
  --target-auth-url https://stage.example.test/api/auth/check \
  --provider gemini \
  --model gemini-3.5-flash-lite

# Bounded self-healing worker smoke run
innervision-analyze worker run \
  --catalog-root ./variation-catalog \
  --output-root ./rotator-output \
  --electron-executable ./electron \
  --desktop-executable "/Applications/Innervision Desktop.app/Contents/MacOS/Innervision Desktop" \
  --target-environment stage \
  --max-rotations 1 \
  --json

# Other status checks
analyzer check-vlm
analyzer check-playback
```

## Fail-Closed Preflight

`analyzer.preflight` exposes typed JSON-serializable results for free disk, an interactive Windows/macOS GUI and primary-display dimensions, the Innervision Desktop executable, target authentication, and Ollama/OpenAI/Gemini model availability. `analyzer preflight` prints a human report by default or a single JSON document with `--json`. It exits nonzero whenever a required probe fails.

Disk, display, and Desktop executable probes are always required. The target-auth probe becomes required when `--target-auth-url` or `SYNTH_TARGET_AUTH_URL` is set. The provider/model probe becomes required when `--provider` is set; if `--model` is omitted, the supported provider default is checked. Provider probes use only model-list or model-metadata endpoints and never run inference. Target auth permits HTTPS and loopback HTTP, rejects URL credentials/query strings, and does not follow redirects.

`--target-auth-token-env` configures the name of the bearer-token environment variable and defaults to `SYNTH_TARGET_AUTH_TOKEN`; it never accepts the token itself. Cloud credentials come only from `OPENAI_API_KEY` and `GEMINI_API_KEY`. Credentials are sent only in request headers and are excluded from URLs, results, and controlled error messages. The analyzer commands reject the removed `--api-key`, `--gemini-key`, and `-k` credential arguments.

## Self-Healing Worker CLI

`innervision-analyze worker run` is the canonical worker entry point. It builds a `PreflightConfig` for disk, display, Desktop, target-auth, and HTTP timeout gates, then builds the validated `WorkerConfig` for catalog selection, retries, quarantine, deadlines, heartbeat cadence, cooldowns, artifact retention, playback, and STOP handling. The catalog, output, Electron executable, Desktop executable, and target environment are explicit required options. `--manifest` overrides the catalog's `manifest.json`, and `--stop-marker` overrides the default `OUTPUT_ROOT/STOP`.

Deterministic playback is the default, accepts and ignores the `0.10` verification sample-rate default, and forwards no cloud credential to generated apps. Verified playback requires `--playback-mode verified --gemini-model MODEL`; `--verify-sample-rate` defaults to `0.10`, accepts explicit `0..1` overrides, and `GEMINI_API_KEY` remains environment-only. Optional target authentication takes a non-secret `--target-auth-url` plus the environment-variable name supplied by `--target-auth-token-env`; there is no bearer-token value option.

Omit `--max-rotations` for the persistent mode used by Task Scheduler. It emits progress incrementally to JSONL and exits gracefully when the STOP marker appears. A bounded `--max-rotations N` run prints a concise terminal summary; add `--json` for a machine-readable summary.

Worker state lives under the configured output root:

- `state.jsonl` records lifecycle, preflight, selection, retry, quarantine, retention, and controlled fatal events.
- `heartbeat.jsonl` records current phase, the worker/Synth/Desktop process IDs and liveness, attempt deadline, and STOP state. Every record includes the Python worker's current process ID, including idle and cooldown heartbeats.
- `outcomes.jsonl` records every validated, failed, timed-out, or stopped attempt.
- `cost.jsonl` stores per-attempt model-usage rollups without credentials.
- `checkpoint.json` atomically preserves the rotation counter, recent selections, failure counts, and quarantine deadlines across restarts.
- `runs/` contains bounded per-attempt process logs and orchestrator evidence.

## Session Logging

Nathan implemented comprehensive session logging that captures:
- Action timestamps and types
- Screen navigation events
- Ground truth text (OCR) at action moment
- Element bounding boxes
- Separate click + type events for compound actions
- Screen-entry screenshots with bbox overlays

Log output: `session_log.json` in the output directory.

## Offline Catalog Enrichment

`innervision-analyze catalog build` creates a deterministic catalog and atomically publishes it only when the requested output path does not exist. Repeated `--base-workflow` options select local templates; `--apps`, `--count`, `--seed`, repeated `--target-environment`, and positive `--weight` values define the immutable manifest contract. The target allowlist defaults to `stage`. `--dry-run`/`--plan` performs the same in-memory planning without writing output or cache state and without calling a model; `--json` emits a machine-readable summary.

Variation catalogs are deterministic and local by default. `catalog build --enrich` optionally invokes the structured-output Gemini client while the catalog is being built. `--model`, `--budget`, and `--cache` populate `EnrichmentConfig`; `GEMINI_API_KEY` remains environment-only. The pass is bounded by slots, requests, per-request cost, and catalog USD; it uses a content-addressed disk cache and writes token/cost accounting to `enrichment-usage.jsonl`.

Only visible workflow, screen, element, option, and action-value strings may change. IDs, topology, bounds, waits, transitions, and action targets are immutable, and the completed copy must pass `validate_workflow_integrity`. Cache/model failures use a deterministic local fallback. Playback imports neither the client nor its credential and makes no enrichment calls. See [Catalog Realism Enrichment](catalog-enrichment.md).

Each manifest entry includes `expected_duration_seconds`, `weight`, and `target_environments`. Duration formula version `1` conservatively combines waits, explicit action delays, typed-text length and speed, and fixed action/pointer/select overhead before rounding up to whole seconds. The manifest records the exact formula constants and the sum across entries. See [Variation Catalog and Windows Worker](variation-catalog.md).

## Environment Variables

| Variable | Purpose |
|----------|---------|
| `GEMINI_API_KEY` | Gemini API key |
| `OPENAI_API_KEY` | OpenAI API key |
| `OLLAMA_HOST` | Ollama URL (default: `localhost:11434`) |
| `SYNTH_DESKTOP_EXECUTABLE` | Optional preflight override for the Desktop executable |
| `SYNTH_TARGET_AUTH_URL` | Optional target-auth preflight URL |
| `SYNTH_TARGET_AUTH_TOKEN` | Default target-auth bearer token |
| `SYNTH_PROJECT_PATH` | Project root override for packaged app |
| `SYNTH_NODE_PATH` | Bundled Node.js location |
| `SYNTH_NPM_PATH` | Bundled npm location |
