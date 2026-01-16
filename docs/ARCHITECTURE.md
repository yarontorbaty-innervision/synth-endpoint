# Innervision Synth Endpoint - System Architecture

> **Purpose**: This document provides comprehensive context for AI assistants and developers working on the Innervision Synth Endpoint project.

## 1. Project Overview

**Synth Endpoint** is a synthetic data generation platform that creates realistic software simulations from user workflow recordings. It's designed to assess the performance of Innervision's AI/ML workflow intelligence solution.

### Core Capabilities

1. **Video Analysis** → Extract workflows from screen recordings
2. **Session Generation** → Create multi-hour synthetic sessions
3. **Prompt-to-Workflow** → Generate workflows from text descriptions
4. **App Generation** → Build Electron apps that replay workflows
5. **OS-Level Playback** → Simulate real user behavior with actual mouse/keyboard
6. **VLM Verification** → Self-healing playback with visual verification
7. **Distraction Simulation** → Realistic multi-tasking behavior

### Key Use Case

```
[User Screen Recording] 
    → [Video Analysis (VLM)]
    → [Workflow Definition (JSON)]
    → [Session Extension (LLM)]
    → [Electron App Generation]
    → [OS-Level Playback + Verification]
    → [Synthetic Test Data]
```

---

## 2. High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           SYNTH ENDPOINT                                     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌───────────────────┐                                                       │
│  │   SYNTH STUDIO    │  ← Electron UI for session generation                │
│  │    (webapp/)      │                                                       │
│  └────────┬──────────┘                                                       │
│           │                                                                  │
│           ▼                                                                  │
│  ┌──────────────────────┐     ┌──────────────────────┐                      │
│  │     ANALYZER         │     │     GENERATOR        │                      │
│  │     (Python)         │     │   (Python/TS)        │                      │
│  │                      │     │                      │                      │
│  │  • Video Analysis    │     │  • Electron Apps     │                      │
│  │  • VLM Integration   │────▶│  • UI Building       │                      │
│  │  • Session Generation│     │  • Orchestrator      │                      │
│  │  • OS Playback       │◀────│  • IPC Control       │                      │
│  │  • Verification      │     │                      │                      │
│  │  • Distractions      │     │                      │                      │
│  └──────────────────────┘     └──────────────────────┘                      │
│            │                            │                                    │
│            ▼                            ▼                                    │
│  ┌──────────────────────────────────────────────────────────────┐           │
│  │                    WORKFLOW DEFINITION                        │           │
│  │                       (JSON Schema)                           │           │
│  │                                                               │           │
│  │   Screens → Elements → Actions → Transitions                  │           │
│  └──────────────────────────────────────────────────────────────┘           │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                    ┌───────────────┼───────────────┐
                    ▼               ▼               ▼
              ┌─────────┐    ┌─────────┐    ┌─────────┐
              │ Ollama  │    │ Gemini  │    │ OpenAI  │
              │ (Local) │    │  (API)  │    │  (API)  │
              └─────────┘    └─────────┘    └─────────┘
                        VLM / LLM Providers
```

---

## 3. Component Details

### 3.1 Synth Endpoint Studio (webapp/)

**NEW** - Electron-based UI for session generation and management.

**Location**: `webapp/`

#### Features:
- Mode selection: Prompt-only, Video-only, Video+Extend
- Business type presets: Restaurant, Medical, Retail, etc.
- UI style presets: DOS, Windows 95, SAP, Modern
- Workflow type presets: Payment, Inventory, Customer, etc.
- Video FPS selection (0.2 - 10 FPS, default 1 FPS)
- Save extracted frames as artifacts
- Session duration configuration
- App packaging for macOS and Windows
- AWS deployment integration
- **24/7 Continuous Mode**: Auto-generate random apps and run them indefinitely

#### Scripts:
```bash
./scripts/run-synth.sh              # Start Studio
./scripts/run-synth.sh --build      # Build current platform
./scripts/run-synth.sh --build-all  # Build macOS + Windows
./scripts/generate-app.sh           # CLI app generation
```

#### 24/7 Continuous Mode (NEW)

Automatically generates random apps and runs them continuously for testing.

**How it works:**
1. Randomly picks business type, style, and workflow type
2. Generates workflow using AI
3. Packages into macOS app
4. Launches the app
5. Repeats with new random selections

**Controls:**
| Button | Action |
|--------|--------|
| **🔄 24/7 Mode** | Start continuous generation |
| **■ Stop 24/7** | Gracefully stop after current session |

**Console output:**
```
🔄 24/7 MODE - Session #1
   Business: medical | Style: win95 | Workflow: invoice

