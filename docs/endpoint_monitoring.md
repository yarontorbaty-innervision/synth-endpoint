# Endpoint Monitoring

Automated recording of synthetic workflow sessions on a remote macOS machine. The system polls GitHub Actions for new Innervision Desktop builds, updates the recorder app, runs batch recordings, uploads results to S3, and sends Slack notifications on errors.

## Prerequisites

| Requirement | Purpose | Install |
|---|---|---|
| macOS with GUI session | Electron apps need a display | EC2 Mac with auto-login |
| `gh` CLI | Poll GitHub Actions for builds | `brew install gh` |
| `aws` CLI | Upload recordings to S3 | `brew install awscli` |
| `node` / `npm` | Run workflow Electron apps | `brew install node` |
| `python3` | Orchestrator + JSON parsing | Pre-installed on macOS |
| Innervision Desktop | Screen/input recorder | `./scripts/update-recorder.sh` |

### macOS Permissions

The Innervision Desktop app requires three macOS permissions. Grant them by opening the app once via Finder or Apple Screen Sharing:

- **Screen & System Audio Recording** -- captures screen content
- **Accessibility** -- detects mouse clicks globally (uiohook)
- **Input Monitoring** -- captures keyboard events (uiohook)

Terminal also needs one permission so `update-recorder.sh` can update the app bundle in place without breaking TCC:

- **App Management** -- allows Terminal to modify other app bundles (System Settings > Privacy & Security > App Management)

These are verified automatically after each recording. Missing permissions trigger a Slack alert and abort the batch.

### Authentication

- **GitHub**: `gh auth login` (needed to poll CI runs and download artifacts)
- **AWS**: `aws sso login` or configure `~/.aws/credentials` (needed for S3 uploads)

## Directory Layout

### Workflow Apps (`~/workflows/`)

Pre-generated workflow applications, one per subdirectory. Each must contain an `app/` folder with a runnable Electron app and a `workflow.json` at the root:

```
~/workflows/
  manufacturing_order_entry_v6/
    workflow.json
    app/
      package.json
      src/
      orchestrator/
  retail_store_scheduling_v6/
    workflow.json
    app/
      ...
```

Generate these with `./scripts/generate-app.sh`.

### S3 Bucket (`s3://eval-dataset-v0/recordings`)

Recordings are uploaded with the following structure:

```
s3://eval-dataset-v0/recordings/
  <run_id>-<YYYYMMDD-HHMMSS>/
    manufacturing_order_entry_v6/
      workflow.json
      session_log.json
      frames/
        keyframe_screen_2_*.jpg
        keyframe_kb_screen_2_*.jpg
        keyframe_periodic_screen_2_*.jpg
        keyframe_scroll_screen_2_*.jpg
        ...
    retail_store_scheduling_v6/
      ...
```

The batch ID prefix includes the GitHub Actions run ID for traceability.

### Recorder App (`~/innervision-recorder/`)

The packaged Innervision Desktop app, downloaded from CI artifacts by `update-recorder.sh`.

## Scripts

### `setup-cron.sh` -- One-Time Remote Setup

Run this once on the remote Mac to configure everything:

```bash
./scripts/setup-cron.sh
# Or with a screen filter:
./scripts/setup-cron.sh --screen screen_2
```

It will:
1. Verify all prerequisites are installed and authenticated
2. Prompt for a Slack incoming webhook URL (saved to `~/.innervision-slack-webhook`)
3. Install a cron job that checks for new builds every 15 minutes
4. Configure energy saver to prevent the Mac from sleeping

Safe to re-run -- all steps are idempotent.

### `watch-builds.sh` -- CI Build Poller

Called by cron every 15 minutes. Checks for new successful "Native Build" runs on GitHub Actions:

```bash
# Cron invocation (installed by setup-cron.sh):
*/15 * * * * /path/to/scripts/watch-builds.sh --once >> ~/watch-builds.log 2>&1

# Manual test (dry run -- check without acting):
./scripts/watch-builds.sh --once --dry-run

# Manual test (full run):
./scripts/watch-builds.sh --once
```

On each invocation it:
1. Acquires a lock file to prevent overlapping runs
2. Runs preflight checks (GUI session, disk space, AWS creds, gh auth)
3. Polls for the latest successful build and compares against `~/.innervision-last-run-id`
4. If new: sends a Slack notification, runs `update-recorder.sh`, then `record.sh`
5. Writes the run ID to the marker file so the same build isn't re-processed

