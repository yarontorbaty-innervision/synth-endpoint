# Orchestrator

> OS-level workflow playback engine with VLM verification and distraction simulation.

**Location**: Bundled per generated app in `orchestrator/orchestrator_bundle.py`  
**Source**: `analyzer/analyzer/orchestrator/` (assembled by `bundler.py`)

## Architecture

```
Orchestrator Process
├── HumanBehavior         # Seeded timing, paths, typing, and scroll policy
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

Verification mode and human behavior profile are independent. The Windows rotator uses simple/model-free playback with the `normal` human behavior profile.

## Human Behavior Profiles

| Profile | Behavior |
|---------|----------|
| `off` | Legacy single-segment mouse movement and `typewrite` cadence; no added think, hover, or typo behavior |
| `normal` | Seeded curved mouse paths, visible pre-click hover, realistic typing cadence, rare corrected typos, and occasional safe hesitation |
| `careful` | Slower movement and typing, longer reading/hover pauses, and a lower corrected-typo rate |
| `deterministic` | Seeded human-like paths and cadence with no typo injection |

When `--behavior-profile` is omitted, `settings.humanize_behavior: true` selects `normal`; otherwise playback uses `off`. Seed precedence is `--behavior-seed`, `catalog.variation_seed`, then a stable hash of workflow `id` (falling back to the workflow name). The distraction agent receives an independently derived seed so enabling human path or typing features does not make distraction choices depend on unrelated RNG calls.

Humanized mouse movement uses an eased cubic curve, per-action `mouse_speed`, and at most three pixels of landing jitter around the resolved center. Clicks pause visibly over the target before pressing. Humanized typing interprets catalog `typing_speed` values above 20 as words per minute, converts them to characters per second, and clamps all values to profile-specific human ranges. It types per character with cadence jitter and additional word/punctuation pauses. Normal and careful profiles may enter an adjacent-key typo and immediately backspace it; deterministic mode, `--no-typos`, and password fields never inject typos. Catalog enrichment restricts typed action values to printable ASCII, which the current pyautogui/pynput path can emit portably; arbitrary Unicode values in manually authored workflows are not guaranteed.

`delay_before` is used only by humanized profiles. Values greater than 10 are interpreted as milliseconds, matching catalog output; smaller values are seconds. Explicit delay, reading time, think time, and optional hesitation share a 3.5-second pre-action cap after global speed scaling. Mouse, hover, character, scroll, and total typing sleep also have hard caps. Verified retries skip optional pre-action delays and use only the minimum required pre-click hover, keeping recovery bounded.

Explicit `scroll` actions accept `value`, `amount`, `delta`, or `direction`. Pixel-like values such as `-300` are normalized to wheel ticks and clamped to eight ticks per action; humanized profiles split the action into small chunks with bounded pauses. Before issuing wheel input, both players click an anchor inside the live renderer-reported content pane. If those bounds are unavailable or empty, playback emits no wheel input and records the action as failed.

`select` actions resolve the target on `action.screen_id`, reject values absent from that control's options, and use native keyboard option navigation rather than typing the label. Success is recorded only when the renderer ground-truth response reports the exact selected value. Scroll-to-find uses the same required content-pane anchor as explicit scroll actions, so a persistent sidebar cannot capture the wheel event.

## OSController

```python
behavior = HumanBehavior.from_workflow(workflow, profile="normal", speed=0.8)
controller = OSController(speed=0.8, behavior=behavior)
controller.move_to(x, y, duration=0.3, mouse_speed=1.1)
controller.click(x, y)                    # Mouse click
controller.type_text("hello", typing_speed=55)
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

The explicit `api_key` constructor argument remains available to trusted programmatic callers. The bundled command line never accepts a credential value: it reads `GEMINI_API_KEY` from the environment when Gemini verification or smart distractions are requested and fails before loading the workflow when that variable is absent.

`--verify-sample-rate` and `SYNTH_VLM_SAMPLE_RATE` default to `0.10` and accept any explicit value from `0` through `1`. A deterministic accumulator preserves exact boundary behavior (`0` never verifies and `1` always verifies) and converges to the configured rate without reducing values such as `0.75` or `0.4` to a rounded fixed interval. Gemini usage records price both candidate and thought tokens at the output-token rate.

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

Random template selection and distraction frequency checks use the behavior-derived RNG seed. Smart distraction content still depends on the configured model and is not enabled by the 24/7 catalog worker.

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
GEMINI_API_KEY=... orchestrator_bundle.py \
    --workflow workflow.json \
    --app-url http://localhost:9876 \
    --speed 0.8 \
    --verify --provider gemini \
    --retries 3 \
    --screenshots /tmp/synth-screenshots \
    --cleanup \
    --loop \
    --distractions --distraction-freq 0.2 \
    --smart-distractions \
    --behavior-profile normal \
    --behavior-seed 12345 \
    --no-typos \
    --pause-flag /tmp/synth-pause-1234
```

`--api-key`, `--gemini-key`, and the former `-k` alias are rejected. Rejected secret flags are reported without echoing the following value. Run `analyzer preflight --provider gemini --model gemini-3.5-flash-lite` before starting spend-bearing verified playback to validate the environment credential with a metadata-only request.