📝 Generating workflow...
✅ Generated: .../output/medical-invoice-xxx/workflow.json
📦 Packaging macOS app...
🚀 Launching app with orchestrator...
✅ Session complete!

⏳ Starting next session in 5 seconds...

🔄 24/7 MODE - Session #2
   Business: retail | Style: sap | Workflow: payment
...
```

---

### 3.2 Analyzer (Python)

**Location**: `analyzer/`

The Python-based analysis and generation engine.

#### 3.2.1 VLM Module (`analyzer/vlm/`)

Integrates Vision-Language Models for video understanding.

| File | Purpose |
|------|---------|
| `client.py` | VLM API client (Ollama, OpenAI, Gemini) |
| `analyzer.py` | Orchestrates frame analysis → workflow extraction |
| `prompts.py` | Prompt templates for VLM queries |

**VLMClient** supports:
- **Ollama** (local): LLaVA, Moondream, BakLLaVA
- **OpenAI**: GPT-4o, GPT-4-vision
- **Gemini**: gemini-2.0-flash, gemini-1.5-pro

```python
# Example: VLM Configuration
config = VLMConfig.gemini(api_key="...", model="gemini-2.0-flash")
client = VLMClient(config)
response = await client.analyze_image(frame, "What UI elements are visible?")
```

#### 3.2.2 Session Generator (`analyzer/session_generator.py`)

Creates extended sessions and prompt-based workflows.

**Classes:**

| Class | Purpose |
|-------|---------|
| `LLMDataGenerator` | Generates contextual mock data via Gemini |
| `DataGenerator` | Static/fallback mock data generation |
| `WorkflowExtender` | Extends base workflows into multi-hour sessions |
| `PromptWorkflowGenerator` | Creates workflows from text prompts |

**LLM Data Types Generated:**
- `vendor_name` - Business/company names contextual to workflow
- `person_name` - Realistic full names
- `email` - Professional email addresses
- `phone` - US phone numbers
- `amount` - Dollar amounts for transactions
- `invoice_number` - Reference numbers
- `description` - Transaction descriptions
- `date` - Dates in MM/DD/YYYY format
- `password` - Realistic fake passwords

**Workflow Templates:**
- `login` - Authentication screen
- `payment` - Payment entry form
- `form` - Generic data entry
- `list_detail` - List view with detail navigation
- `confirmation` - Confirmation dialog

#### 3.2.3 Playback Module (`analyzer/playback/`)

OS-level control for realistic workflow replay.

| File | Purpose |
|------|---------|
| `os_controller.py` | Low-level mouse/keyboard control (pyautogui) |
| `workflow_player.py` | Standalone workflow replay |
| `coordinated_player.py` | Coordinated playback with Electron app |
| `verified_orchestrator.py` | **NEW** Self-healing playback with VLM verification |

**CoordinatedPlayer** Features:
- Connects to Electron app via HTTP (port 9876)
- Queries element positions dynamically
- Handles screen transitions
- Focuses window before actions
- Accounts for macOS title bar offset (28px)
- State-aware: verifies current screen before actions

```python
# Coordinated playback flow
player = CoordinatedPlayer(workflow, app_url="http://localhost:9876")
await player.connect()
await player.focus_window()
await player.play_workflow()
```

#### 3.2.4 Verified Orchestrator (NEW)

**File**: `analyzer/playback/verified_orchestrator.py`

Self-healing playback with VLM-based visual verification.

**Features:**
- Screenshot capture after each action
- VLM verification (local moondream or Gemini)
- Confidence scoring (0-100%)
- Intelligent recovery actions
- Automatic retries (configurable, default 3)
- Audit logging to JSON

**Recovery Actions:**
| Action | Description |
|--------|-------------|
| `focus_window` | Bring app window to foreground |
| `dismiss_dialog` | Close unexpected dialogs (Escape) |
| `press_escape` | Press Escape key |
| `press_enter` | Press Enter key |
| `scroll_down` | Scroll to find off-screen elements |
| `scroll_up` | Scroll up |
| `wait` | Wait for loading states |
| `retry` | Retry the failed action |
| `skip` | Skip and continue |

```python
orchestrator = VerifiedOrchestrator(
    workflow=workflow_data,
    app_url="http://localhost:9876",
    speed=0.8,
    provider="gemini",
    api_key=api_key,
    max_retries=3,
    verify_every_action=True
)
await orchestrator.play_workflow_verified()
```

#### 3.2.5 Distraction Agent (NEW)

**Location**: Bundled in `analyzer/generator.py` orchestrator code

Simulates realistic multi-tasking behavior during workflow playback.

**Distraction Types:**
| Type | Actions |
|------|---------|
| `browser` | Open Safari/Chrome → Navigate → Read → Close |
| `pdf` | Open Preview → Scroll document → Close |
| `email` | Open Mail → Scan inbox → Hide |
| `calculator` | Quick calculation → Close |
| `notes` | Open Notes → Jot note → Hide |
| `finder` | Browse files → Close |

**Modes:**
- **Random**: Uses predefined templates
- **Smart**: LLM generates context-aware distractions based on workflow

**Configuration:**
```bash
--distractions           # Enable (default off)
--distraction-freq 0.2   # 20% chance after each action
--smart-distractions     # Use LLM for contextual distractions
```

**Audit Log Output:**
```json
{
  "session_timestamp": "20260115_143052",
  "workflow_context": "Payment Processing",
  "mode": "smart",
  "frequency": 0.2,
  "total_distractions": 5,
  "distractions": [
    {"type": "browser", "action": "check exchange rate", "timestamp": "..."},
    {"type": "pdf", "action": "review document", "timestamp": "..."}
  ]
}
```

#### 3.2.6 Extractors (`analyzer/extractors/`)

| File | Purpose |
|------|---------|
| `frame_extractor.py` | Extracts frames from video at specified FPS/interval |

**NEW**: FPS-based extraction with frame saving:
```python
extractor = FrameExtractor(FrameExtractionConfig(fps=1.0))  # 1 FPS default
frames = extractor.extract(video_path)