| Flag | Description |
|---|---|
| `--once` | Required. Single check-and-run cycle. |
| `--screen NAME` | Forward to `record.sh` (e.g. `screen_2`) |
| `--dry-run` | Check for new builds without acting |

### `record.sh` -- Batch Recorder

Records each workflow app in a directory and uploads results to S3:

```bash
./scripts/record.sh -a ~/workflows -b s3://eval-dataset-v0/recordings
./scripts/record.sh -a ~/workflows -b s3://bucket --screen screen_2
./scripts/record.sh -a ~/workflows -b s3://bucket --batch-id my-run-1
```

| Flag | Default | Description |
|---|---|---|
| `-a, --apps-dir` | (required) | Directory of workflow app folders |
| `-b, --bucket` | (required) | S3 destination URI |
| `-o, --output` | `<project>/recordings` | Local output directory |
| `--startup-wait` | `20` | Seconds to wait for recorder startup |
| `--pause` | `20` | Seconds between recordings |
| `--batch-id` | `YYYYMMDD-HHMMSS` | S3 prefix / batch identifier |
| `--screen` | (all screens) | Only upload frames from this screen |

After each workflow, the script validates that the recorder captured the expected keyframe types:

| Keyframe Pattern | Required Permission | Missing Means |
|---|---|---|
| `keyframe_periodic_screen_N_*` | Screen Recording | Recording pipeline is dead |
| `keyframe_screen_N_*` | Accessibility | Click detection broken |
| `keyframe_kb_screen_N_*` | Input Monitoring | Keyboard capture broken |

If any type is missing, the script sends a Slack alert with the diagnosis and aborts the remaining workflows.

### `update-recorder.sh` -- Download Latest Build

Downloads the latest Innervision Desktop build from CI:

```bash
./scripts/update-recorder.sh                # Latest from main
./scripts/update-recorder.sh --run-id 123   # Specific CI run
```

## Slack Notifications

Errors are sent to a Slack incoming webhook. Configure by either:
- Setting `SLACK_WEBHOOK_URL` environment variable, or
- Saving the URL to `~/.innervision-slack-webhook` (done by `setup-cron.sh`)

Create a webhook at https://api.slack.com/apps -- Incoming Webhooks -- Add New Webhook to Workspace.

Messages are tagged with `[watch-builds]` or `[innervision-recorder]` depending on the source.

### Notification Types

| Event | Source | Example |
|---|---|---|
| New build detected | `watch-builds` | "New build detected -- run 12345678 (a1b2c3d4). Updating recorder and recording 6 workflow(s)." |
| Preflight failure | `watch-builds` | "No GUI session (WindowServer not running)." |
| Update failure | `watch-builds` | "update-recorder.sh failed for run 12345678" |
| Recording failure | `watch-builds` | "record.sh failed for build 12345678" |
| Missing keyframes | `innervision-recorder` | "manufacturing_order_entry_v6: No keyboard keyframes -- Input Monitoring permission may be revoked" |

## State Files

| File | Purpose |
|---|---|
| `~/.innervision-last-run-id` | Last processed CI run ID (idempotency marker) |
| `~/.innervision-watch-builds.lock` | PID lock file (prevents overlapping runs) |
| `~/.innervision-watch-builds.paused` | Touch to pause the watcher; remove to resume |
| `~/.innervision-slack-webhook` | Slack webhook URL |
| `~/watch-builds.log` | Watcher log output |

## Troubleshooting

### Pause the watcher

```bash
touch ~/.innervision-watch-builds.paused
```

Cron will keep firing but the script exits immediately. Remove the file to resume:

```bash
rm ~/.innervision-watch-builds.paused
```

### Force re-process the current build

```bash
rm ~/.innervision-last-run-id
./scripts/watch-builds.sh --once
```

### Clear a stale lock

If the watcher reports "Another run is still active" but nothing is running:

```bash
rm ~/.innervision-watch-builds.lock
```

### Check watcher logs

```bash
tail -50 ~/watch-builds.log
```

### Permissions revoked after recorder update

The packaged app's TCC permissions may be reset when `update-recorder.sh` replaces the `.app` bundle. Re-grant via System Settings > Privacy & Security, or open the app once via Finder/Screen Sharing.

### Recorder produces no output

Check the recorder's internal log (written to the temp `--user-data-dir`, preserved in `<session_dir>/recorder-internal.log` if available). Common causes:
- Screen Recording permission not granted
- Stale Electron `SingletonLock` (solved by `--user-data-dir=$(mktemp -d)`)
