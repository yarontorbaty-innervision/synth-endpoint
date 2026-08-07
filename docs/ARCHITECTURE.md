# Innervision Synth Endpoint — Architecture Overview

> Synthetic data generation platform that creates realistic software simulations for testing Innervision's AI/ML workflow intelligence solution.

## System Overview

```
INPUT                        PIPELINE                          OUTPUT
─────                        ────────                          ──────
Screen recordings  ──┐
                     ├──▶  Synth Studio  ──▶  Workflow JSON  ──▶  Generated Electron App
Text prompts       ──┘      (webapp/)          (screens,          (with orchestrator)
                                                actions,               │
                                                elements)              ▼
                                                                  OS-Level Playback
                                                                  (mouse, keyboard,
                                                                   verification,
                                                                   distractions)
```

## Components

| Component | Location | Language | Purpose |
|-----------|----------|----------|---------|
| **Synth Studio** | `webapp/` | JS/Electron | UI for generating workflows and packaging apps |
| **Analyzer** | `analyzer/` | Python | Video analysis, VLM integration, session generation |
| **Generator** | `analyzer/generator.py` | Python | Creates Electron apps from workflow JSON |
| **Orchestrator** | Bundled per app | Python | OS-level playback with mouse/keyboard automation |
| **Session Generator** | `analyzer/session_generator.py` | Python | LLM-powered workflow creation from prompts |
| **Variation Catalog** | `analyzer/variation_catalog.py` | Python | Seeded workflow/app batches with optional bounded realism enrichment |

## Data Flow

```
1. INPUT        →  Video recording OR text prompt
2. ANALYSIS     →  VLM extracts screens/elements/actions (or LLM generates them)
3. WORKFLOW     →  JSON definition: screens, elements, actions, transitions
4. APP GEN      →  Electron app + bundled Python orchestrator
5. PACKAGING    →  macOS .app/.dmg or Windows .exe
6. PLAYBACK     →  Orchestrator controls real mouse/keyboard via pyautogui
7. VERIFICATION →  VLM screenshots verify each action succeeded
```

## Key Technologies

- **Electron** — Cross-platform desktop app framework
- **Python/pyautogui** — OS-level mouse and keyboard automation
- **Gemini/OpenAI/Ollama** — VLM/LLM for analysis and data generation
- **pydantic-ai** — Structured LLM output validation
- **electron-builder** — App packaging for macOS and Windows

## Detailed Documentation

| Document | Contents |
|----------|----------|
| [Synth Studio](architecture/synth-studio.md) | Electron UI, IPC handlers, presets, 24/7 mode |
| [Analyzer Pipeline](architecture/analyzer.md) | VLM integration, frame extraction, video analysis |
| [App Generator](architecture/generator.md) | Electron app generation, UI styles, orchestrator bundling |
| [Orchestrator](architecture/orchestrator.md) | OS playback, VLM verification, distractions, pause/resume |
| [Session Generator](architecture/session-generator.md) | LLM agent workflow creation, templates, error screens |
| [Variation Catalog](architecture/variation-catalog.md) | Seeded catalogs, manifest integrity, Windows 24/7 worker |
| [Catalog Enrichment](architecture/catalog-enrichment.md) | Offline structured LLM enrichment, cache, safety, and cost bounds |
| [Workflow Schema](architecture/workflow-schema.md) | JSON schema, screens, elements, actions |
| [Deployment](architecture/deployment.md) | Packaging, Windows/macOS, AWS, bundling |

## Project Structure

```
synth-endpoint/
├── webapp/                     # Synth Endpoint Studio (Electron)
│   ├── src/main/              # Main process + IPC handlers
│   ├── src/renderer/          # UI + presets
│   ├── scripts/               # bundle-node.sh, bundle-python.sh
│   ├── node-bundle/           # Bundled Node.js
│   └── python-bundle/         # Bundled Python
├── analyzer/                   # Python analysis engine
│   ├── analyzer/
│   │   ├── cli.py             # CLI (click-based)
│   │   ├── generator.py       # Electron app generator + orchestrator template
│   │   ├── session_generator.py # LLM agent workflow creation
│   │   ├── pipeline.py        # Video analysis pipeline
│   │   ├── vlm/               # VLM client (Gemini, OpenAI, Ollama)
│   │   ├── models/            # Pydantic data models
│   │   ├── extractors/        # Frame extraction
│   │   ├── detectors/         # UI element detection
│   │   ├── mappers/           # Workflow mapping
│   │   └── playback/          # OS controller, players, orchestrator
│   └── scripts/               # visualize_bboxes.py
├── scripts/                    # run-synth.sh, generate-app.sh
├── schemas/                    # workflow.schema.json
├── examples/                   # Sample workflows and videos
├── output/                     # Generated apps (gitignored)
└── docs/                       # This documentation
    └── architecture/          # Detailed component docs
```

## Quick Start

```bash
# macOS/Linux
cd analyzer && python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt && pip install -e .
cd ../webapp && npm install && npm start

# Windows
cd analyzer && python -m venv venv && venv\Scripts\activate
pip install -r requirements.txt && pip install -e .
cd ..\webapp && npm install && npm start
```

---

*Last updated: February 24, 2026*