# Save frames as artifacts
for i, frame in enumerate(frames):
    frame.image.save(f"frames/frame_{i:04d}.jpg")
```

#### 3.2.7 Models (`analyzer/models/`)

Pydantic models for data validation.

| Model | Purpose |
|-------|---------|
| `WorkflowDefinition` | Complete workflow with screens and actions |
| `Screen` | Single screen/page definition |
| `UIElement` | Form fields, buttons, labels |
| `Action` | User action (click, type, navigate, etc.) |
| `Frame` | Extracted video frame with metadata |

#### 3.2.8 CLI (`analyzer/cli.py`)

Command-line interface powered by Click.

| Command | Purpose |
|---------|---------|
| `analyze` | Traditional CV-based video analysis |
| `analyze-vlm` | VLM-powered video analysis |
| `extract-frames` | Extract frames from video |
| `validate` | Validate workflow JSON |
| `playback` | Standalone OS-level playback |
| `playback-verified` | **NEW** Verified playback with VLM |
| `extend` | Extend workflow into multi-hour session |
| `from-prompt` | Generate workflow from text prompt |
| `extend-video` | Analyze video + extend in one step |
| `check-vlm` | Check VLM availability |
| `check-playback` | Check OS control permissions |

**NEW CLI Options for analyze-vlm:**
```bash
analyzer analyze-vlm -i video.mov -o workflow.json \
    --fps 1.0 \              # Frame extraction rate (default 1 FPS)
    --save-frames ./frames    # Save extracted frames as artifacts
