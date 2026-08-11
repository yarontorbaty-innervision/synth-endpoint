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
analyzer analyze-vlm -i video.mov -o workflow.json -p gemini --fps 1.0 --save-frames ./frames

# Frame extraction
analyzer extract-frames -i video.mov -o frames/ --fps 1.0

# Extend workflow
analyzer extend -w base.json -o session.json -d 8 -V 0.4 -k $GEMINI_KEY

# Generate from prompt
analyzer from-prompt -p "Login, process payment" -o workflow.json -n "Payment" -s sap -g

# Analyze + extend in one step
analyzer extend-video -v recording.mov -o session.json -d 4 -g

# Status checks
analyzer check-vlm
analyzer check-playback
```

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

Variation catalogs are deterministic and local by default. `generate-variation-catalog.py --enrich` optionally invokes the structured-output Gemini client while the catalog is being built. The pass is bounded by slots, requests, per-request cost, and catalog USD; it uses a content-addressed disk cache and writes token/cost accounting to `enrichment-usage.jsonl`.

Only visible workflow, screen, element, option, and action-value strings may change. IDs, topology, bounds, waits, transitions, and action targets are immutable, and the completed copy must pass `validate_workflow_integrity`. Cache/model failures use a deterministic local fallback. Playback imports neither the client nor its credential and makes no enrichment calls. See [Catalog Realism Enrichment](catalog-enrichment.md).

## Environment Variables

| Variable | Purpose |
|----------|---------|
| `GEMINI_API_KEY` | Gemini API key |
| `OPENAI_API_KEY` | OpenAI API key |
| `OLLAMA_HOST` | Ollama URL (default: `localhost:11434`) |
| `SYNTH_PROJECT_PATH` | Project root override for packaged app |
| `SYNTH_NODE_PATH` | Bundled Node.js location |
| `SYNTH_NPM_PATH` | Bundled npm location |
