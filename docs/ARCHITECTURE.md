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

### Key Use Case

```
[User Screen Recording] 
    → [Video Analysis (VLM)]
    → [Workflow Definition (JSON)]
    → [Session Extension (LLM)]
    → [Electron App Generation]
    → [OS-Level Playback]
    → [Synthetic Test Data]
```

---

## 2. High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           SYNTH ENDPOINT                                     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌──────────────────────┐     ┌──────────────────────┐                      │
│  │     ANALYZER         │     │     GENERATOR        │                      │
│  │     (Python)         │     │   (TypeScript)       │                      │
│  │                      │     │                      │                      │
│  │  • Video Analysis    │     │  • Electron Apps     │                      │
│  │  • VLM Integration   │────▶│  • UI Building       │                      │
│  │  • Session Generation│     │  • Behavior Sim      │                      │
│  │  • OS Playback       │◀────│  • IPC Control       │                      │
│  │                      │     │                      │                      │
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

### 3.1 Analyzer (Python)

**Location**: `analyzer/`

The Python-based analysis and generation engine.

#### 3.1.1 VLM Module (`analyzer/vlm/`)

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

#### 3.1.2 Session Generator (`analyzer/session_generator.py`)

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

#### 3.1.3 Playback Module (`analyzer/playback/`)

OS-level control for realistic workflow replay.

| File | Purpose |
|------|---------|
| `os_controller.py` | Low-level mouse/keyboard control (pyautogui) |
| `workflow_player.py` | Standalone workflow replay |
| `coordinated_player.py` | Coordinated playback with Electron app |

**CoordinatedPlayer** Features:
- Connects to Electron app via HTTP (port 3456)
- Queries element positions dynamically
- Handles screen transitions
- Focuses window before actions
- Accounts for macOS title bar offset (28px)
- State-aware: verifies current screen before actions

```python
# Coordinated playback flow
player = CoordinatedPlayer(workflow, app_url="http://localhost:3456")
await player.connect()
await player.focus_window()
await player.play_workflow()
```

#### 3.1.4 Extractors (`analyzer/extractors/`)

| File | Purpose |
|------|---------|
| `frame_extractor.py` | Extracts frames from video at specified FPS/interval |

```python
extractor = FrameExtractor(FrameExtractionConfig(fps=30))
frames = extractor.extract(video_path)
```

#### 3.1.5 Models (`analyzer/models/`)

Pydantic models for data validation.

| Model | Purpose |
|-------|---------|
| `WorkflowDefinition` | Complete workflow with screens and actions |
| `Screen` | Single screen/page definition |
| `UIElement` | Form fields, buttons, labels |
| `Action` | User action (click, type, navigate, etc.) |
| `Frame` | Extracted video frame with metadata |

#### 3.1.6 CLI (`analyzer/cli.py`)

Command-line interface powered by Click.

| Command | Purpose |
|---------|---------|
| `analyze` | Traditional CV-based video analysis |
| `analyze-vlm` | VLM-powered video analysis |
| `extract-frames` | Extract frames from video |
| `validate` | Validate workflow JSON |
| `playback` | Standalone OS-level playback |
| `extend` | Extend workflow into multi-hour session |
| `from-prompt` | Generate workflow from text prompt |
| `extend-video` | Analyze video + extend in one step |
| `check-vlm` | Check VLM availability |
| `check-playback` | Check OS control permissions |

---

### 3.2 Generator (TypeScript/Electron)

**Location**: `generator/`

Generates Electron desktop applications from workflow definitions.

#### 3.2.1 Auto Generator (`generator/src/auto-generator.ts`)

Programmatically creates Electron apps:
- Generates `package.json`, `index.js`, `index.html`
- Creates screen HTML files from workflow screens
- Generates CSS styles
- Sets up IPC handlers for coordinated playback

#### 3.2.2 UI Builder (`generator/src/builder/ui-builder.ts`)

Renders UI elements:
- Text inputs, password fields
- Select dropdowns
- Buttons
- Labels and headings
- Tables

#### 3.2.3 Workflow Engine (`generator/src/engine/workflow-engine.ts`)

Manages workflow execution state:
- Current screen tracking
- Action sequencing
- Navigation handling

#### 3.2.4 Behavior Simulator (`generator/src/simulator/behavior-simulator.ts`)

Human-like behavior patterns:
- Typing speed variation
- Mouse movement curves
- Click timing
- Pause patterns

---

### 3.3 Generated Apps (Output)

**Location**: `output/`

Generated Electron applications.

