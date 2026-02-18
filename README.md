# Innervision Synth Endpoint

> Automated generation of synthetic workflow software from screen recordings or text prompts

## Overview

Synth Endpoint transforms video recordings of users working on ERP and business software into native desktop applications that faithfully replicate those workflows. It can also generate workflows directly from text prompts using LLMs. The generated applications serve as synthetic endpoints for testing and validating Innervision's AI/ML-powered workflow intelligence platform.

## Purpose

This project creates realistic mock environments that:
- **Replicate real user workflows** captured from screen recordings
- **Generate workflows from prompts** using Gemini/GPT-4 LLMs
- **Generate native desktop apps** for macOS and Windows
- **Simulate authentic user behavior** including typing, mouse movements, and interactions
- **Provide testing endpoints** for Innervision's screen capture and workflow analysis solutions

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         INPUT SOURCES                                │
│    Screen recordings (.mp4, .mov)  │  Text prompts (business type)  │
└─────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    SYNTH ENDPOINT STUDIO                             │
│                      (Electron webapp/)                              │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌────────────┐ │
│  │   Prompt    │  │   Video     │  │   Session   │  │    App     │ │
│  │ Generation  │  │  Analysis   │  │  Extension  │  │ Packaging  │ │
│  └─────────────┘  └─────────────┘  └─────────────┘  └────────────┘ │
└─────────────────────────────────┬───────────────────────────────────┘
                                  │
                                  ▼
┌─────────────────────────────────────────────────────────────────────┐
│                     WORKFLOW DEFINITION                              │
│                  (JSON workflow scripts)                             │
│         Screens → Elements → Actions → Transitions                   │
└─────────────────────────────────┬───────────────────────────────────┘
                                  │
                                  ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      GENERATED APPLICATION                           │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌────────────┐ │
│  │  Electron   │  │    UI       │  │ Orchestrator│  │   Native   │ │
│  │    App      │→ │  Renderer   │→ │  Playback   │→ │   Bundle   │ │
│  └─────────────┘  └─────────────┘  └─────────────┘  └────────────┘ │
└─────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      OUTPUT APPLICATIONS                             │
│         Native macOS (.app/.dmg) and Windows (.exe) apps            │
│    - Realistic mock UIs (forms, dropdowns, toggles, tables)         │
│    - Automated workflow playback with human-like behavior           │
│    - VLM-verified actions with self-healing                         │
│    - Cross-platform: macOS + Windows automation support             │
└─────────────────────────────────────────────────────────────────────┘
```

## Project Structure

```
synth-endpoint/
├── webapp/                  # Synth Endpoint Studio (Electron app)
│   ├── src/
│   │   ├── main/           # Electron main process
│   │   └── renderer/       # UI (HTML/CSS/JS)
│   ├── scripts/            # Bundling scripts
│   ├── node-bundle/        # Bundled Node.js for packaging
│   └── python-bundle/      # Bundled Python for analysis
│
├── analyzer/                # Python analysis & generation pipeline
│   ├── analyzer/
│   │   ├── vlm/           # VLM integration (Gemini, OpenAI, Ollama)
│   │   ├── extractors/    # Frame extraction from video
│   │   ├── detectors/     # UI element detection
│   │   ├── mappers/       # Workflow mapping
│   │   ├── playback/      # Orchestrator and playback
│   │   ├── models/        # Pydantic data models
│   │   ├── generator.py   # Electron app generator
│   │   ├── session_generator.py  # LLM workflow generation
│   │   ├── pipeline.py    # Analysis pipeline
│   │   └── cli.py         # Command-line interface
│   └── requirements.txt
│
├── schemas/                 # Workflow JSON schema
│   └── workflow.schema.json
│
├── examples/               # Example workflows
│
├── output/                 # Generated apps (gitignored)
│
└── docs/                   # Documentation
    └── ARCHITECTURE.md     # Detailed architecture docs
```

## Key Features

### Generation Modes
- **Prompt-only**: Generate workflows from text descriptions (e.g., "Restaurant POS system")
- **Video-only**: Extract workflows from screen recordings
- **Video + Extend**: Analyze video, then extend with LLM-generated variations

### VLM/LLM Providers
- **Gemini** (recommended): Google's multimodal AI
- **OpenAI**: GPT-4 Vision
- **Ollama**: Local models (LLaVA, etc.)

### UI Styles
- DOS/Terminal
- Windows 95/98
- SAP-style
- Modern/Material

### Playback Features
- Human-like typing with variable speed
- Natural mouse movement curves
- VLM-verified actions with self-healing
- Distraction simulation (browser, notes, etc.)
- Loop mode for continuous playback
- Pause/Resume controls

### 24/7 Continuous Mode
Automatically generate random workflows and run them indefinitely for long-running test scenarios.

## Getting Started

### Prerequisites
- Python 3.11+
- Node.js 20+
- macOS or Windows

### Installation (macOS / Linux)

```bash
# Clone the repository
git clone https://github.com/innervision/synth-endpoint.git
cd synth-endpoint

# Install Python dependencies and package
cd analyzer
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
pip install -e .  # Important: Install package in editable mode

# Install webapp dependencies
cd ../webapp
npm install
```

### Installation (Windows)

```powershell
# Clone the repository
git clone https://github.com/innervision/synth-endpoint.git
cd synth-endpoint

# Install Python dependencies and package
cd analyzer
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
pip install -e .

# Install webapp dependencies
cd ..\webapp
npm install
```

### Running Synth Endpoint Studio

```bash
cd webapp
npm start
```

### Building the Studio App

```bash
cd webapp
npm run build            # Full build for current platform
npm run build:mac        # Build for macOS
npm run build:win        # Build for Windows
npm run build:fast       # Fast build without code signing (macOS dev)
```

### Windows Automation Notes

Generated apps on Windows:
- **No special permissions needed** — `pyautogui` works out of the box (unlike macOS Accessibility)
- **Pause/Resume** uses a file-based flag mechanism (macOS uses SIGSTOP/SIGCONT)
- **Distractions** use Windows-native apps (Notepad, Calculator, Explorer)
- Build outputs `.exe` installer (NSIS) and portable `.exe`

### CLI Usage

```bash
cd analyzer
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Generate workflow from prompt
python -m analyzer.cli from-prompt \
  --business-type "Restaurant" \
  --workflow-type "Payment Processing" \
  --ui-style "modern" \
  --provider gemini \
  --output workflow.json

# Analyze a video
python -m analyzer.cli analyze \
  --input recording.mp4 \
  --output workflow.json \
  --provider gemini

# Generate Electron app from workflow
python -m analyzer.cli generate \
  --input workflow.json \
  --output ./my-app

# Check VLM availability
python -m analyzer.cli check
```

## Environment Variables

Create a `.env` file in the project root:

```bash
GEMINI_API_KEY=your_gemini_api_key
OPENAI_API_KEY=your_openai_api_key  # Optional
```

## Development

### Running Tests

```bash
cd analyzer
source venv/bin/activate
pytest
```

### Documentation

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for detailed technical documentation.

## License

Proprietary - Innervision © 2026

## Contributing

Internal Innervision team only. See [CONTRIBUTING.md](docs/CONTRIBUTING.md) for guidelines.