```

---

### 3.3 Generator (Python)

**Location**: `analyzer/analyzer/generator.py`

**NEW**: Python-based app generator with orchestrator bundling.

#### 3.3.1 PythonAppGenerator

Generates complete Electron apps from workflow definitions:
- `package.json` with electron-builder config
- `main/index.js` - Electron main process with IPC handlers
- `renderer/index.html` - UI with control panel
- `renderer/renderer.js` - Screen navigation and orchestrator launch
- `renderer/styles.css` - Dynamic styling based on selected style
- `renderer/workflow.json` - Embedded workflow
- `orchestrator/` - Bundled Python orchestrator

#### 3.3.2 UI Styles

| Style | Description |
|-------|-------------|
| `modern` | Dark theme, rounded corners, animations |
| `sap` | Classic 2000s enterprise (SAP-like) |
| `dos` | 80s DOS terminal aesthetic |
| `win95` | Windows 95/98 classic look |
| `win2k` | Windows 2000/XP style |

#### 3.3.3 Control Panel (NEW)

Generated apps include a control panel:
```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ ▶ Play  ⏸ Pause  ■ Stop  ↺ Reset  [✓] Verify  [✓] Distractions  [20%]  [✓] Loop  Ready │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

| Button | Action |
|--------|--------|
| **▶ Play** | Launch bundled orchestrator |
| **⏸ Pause / ▶ Resume** | Pause/resume playback (SIGSTOP/SIGCONT) |
| **■ Stop** | Terminate and reset orchestrator |
| **↺ Reset** | Reset to first screen |

| Checkbox | Purpose |
|----------|---------|
| **🔍 Verify** | Enable VLM verification |
| **💭 Distractions** | Enable random distractions |
| **🧹 Cleanup** | Clean screenshots after session |
| **🔄 Loop** | Continuous playback (restart when done) |

| Dropdown | Options |
|----------|---------|
| **Provider** | Local (moondream) or Gemini |
| **Distraction %** | 10%, 20%, 30%, 50% |

**Status Indicator:**
| Status | Color |
|--------|-------|
| Ready | Gray |
| Running... | 🟢 Green |
| Paused | 🟠 Amber |
| Complete | 🟢 Green (bold) |
| Error | 🔴 Red |

#### 3.3.4 Orchestrator Bundling (NEW)

The generator bundles a standalone Python orchestrator with each app using PyInstaller.

**Bundle Contents:**
```
app/orchestrator/
├── orchestrator              # PyInstaller executable (macOS/Linux)
├── orchestrator.exe          # PyInstaller executable (Windows)
├── orchestrator_bundle.py    # Python source (fallback)
├── requirements.txt
└── README.md
```

**Features:**
- Self-contained executable (no Python required on target)
- Includes: pyautogui, pynput, httpx, PIL
- VLM verification support
- Distraction agent support
- Screenshot cleanup option

---

### 3.4 Generated Apps (Output)

**Location**: `output/`

Generated Electron applications.