#### Structure of Generated App:
```
output/<app-name>/
├── package.json
├── src/
│   ├── main/
│   │   └── index.js          # Electron main process
│   └── renderer/
│       ├── index.html        # App shell
│       ├── renderer.js       # UI logic + IPC
│       ├── styles.css        # Styling
│       └── workflow.json     # Embedded workflow
└── src/screens/
    └── screen_*.html         # Individual screen templates
```

#### IPC Handlers (for Coordinated Playback):

| Handler | Purpose |
|---------|---------|
| `get-elements` | Returns element positions {id, bounds} |
| `get-current-screen` | Returns current screen ID |
| `navigate-to` | Navigates to specific screen |
| `focus-window` | Brings app to foreground |
| `reset-app` | Resets to initial state |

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
                    (at interval)        Ollama/Gemini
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

### 4.4 Workflow → Playback

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  Workflow   │────▶│  Electron   │◀───▶│ Coordinated │
│   (JSON)    │     │    App      │     │   Player    │
└─────────────┘     └─────────────┘     └─────────────┘
                           │                   │
                    Serves UI              Controls
                    via IPC               mouse/keyboard
                                          via pyautogui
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
  fps: 30              # or interval: 5.0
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
pynput            # Input device control (fallback)
```

### Node.js (generator/package.json)

```json
{
  "electron": "^28.0.0",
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
│   │   ├── generator.py        # Python wrapper for app gen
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
│   │       └── coordinated_player.py
│   ├── config/
│   │   └── default.yaml
│   ├── tests/
│   ├── requirements.txt
│   └── pyproject.toml
│
├── generator/                   # TypeScript app generator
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
├── output/                      # Generated Electron apps
│   ├── credit-card-payments-app/
│   ├── auto-generated-app/
│   └── vlm-generated-app/
│
├── examples/                    # Sample data
│   ├── Credit Card Payments 102125.mov
│   ├── frames/                  # Extracted frames
│   ├── credit-card-payments-workflow.json
│   ├── sample-workflow.json
│   ├── llm-restaurant-workflow.json
│   ├── llm-clinic-workflow.json
│   └── llm-extended-session.json
│
├── schemas/
│   └── workflow.schema.json     # JSON Schema definition
│
├── docs/
│   ├── ARCHITECTURE.md          # This document
│   └── CONTRIBUTING.md
│
└── README.md
```

---

## 9. CLI Reference

### Analysis Commands

```bash
# VLM-powered video analysis
analyzer analyze-vlm -i video.mov -o workflow.json -p gemini -k $API_KEY

# Extract frames only
analyzer extract-frames -i video.mov -o frames/ --fps 30

# Check VLM availability
analyzer check-vlm
```

### Session Generation Commands

```bash
# Extend workflow into multi-hour session
analyzer extend -w base.json -o 8h-session.json -d 8 -V 0.4 -k $GEMINI_KEY

# Generate from text prompt
analyzer from-prompt \
    -p "Login, process payment, confirm" \
    -o workflow.json \
    -n "Payment Flow" \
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

# Check OS control permissions
analyzer check-playback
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

HTTP endpoints exposed by generated apps:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/elements` | GET | Get element positions |
| `/api/screen` | GET | Get current screen |
| `/api/navigate` | POST | Navigate to screen |
| `/api/focus` | POST | Focus window |
| `/api/reset` | POST | Reset to initial state |

### 10.3 LLM Data Generation Interface

```python
async def generate_dataset(
    context: str,      # Workflow description
    data_type: str,    # vendor_name, email, amount, etc.
    count: int         # Number of values
) -> List[str]
```

---

## 11. Key Design Decisions

1. **Workflow as JSON**: Universal interchange format between components
2. **Async throughout**: VLM/LLM calls are async for parallelism
3. **Fallback data**: Static generators when LLM unavailable
4. **Coordinated playback**: Python controls OS, Electron provides UI state
5. **IPC over HTTP**: Simple protocol for cross-process communication
6. **Template + LLM hybrid**: Templates for structure, LLM for data/variation
7. **macOS title bar offset**: 28px adjustment for accurate mouse targeting

---

## 12. Future Considerations

- **Windows support**: Test and adapt OS controller for Windows
- **More VLM models**: Claude, local models via llama.cpp
- **Recording mode**: Capture real user sessions
- **Visual diffing**: Compare generated vs original workflows
- **Multi-monitor**: Handle multiple display configurations
- **Accessibility events**: Use OS accessibility APIs for element detection

---

*Last updated: January 2026*
