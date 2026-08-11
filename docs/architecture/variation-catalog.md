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

The worker:

- validates manifest, workflow, and generated-app hashes before launch;
- rotates variants without immediately repeating recent entries;
- supervises and tears down the complete Electron/orchestrator process tree;
- keeps the required Innervision Desktop version alive;
- prunes old run artifacts by age and total size;
- never forwards credential-like environment variables to generated apps.

Runtime state is append-only JSONL under `rotator-output/`:

- `heartbeat.jsonl` contains current variant, process IDs, liveness, and deadline;
- `state.jsonl` records catalog load, rotations, restarts, and fatal errors;
- `STOP` requests a graceful stop.

Task Scheduler should launch the worker with an interactive-token `At log on`
trigger, restart-on-failure, and no execution time limit.

