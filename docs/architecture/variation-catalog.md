# Variation Catalog and Windows Worker

> Seeded workflow catalogs for continuously exercising Innervision Desktop on a
> logged-in Windows endpoint.

## Data Flow

```text
Local workflow templates
        |
        v
generate-variation-catalog.py
        |
        +-- workflows/*.json
        +-- apps/* (generated Electron source)
        `-- manifest.json (hashes, profile, style, counts)
                    |
                    v
         windows-synth-24x7.ps1
                    |
                    +-- Electron mock application
                    +-- Python OS-level orchestrator
                    `-- Innervision Desktop capture/upload
```

Catalog generation is deterministic for a fixed seed. It rewrites screen and
element identifiers together with their action references, validates every
screen/target/select relationship, bounds wait actions, and adds non-targeted
fields to vary the visible UI.

## Generate a Catalog

```bash
PYTHONPATH=analyzer python scripts/generate-variation-catalog.py \
  --count 300 \
  --seed 20260806 \
  --apps \
  --output variation-catalog
```

No model is called by the default catalog path. The manifest records the source
template hashes, workflow/app hashes, business profile, style, field count, and
catalog seed so a deployed catalog can be audited and reproduced.

## Windows Runtime

The rotator must run in a logged-in interactive session. Session 0 services,
Azure Run Command, and disconnected RDP desktops cannot reliably provide the
rendered surface required by mouse/keyboard automation.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows-synth-24x7.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -ElectronExe C:\qa\synth-catalog\electron\electron.exe `
  -DesktopExe "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe"
```

Before it reads the manifest, spends on a provider, or starts a rotation, the
worker runs fail-closed viability gates:

- `-MinimumFreeDiskGB 10.0` checks the `-OutputRoot` volume.
- Explorer must be owned by the current Windows identity in the worker's
  nonzero session; an Explorer process in another user/session does not pass.
- `-MinimumPrimaryDisplayWidth 1920`,
  `-MinimumPrimaryDisplayHeight 1080`, `-MinimumDisplayDpi 96`, and
  `-MaximumDisplayDpi 240` gate measured primary-display geometry.
- `-RequiredDesktopVersion 0.3.5` is an exact product/file metadata match, and
  `-DesktopStabilitySeconds 10` requires the exact executable to remain healthy
  in the worker session after launch or reuse.
- `-TargetAuthProbeUrl ''` is disabled by default. When supplied, the bearer
  value comes only from the environment variable named by
  `-TargetAuthTokenEnvironmentVariable` (default
  `SYNTH_TARGET_AUTH_TOKEN`). The URL must be HTTPS with no user info, query, or
  fragment.
- `-PlaybackMode deterministic` and `-GeminiModel ''` preserve the deployed
  no-LLM runtime. `-PlaybackMode verified -GeminiModel <model>` requires
  `GEMINI_API_KEY` and issues only a model metadata/capability request.
- `-PreflightHttpTimeoutSeconds 15` bounds each optional HTTP probe.

Bearer and Gemini secrets are environment-only and are sent as
`Authorization` and `x-goog-api-key` headers, respectively. They are never
placed in argv, URLs, JSONL state, or exception text. HTTP redirects fail, and
diagnostics are sanitized. A passing run emits `preflight_passed` with
non-secret measurements before any `catalog_loaded` or rotation event.

The worker:

- validates manifest, workflow, and generated-app hashes before launch;
- rotates variants without immediately repeating recent entries;
- supervises and tears down the complete Electron/orchestrator process tree;
- keeps the required Innervision Desktop version alive;
- prunes old run artifacts by age and total size;
- never forwards credential-like environment variables to generated apps,
  except `GEMINI_API_KEY` alone when verified playback explicitly requires it.

Runtime state is append-only JSONL under `rotator-output/`:

- `heartbeat.jsonl` contains current variant, process IDs, liveness, and deadline;
- `state.jsonl` records preflight measurements, catalog load, rotations,
  restarts, and sanitized fatal errors;
- `STOP` requests a graceful stop.

Task Scheduler should launch the worker with an interactive-token `At log on`
trigger, restart-on-failure, and no execution time limit.