#### Structure of Generated App:
```
output/<app-name>/
├── package.json
├── workflow.json              # Copy of workflow
├── frames/                    # NEW: Extracted video frames (if from video)
│   ├── frame_0000.jpg
│   ├── frame_0001.jpg
│   └── ...
├── src/
│   ├── main/
│   │   └── index.js          # Electron main process + IPC
│   └── renderer/
│       ├── index.html        # App shell with control panel
│       ├── renderer.js       # UI logic + orchestrator launch
│       ├── styles.css        # Dynamic styling
│       └── workflow.json     # Embedded workflow
└── orchestrator/             # NEW: Bundled Python orchestrator
    ├── orchestrator          # Standalone executable
    ├── orchestrator_bundle.py
    ├── requirements.txt
    └── README.md
```

#### IPC Handlers (for Coordinated Playback):

| Handler | Purpose |
|---------|---------|
| `/status` | Get app status and window position |
| `/elements` | Returns element positions {id, bounds} |
| `/navigate/:screenId` | Navigates to specific screen |
| `/focus-window` | Brings app to foreground |
| `start-orchestrator` | **NEW** Launch bundled orchestrator |
| `stop-orchestrator` | **NEW** Stop orchestrator |

---

## 4. Data Flow

### 4.1 Video → Workflow (VLM Analysis)

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Video     │────▶│   Frame     │────▶│    VLM      │────▶│  Workflow   │
│   (.mov)    │     │  Extractor  │     │  Analyzer   │     │   (JSON)    │
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
                           │                   │
                           ▼                   ▼
                    frames/*.jpg         API calls to
                    (at 1 FPS default)   Ollama/Gemini
                           │
                           ▼
                    Saved as artifacts
                    (optional)
```

### 4.2 Workflow → Extended Session

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Base      │────▶│  Workflow   │────▶│    LLM      │────▶│  Extended   │
│  Workflow   │     │  Extender   │     │  Data Gen   │     │  Session    │
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
                           │                   │
                    Calculates              Generates
                    iterations              contextual
                    needed                  mock data
```

### 4.3 Prompt → Workflow

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Text      │────▶│   Prompt    │────▶│  Template   │────▶│  Workflow   │
│   Prompt    │     │   Parser    │     │  + LLM Data │     │   (JSON)    │
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
                           │                   │
                    Detects keywords     Optional: LLM
                    (login, payment,     designs full
                    form, etc.)          structure
```

### 4.4 Workflow → Verified Playback (NEW)

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  Workflow   │────▶│  Electron   │◀───▶│  Verified   │────▶│   Audit     │
│   (JSON)    │     │    App      │     │ Orchestrator│     │    Log      │
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
                           │                   │
                    Serves UI              Controls OS
                    via IPC               + Screenshots
                                          + VLM Verify
                                          + Recovery
                                          + Distractions
```

---

## 5. Workflow Schema

**Location**: `schemas/workflow.schema.json`

### Core Structure

```json
{
  "id": "workflow_001",
  "name": "Payment Processing",
  "description": "...",
  "created_at": "2026-01-14T...",
  "source": "video|prompt|llm_generated",
  "style": "sap|modern|dos|win95",
  
  "screens": [...],
  "actions": [...],
  "start_screen_id": "screen_login"
}
```

### Screen Definition

```json
{
  "id": "screen_payment",
  "name": "Payment Entry",
  "description": "...",
  "width": 1200,
  "height": 800,
  "elements": [
    {
      "id": "amount_field",
      "type": "text|password|select|button|label|heading",
      "label": "Amount",
      "bounds": {"x": 100, "y": 200, "width": 200, "height": 40},
      "options": ["Option A", "Option B"]  // for select
    }
  ]
}
```

### Action Definition

```json
{
  "id": "action_001",
  "type": "click|type|select|navigate|wait|scroll|hotkey",
  "screen_id": "screen_payment",
  "element_id": "amount_field",
  "value": "1500.00",
  "x": 150,
  "y": 220,
  "duration": 1000,
  "delay_before": 500,
  "timestamp": 0
}
```

### Action Types

| Type | Purpose | Key Fields |
|------|---------|------------|
| `click` | Mouse click | `element_id` or `x,y` |
| `type` | Keyboard input | `value` |
| `select` | Dropdown selection | `element_id`, `value` |
| `navigate` | Screen transition | `target_screen_id` |
| `wait` | Pause | `duration` (ms) |
| `scroll` | Scroll action | `x`, `y`, `delta` |
| `hotkey` | Keyboard shortcut | `value` (e.g., "cmd+c") |

---

## 6. Configuration

### 6.1 Analyzer Config (`analyzer/config/default.yaml`)

```yaml
frame_extraction:
  fps: 1.0              # Default 1 FPS (was 30)
  format: jpg
  quality: 85

ui_detection:
  confidence_threshold: 0.5
  model: yolo          # placeholder

workflow_mapping:
  merge_similar_screens: true
  action_detection_threshold: 0.3
```

### 6.2 Environment Variables

| Variable | Purpose |
|----------|---------|
| `GEMINI_API_KEY` | Gemini API authentication |
| `OPENAI_API_KEY` | OpenAI API authentication |
| `OLLAMA_HOST` | Ollama server URL (default: localhost:11434) |
| `SYNTH_PROJECT_PATH` | **NEW** Project root for packaged app |

---

## 7. Dependencies

### Python (analyzer/requirements.txt)

```
opencv-python      # Video processing
pillow            # Image handling
numpy             # Numerical operations
pydantic          # Data validation
pyyaml            # YAML config
click             # CLI framework
httpx             # Async HTTP client (VLM APIs)
pyautogui         # Mouse/keyboard control
pynput            # Input device control
pyinstaller       # NEW: Orchestrator bundling
```

### Node.js (webapp/package.json, generator/package.json)

```json
{
  "electron": "^28.0.0",
  "electron-builder": "^24.0.0",
  "typescript": "^5.0.0"
}
```

---

## 8. Directory Structure

```
synth-endpoint/
├── analyzer/                    # Python analysis engine
│   ├── analyzer/
│   │   ├── __init__.py
│   │   ├── cli.py              # CLI commands
│   │   ├── config.py           # Configuration models
│   │   ├── pipeline.py         # Analysis pipeline
│   │   ├── session_generator.py # Session/prompt generation
│   │   ├── generator.py        # NEW: Python app generator + orchestrator
│   │   ├── extractors/
│   │   │   └── frame_extractor.py
│   │   ├── detectors/
│   │   │   ├── ui_detector.py
│   │   │   └── action_detector.py
│   │   ├── mappers/
│   │   │   └── workflow_mapper.py
│   │   ├── models/
│   │   │   ├── workflow.py
│   │   │   ├── frame.py
│   │   │   └── detection.py
│   │   ├── vlm/
│   │   │   ├── client.py
│   │   │   ├── analyzer.py
│   │   │   └── prompts.py
│   │   └── playback/
│   │       ├── os_controller.py
│   │       ├── workflow_player.py
│   │       ├── coordinated_player.py
│   │       └── verified_orchestrator.py  # NEW
│   ├── config/
│   │   └── default.yaml
│   ├── tests/
│   ├── requirements.txt
│   └── pyproject.toml
│
├── webapp/                      # NEW: Synth Endpoint Studio
│   ├── src/
│   │   ├── main/
│   │   │   ├── index.js        # Electron main process
│   │   │   └── preload.js      # Preload script
│   │   └── renderer/
│   │       ├── index.html      # Studio UI
│   │       ├── renderer.js     # UI logic
│   │       ├── presets.js      # Business/style presets
│   │       └── styles.css      # Styling
│   └── package.json
│
├── generator/                   # TypeScript app generator (legacy)
│   ├── src/
│   │   ├── auto-generator.ts
│   │   ├── builder/ui-builder.ts
│   │   ├── engine/workflow-engine.ts
│   │   ├── simulator/behavior-simulator.ts
│   │   ├── main/index.ts
│   │   ├── cli/generate.ts
│   │   └── types/workflow.ts
│   ├── package.json
│   └── tsconfig.json
│
├── scripts/                     # NEW: Convenience scripts
│   ├── run-synth.sh            # Start/build Synth Studio
│   ├── generate-app.sh         # CLI app generation
│   └── README.md
│
├── output/                      # Generated Electron apps
│   └── <app-name>/
│       ├── workflow.json
│       ├── frames/             # NEW: Extracted frames
│       ├── src/
│       └── orchestrator/       # NEW: Bundled orchestrator
│
├── examples/                    # Sample data
│   ├── Credit Card Payments 102125.mov
│   ├── frames/
│   └── *.json                  # Sample workflows
│
├── schemas/
│   └── workflow.schema.json
│
├── docs/
│   ├── ARCHITECTURE.md         # This document
│   └── CONTRIBUTING.md
│
└── README.md
```

---

## 9. CLI Reference

### Analysis Commands

```bash
# VLM-powered video analysis (NEW: FPS and frame saving)
analyzer analyze-vlm -i video.mov -o workflow.json -p gemini -k $API_KEY \
    --fps 1.0 --save-frames ./frames

# Extract frames only
analyzer extract-frames -i video.mov -o frames/ --fps 1.0

# Check VLM availability
analyzer check-vlm
```

### Session Generation Commands

```bash
# Extend workflow into multi-hour session
analyzer extend -w base.json -o 8h-session.json -d 8 -V 0.4 -k $GEMINI_KEY

# Generate from text prompt (with style)
analyzer from-prompt \
    -p "Login, process payment, confirm" \
    -o workflow.json \
    -n "Payment Flow" \
    -s sap \
    -i 5 \
    -k $GEMINI_KEY

# Generate with LLM-designed structure
analyzer from-prompt \
    -p "Medical clinic check-in" \
    -o clinic.json \
    --llm-structure \
    -k $GEMINI_KEY

# Analyze video and extend in one step
analyzer extend-video -v recording.mov -o session.json -d 4 -g
```

### Playback Commands

```bash
# Standalone playback
analyzer playback -w workflow.json --speed 1.0

# NEW: Verified playback with VLM
analyzer playback-verified -w workflow.json \
    --provider gemini \
    --api-key $GEMINI_KEY \
    --max-retries 3

# Check OS control permissions
analyzer check-playback
```

### Orchestrator Commands (NEW)

```bash
# Run bundled orchestrator directly
./orchestrator --workflow workflow.json --app-url http://localhost:9876

# With verification
./orchestrator --workflow workflow.json --verify --provider gemini -k $KEY

# With distractions
./orchestrator --workflow workflow.json --distractions --distraction-freq 0.3

# With cleanup
./orchestrator --workflow workflow.json --verify --cleanup

# With continuous looping
./orchestrator --workflow workflow.json --loop

# Full options
./orchestrator --workflow workflow.json \
    --verify --provider gemini -k $KEY \
    --distractions --distraction-freq 0.2 \
    --cleanup --loop
```

---

## 10. Integration Points

### 10.1 VLM Provider Interface

All VLM providers implement:

```python
async def analyze_image(image: PIL.Image, prompt: str) -> str
async def analyze_images(images: List[PIL.Image], prompt: str) -> str
```

### 10.2 Electron IPC Protocol

HTTP endpoints exposed by generated apps (port 9876):

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/status` | GET | Get app status and window position |
| `/elements` | GET | Get element positions |
| `/navigate/:screenId` | POST | Navigate to screen |
| `/focus-window` | POST | Focus window |

IPC Handlers (internal):

| Handler | Purpose |
|---------|---------|
| `start-orchestrator` | Launch bundled orchestrator |
| `pause-orchestrator` | Pause orchestrator (SIGSTOP) |
| `resume-orchestrator` | Resume orchestrator (SIGCONT) |
| `stop-orchestrator` | Stop orchestrator |
| `orchestrator-output` | Stream orchestrator output |
| `orchestrator-stopped` | Orchestrator exit notification |

### 10.3 LLM Data Generation Interface

```python
async def generate_dataset(
    context: str,      # Workflow description
    data_type: str,    # vendor_name, email, amount, etc.
    count: int         # Number of values
) -> List[str]
```

### 10.4 Distraction Agent Interface (NEW)

```python
class DistractionAgent:
    async def setup(workflow_name: str, workflow_desc: str)
    def should_distract() -> bool
    async def perform_distraction(distraction: dict = None) -> bool
    def save_log(output_dir: str) -> str
```

---

## 11. Key Design Decisions

1. **Workflow as JSON**: Universal interchange format between components
2. **Async throughout**: VLM/LLM calls are async for parallelism
3. **Fallback data**: Static generators when LLM unavailable
4. **Coordinated playback**: Python controls OS, Electron provides UI state
5. **IPC over HTTP**: Simple protocol for cross-process communication
6. **Template + LLM hybrid**: Templates for structure, LLM for data/variation
7. **macOS title bar offset**: Dynamic calculation from window metrics
8. **VLM Verification**: Self-healing playback catches and recovers from errors
9. **Distraction simulation**: Realistic multi-tasking makes sessions more authentic
10. **Frame artifact saving**: Preserves VLM input for debugging and auditing
11. **PyInstaller bundling**: Self-contained orchestrator for distribution
12. **Consistent bundle ID**: All generated apps share `com.innervision.synth.app` for single accessibility permission grant
13. **Unix signals for pause**: SIGSTOP/SIGCONT for true process pause/resume
14. **24/7 continuous mode**: Automated random generation for hands-off testing

---

## 12. Packaging & Distribution

### Current State

The Synth Endpoint Studio can be packaged as a standalone app, but requires the analyzer Python environment to be installed on the system.

### Packaging Commands

```bash
./scripts/run-synth.sh --build       # Current platform
./scripts/run-synth.sh --build-all   # macOS + Windows
./scripts/run-synth.sh --build-mac   # macOS only
./scripts/run-synth.sh --build-win   # Windows only
```

### Packaged App Requirements

When running the packaged .app:
1. Synth-endpoint project must exist at a known location
2. Python venv must be set up with dependencies
3. Or set `SYNTH_PROJECT_PATH` environment variable

### Long-term Packaging Solution

**Recommended approach: Electron + Bundled Python**

```
Synth Endpoint Studio.app/
├── Contents/
│   ├── MacOS/
│   │   └── Synth Endpoint Studio  # Electron
│   └── Resources/
│       ├── app/                   # Electron app
│       └── analyzer/              # Bundled Python
│           ├── bin/
│           │   └── python         # Standalone Python
│           ├── lib/
│           │   └── python3.x/     # Standard library
│           └── site-packages/     # Dependencies
```

**Implementation steps:**
1. Use [python-build-standalone](https://github.com/indygreg/python-build-standalone) for portable Python
2. Bundle with electron-builder's `extraResources`
3. Install pip packages during build
4. Reference bundled Python in main process

**Alternative: Cloud Backend**
- Move heavy Python processing to cloud API
- Electron app becomes thin client
- Eliminates Python bundling complexity

---

## 13. Future Considerations

- **Fully bundled distribution**: Bundle Python with the app for true standalone
- **Windows support**: Test and adapt OS controller for Windows
- **More VLM models**: Claude, local models via llama.cpp
- **Recording mode**: Capture real user sessions
- **Visual diffing**: Compare generated vs original workflows
- **Multi-monitor**: Handle multiple display configurations
- **Accessibility events**: Use OS accessibility APIs for element detection
- **Cloud deployment**: One-click AWS/GCP/Azure deployment
- **Session analytics**: Track and analyze synthetic session quality

---

*Last updated: January 16, 2026*
