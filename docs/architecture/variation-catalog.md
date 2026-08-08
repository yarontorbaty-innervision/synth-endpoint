# Variation Catalog and Windows Worker

> Seeded workflow catalogs for continuously exercising Innervision Desktop on a
> logged-in Windows endpoint.

## Data Flow

```text
Local workflow templates
        |
        v
innervision-analyze catalog build
        |
        +-- workflows/*.json
        +-- apps/* (generated Electron source)
        `-- manifest.json (hashes, duration, environment allowlist, weight)
                    |
                    v
         innervision-analyze worker run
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
innervision-analyze catalog build \
  --count 10 \
  --seed 20260806 \
  --apps \
  --target-environment stage \
  --weight 1.0 \
  --output variation-catalog
```

The canonical Phase 0 build is an immutable ten-scenario catalog, and
`--count` defaults to `10`. Its deterministic profiles cover finance, CRM,
inventory, HR, order entry, logistics, reporting, clinic, and facilities.
Larger catalogs remain available when an operator explicitly requests a stress
or extended-rotation build with a larger `--count` and a fresh output path;
they are not the canonical Phase 0 baseline.

`--base-workflow PATH` may be repeated; repository examples are used when it is omitted. `--enrich` opts into bounded generation-time Gemini enrichment, with `--model`, `--budget`, and `--cache` configuring `EnrichmentConfig`. `GEMINI_API_KEY` is accepted only from the environment. The output and enrichment-cache paths must be disjoint: neither may equal or contain the other. This check runs before template, cache, model, or output-directory activity. `--dry-run` (or `--plan`) prints a read-only plan without publishing an output directory, writing the cache, or calling a model. Add `--json` for a machine-readable summary.

The Click command publishes the completed staging directory with an atomic no-replace operation: Linux uses `renameat2(RENAME_NOREPLACE)`, macOS uses `renamex_np(RENAME_EXCL)`, and Windows uses `MoveFileExW` without replacement. The final operation fails if another process creates the destination during the build and never replaces that process's directory. A failed build therefore leaves no partial catalog, and rebuilding requires a new output path. The Python generation API retains its owned-directory replacement mode for existing callers; callers that need the immutable contract pass `immutable_output=True`.

No model is called by the default catalog path. The manifest records the source template hashes, workflow/app hashes, business profile, style, field count, catalog seed, and a manifest-level `target_environments` allowlist. The default allowlist is the single safe environment `stage`; every entry must repeat that exact ordered allowlist and has a finite positive `weight` (default `1.0`). Environment values are identifiers, not credentials or endpoints.

Every entry also records `expected_duration_seconds`. Duration-estimation formula version `1` sums:

- Explicit `delay_before` values, interpreting values above `10` as milliseconds and smaller values as seconds to match playback.
- Wait durations in milliseconds.
- A conservative base allowance per action plus pointer, select, navigation, scroll, and type-commit overhead.
- Typed-text length divided by effective typing speed. Speeds above `20` are interpreted as words per minute and divided by `12`; other values are characters per second. The estimate includes worst-case cadence, word/punctuation pauses, and up to two correction pauses.
- A final ceiling to whole seconds, so fractional time is not discarded.

The exact version and constants are embedded in the manifest's `duration_estimation` object. `total_expected_duration_seconds` is the sum of entry estimates. `catalog_sha256` binds each finalized workflow/app hash together with its duration, entry allowlist, weight, and the manifest-level `target_environments` allowlist. Readers require every entry allowlist to equal the manifest allowlist exactly, including order, so two scheduling contracts cannot share an artifact identity. Catalog algorithm version `3` covers these contracts while `catalog_format` remains `innervision-static-variation-catalog/v1` for compatible readers.

## Windows Runtime

The rotator must run in a logged-in interactive session. Session 0 services,
Azure Run Command, and disconnected RDP desktops cannot reliably provide the
rendered surface required by mouse/keyboard automation.

```powershell
.\scripts\windows-worker-run.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -OutputRoot C:\qa\rotator-output `
  -ManifestPath C:\qa\synth-catalog\manifest.json `
  -StopMarker C:\qa\rotator-output\STOP `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -TargetEnvironment stage
```

`innervision-analyze worker run` is the canonical Python runtime entry point, and `windows-worker-run.ps1` is its canonical Windows supervising launcher. The launcher validates all configured paths once, pins an explicit `stage` target, deterministic playback, seed `1`, recent-history `12`, and the output-root STOP marker, then reuses the same command snapshot after Python exits. With STOP absent, it appends a fsynced non-secret `launcher.jsonl` restart record and waits with STOP-interruptible exponential backoff from 5 seconds through a 60-second cap. STOP exits cleanly. It can resolve the installed console command or run the source module when `-PythonExecutable` and `-AnalyzerSourceRoot` are supplied together. Before the worker reads the manifest, spends on a provider, or starts a rotation, it runs fail-closed viability gates:

