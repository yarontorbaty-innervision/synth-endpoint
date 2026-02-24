# Orchestrator

> OS-level workflow playback engine with VLM verification and distraction simulation.

**Location**: Bundled per generated app in `orchestrator/orchestrator_bundle.py`  
**Template source**: `analyzer/analyzer/generator.py` (`_write_orchestrator()`)

## Architecture

```
Orchestrator Process
├── OSController          # pyautogui mouse/keyboard control
├── VLMVerifier           # Screenshot → Gemini/Ollama verification
├── DistractionAgent      # Simulated workplace interruptions
├── VerifiedOrchestrator  # Main playback loop (with VLM)
└── SimplePlayer          # Lightweight playback (no VLM)
```

## Playback Modes

### Simple Mode (default)
- Iterates through screens
- Clicks, types, selects based on element coordinates
- No screenshot verification
- Fastest execution

### Verified Mode (`--verify`)
- Takes screenshot after each action
- Sends to VLM (Gemini or local Ollama) for verification
- Confidence scoring (0-100%)
- Automatic recovery on failure (retry, scroll, escape, etc.)

## OSController

```python
controller = OSController(speed=0.8)
controller.move_to(x, y, duration=0.3)   # Smooth mouse movement
controller.click(x, y)                    # Mouse click
controller.type_text("hello", interval=0.05)  # Keyboard typing
controller.press_key('tab')               # Key press
```

**Cross-platform:**
- `FAILSAFE = False` for headless/RDP environments
- Coordinates clamped to screen bounds (prevents RDP negative coord crashes)
- Screen size cached for efficient clamping

## Coordinate Resolution

Element coordinates are fetched dynamically from the Electron app:

```
Final position = window.x + element.centerX
                 window.y + element.centerY + titleBarHeight
```

- **Window position**: Updated on every `get_elements()` call
- **Title bar height**: Reported by app as `outerHeight - innerHeight`
- **Fallback**: If element not found, types at current cursor position

## VLM Verification

```python
verifier = VLMVerifier(provider="gemini", api_key="...")
success, confidence, recovery = await verifier.verify(
    screenshot, "Clicked submit button", "Form should be submitted"
)
```

**Recovery actions on failure:**

| Action | Description |
|--------|-------------|
| `focus_window` | Bring app to foreground |
| `dismiss_dialog` | Press Escape |
| `press_enter` | Press Enter |
| `scroll_down/up` | Scroll to find elements |
| `wait` | Wait 2 seconds |
| `retry` | Retry the action |
| `skip` | Skip and continue |

## Distraction Agent

Simulates realistic workplace multitasking:

| Type | macOS | Windows |
|------|-------|---------|
| Browser | `open URL` → scroll → `Cmd+W` | `os.startfile(URL)` → scroll → `Alt+F4` |
| PDF | Open Preview → scroll → close | `os.startfile(pdf)` → scroll → close |
| Email | Open Mail → browse → `Cmd+H` | `start mailto:` → browse → `Alt+F4` |
| Calculator | Open Calculator → type numbers | `calc.exe` → type numbers |
| Notes | Open Notes → type note → hide | `notepad.exe` → type → close |
| File browser | Open Finder → navigate → close | `explorer` → navigate → `Alt+F4` |

**Modes:**
- **Random**: Picks from predefined templates
- **Smart** (`--smart-distractions`): LLM generates context-aware distractions

## Pause/Resume

| Platform | Pause | Resume |
|----------|-------|--------|
| macOS/Linux | `SIGSTOP` signal | `SIGCONT` signal |
| Windows | Create flag file (`--pause-flag` path) | Delete flag file |

The orchestrator checks `check_pause()` between every action.

## Loop Mode (`--loop`)

When enabled, the orchestrator restarts from the beginning after completing all iterations:
- Connection retry on failure (5-second delay)
- Countdown skipped after first loop
- Loop counter displayed in output

## CLI Arguments

```bash
orchestrator_bundle.py \
    --workflow workflow.json \
    --app-url http://localhost:9876 \
    --speed 0.8 \
    --verify --provider gemini --api-key $KEY \
    --retries 3 \
    --screenshots /tmp/synth-screenshots \
    --cleanup \
    --loop \
    --distractions --distraction-freq 0.2 \
    --smart-distractions \
    --pause-flag /tmp/synth-pause-1234
```
