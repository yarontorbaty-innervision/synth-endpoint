# Synth Endpoint Scripts

Quick-start scripts for common operations.

## Scripts

### `run-synth.sh` - Start Synth Endpoint Studio

The main control panel for generating and managing synthetic endpoints.

```bash
# Start the studio
./scripts/run-synth.sh

# Build for distribution
./scripts/run-synth.sh --build

# Clean reinstall
./scripts/run-synth.sh --clean
```

### `generate-app.sh` - Generate App from Workflow/Prompt

Create standalone Electron apps directly from the command line.

```bash
# From existing workflow JSON
./scripts/generate-app.sh -w examples/sample-workflow.json -o ./my-app

# From text prompt (uses LLM)
./scripts/generate-app.sh -p "Login and payment workflow" -o ./login-app

# With custom style
./scripts/generate-app.sh -p "Order system" -s sap -o ./sap-app
./scripts/generate-app.sh -p "Retro terminal" -s dos -o ./dos-app
./scripts/generate-app.sh -p "Classic Windows" -s win95 -o ./win-app

# With Gemini API for better generation
GEMINI_API_KEY=... ./scripts/generate-app.sh -p "CRM workflow" --llm-structure -o ./crm
```

Gemini credentials are read only from `GEMINI_API_KEY`; the script rejects credential-valued arguments.

## UI Styles

| Style | Description |
|-------|-------------|
| `modern` | Dark theme, rounded corners, smooth animations |
| `sap` | Classic 2000s enterprise software (SAP-like) |
| `dos` | 80s DOS terminal aesthetic |
| `win95` | Windows 95/98 classic look |

## Requirements

- Node.js 18+
- Python 3.9+
- npm

The scripts will automatically:
- Set up Python virtual environment
- Install dependencies
- Bundle the orchestrator with PyInstaller