- `--min-free-gb 10` checks the `--output-root` volume.
- The worker must run in an interactive GUI session whose primary display meets `--min-display-width 1920` and `--min-display-height 1080`.
- `--desktop-executable` is required, and `--desktop-startup-stability-seconds 10` requires a newly launched Desktop process to remain healthy before an app starts.
- `--target-auth-url` is disabled by default. When supplied, the bearer value comes only from the environment variable named by `--target-auth-token-env` (default `SYNTH_TARGET_AUTH_TOKEN`). The name must not reuse a provider credential such as `GEMINI_API_KEY` or `OPENAI_API_KEY`, or a child-runtime environment name such as `PATH` or `PYTHONUTF8`.
- `--playback-mode deterministic` preserves the deployed no-LLM runtime and ignores the `0.10` verification sample-rate default. `--playback-mode verified --gemini-model MODEL` requires `GEMINI_API_KEY`, performs a model metadata probe, and applies `--verify-sample-rate`, which defaults to `0.10` and accepts explicit `0..1` overrides.
- `--preflight-timeout-seconds 5` bounds each optional HTTP probe.

Bearer and Gemini secrets are environment-only and are sent as `Authorization` and `X-goog-api-key` headers, respectively. They are never placed in argv, URLs, JSONL state, or exception text. HTTP redirects fail, and diagnostics are sanitized. A passing run emits `preflight_passed` before any `catalog_loaded` or rotation event. The CLI rejects credential-value options such as `--api-key` and `--gemini-key`.

The worker:

- validates manifest, workflow, and generated-app hashes before launch;
- selects weighted variants deterministically without immediately repeating recent eligible entries;
- retries attempts with bounded exponential backoff and quarantines repeatedly failing scenarios;
- derives bounded completion deadlines from each manifest duration estimate;
- supervises and tears down the complete Electron/orchestrator process tree;
- launches or reuses the exact configured Innervision Desktop executable;
- prunes old run artifacts by age and total size;
- never forwards credential-like environment variables to generated apps,
  except `GEMINI_API_KEY` alone when verified playback explicitly requires it.

Omit `--max-rotations` for continuous operation. Runtime state streams under `rotator-output/`; a bounded `--max-rotations N` run additionally prints a concise human summary, or one JSON summary with `--json`:

- `heartbeat.jsonl` contains the current variant, worker/Synth/Desktop process IDs, liveness, and deadline;
- `state.jsonl` records preflight, catalog load, rotations, retries, quarantine, retention, restarts, and controlled fatal errors;
- `outcomes.jsonl` records every attempt result;
- `cost.jsonl` records validated per-attempt model-usage rollups;
- `launcher.jsonl` records only version, timestamp, Python exit code, restart count, and bounded backoff;
- `checkpoint.json` atomically preserves rotation, recent-selection, failure-count, and quarantine state across restarts;
- `runs/` contains age/size-bounded per-attempt logs and evidence;
- `STOP` requests a graceful stop, or `--stop-marker` selects another marker path.

`windows-worker-register.ps1` registers the launcher for the invoking Windows user with an `At log on` trigger and the ScheduledTasks `Interactive` logon type (`TASK_LOGON_INTERACTIVE_TOKEN`), limited run level, `IgnoreNew` multiple-instance behavior, a one-minute outer restart policy, and no execution time limit. Python's crash-released output-root lock remains the single-worker guard:

```powershell
.\scripts\windows-worker-register.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -OutputRoot C:\qa\rotator-output `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -TargetEnvironment stage
```

The launcher and registration script accept no credential values and never print the launcher argument vector. Verified mode receives `GEMINI_API_KEY` only from the inherited environment; target authentication receives only the dedicated, non-reserved name supplied by `-TargetAuthEnvironmentVariable`. Provision those values for the task user before logon.

`scripts/windows-synth-24x7.ps1` remains only as a compatibility path for existing tasks until their CLI cutover. This artifact accepts algorithm-v3 manifests only, requires the exact v3 `target_environments`, `weight`, and `expected_duration_seconds` fields, validates that every entry's allowlist exactly equals the manifest allowlist, verifies `catalog_sha256` over the same canonical identity as Python, and performs deterministic weighted selection after recent-ID exclusion. Rolling back to an older catalog requires its matching old script artifact.
