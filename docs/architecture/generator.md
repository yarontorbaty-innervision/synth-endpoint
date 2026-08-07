# App Generator

> Creates complete Electron applications from workflow JSON definitions.

**Location**: `analyzer/analyzer/generator.py`

## What It Generates

For each workflow, the generator creates a complete Electron app:

```
output/<app-name>/
├── package.json                 # Electron config, build targets, extraResources
├── src/
│   ├── main/index.js           # Electron main process + HTTP control server
│   └── renderer/
│       ├── index.html          # Persistent application shell + control panel
│       ├── renderer.js         # Screen, navigation, and orchestrator controls
│       ├── styles.css          # Responsive shell and visual theme
│       └── workflow.json       # Embedded workflow definition
└── orchestrator/
    ├── orchestrator_bundle.py  # Python orchestrator script
    ├── requirements.txt
    └── README.md
```

## Application Shell

Generated windows open at 1920×1080 with a 960×640 minimum and respond down to narrow layouts. Non-authentication screens share one persistent shell:

- Top bar with application identity, health status, and an accessible user menu
- Sidebar with workflow `menu_item` elements, or generated screen navigation when none are supplied
- Application and screen breadcrumbs
- Active navigation state and keyboard-operable links and tabs
- Responsive content pane that becomes single-column on smaller windows

Screen rendering updates only the sidebar, breadcrumbs, and content container; the shell itself remains mounted. Screens whose ID or name indicates login, sign-in, sign-on, or authentication switch the same shell to minimal mode. Minimal mode retains application identity, centers the form, and hides workspace navigation and user controls.

Workflow `menu_item` elements are partitioned into the current screen's sidebar and are not duplicated in the content form. Their original `id` and `data-element-id` remain intact. `link` elements render as links and `tab` elements render as ARIA tabs with arrow, Home, and End key navigation. Explicit action or element `next_screen_id`/`target_screen_id` values take priority, and exact normalized screen-name matches provide reliable navigation for links and tabs. Untargeted tabs only update local `aria-selected`/active state and remain on the current screen; sequential next-screen fallback is limited to action buttons, while menu items use the sidebar screen mapping.

## UI Styles

| Style | CSS Variables | Aesthetic |
|-------|--------------|-----------|
| `sap` / `win2k` / `enterprise` | Classic enterprise gray and blue | SAP/Windows 2000 look |
| `win95` / `win98` | Silver with 3D borders | Windows 95/98 classic |
| `dos` / `terminal` | Blue background, mono font | DOS terminal |
| `modern` / `web` / `saas` | Light theme, rounded corners | Modern SaaS |
| `dark` / default | Deep navy surfaces with cyan accents | Dark enterprise |

All themes style the complete shell, controls, responsive breakpoints, keyboard focus rings, reduced-motion behavior, and minimal authentication mode.

## Control Panel

Every generated app includes a bottom control bar:

```
▶ Play  ⏸ Pause  ■ Stop  ↺ Reset  [✓] Verify  [✓] Distractions  [20%]  [✓] Loop  Ready
```

- **Play**: Launches orchestrator as child process
- **Pause/Resume**: SIGSTOP/SIGCONT on Unix, flag-file on Windows
- **Stop**: Kills process, cleans up
- **Verify**: Enable VLM screenshot verification
- **Distractions**: Random workplace interruptions
- **Loop**: Restart workflow continuously

### Auto-run Behavior Arguments

The generated Electron main process parses `--behavior-profile`, `--behavior-seed`, and `--no-typos` in both `--flag value` and `--flag=value` forms. It forwards only the validated profile, opaque seed string, and boolean typo switch to either the bundled executable or Python fallback. A missing profile/seed is intentionally omitted so the orchestrator can infer `normal` from `settings.humanize_behavior` and seed from `catalog.variation_seed` or workflow ID. These options contain no model credential, and the auto-run payload does not add an API-key field.

Every spawned orchestrator receives `PYTHONUTF8=1` and `PYTHONIOENCODING=utf-8`, preventing Windows legacy code pages from failing on structured logs that contain Unicode status symbols.

## HTTP Control Server (port 9876)

Generated apps run an HTTP server for orchestrator communication:

| Endpoint | Method | Returns |
|----------|--------|---------|
| `/status` | GET | `{screen, window: {x, y, titleBarHeight}, ready}` |
| `/elements` | GET | `{screen, window, elements: {id: {centerX, centerY, ...}}}` |
| `/navigate/:screenId` | POST | Navigates to screen |
| `/focus-window` | POST | Brings window to front |
| `/reset` | POST | Returns to first screen |
| `/highlight/:elemId` | POST | Flashes element highlight |

`/elements` continues to discover elements exclusively through `data-element-id` and preserves the existing response shape. Content controls are clipped to the content pane below the sticky top bar and breadcrumbs, while sidebar controls are clipped to the sidebar's independent scroll viewport; both regions stop above the fixed playback control panel. Controls with less than half of their area exposed are omitted so automation cannot click chrome-covered targets.

## Build Configuration

Generated `package.json` includes:
- `appId`: `com.innervision.synth.app` (consistent for permissions)
- `publish`: `null` (no auto-update)
- `extraResources`: orchestrator directory
- Targets: macOS (dmg, zip), Windows (nsis, portable)

## Element Rendering

Elements are rendered dynamically from the workflow JSON:

| Element Type | HTML Output |
|-------------|-------------|
| `text`, `password`, `email` | `<input>` with label |
| `select` | `<select>` with options |
| `button` | `<button>` with click handler |
| `date`, `number` | `<input type="...">` |
| `menu_item` | Sidebar navigation button |
| `link` | Keyboard-operable navigation link |
| `tab` | ARIA tab control |
| `label`, `heading`, `icon` | Semantic display element |

Each element gets a `data-element-id` attribute for orchestrator targeting.

## Safe Rendering

Workflow values may originate from an LLM and are treated as untrusted. Python escapes application identity text placed in the static HTML, embeds screen and navigation data as inert escaped JSON strings, and the renderer decodes those strings with `JSON.parse` before copying lookup indexes into null-prototype own-property records. Reserved valid IDs such as `__proto__`, `constructor`, and `prototype` therefore remain ordinary retrievable keys and cannot change lookup prototypes. The renderer escapes all labels, text, placeholders, tooltips, IDs, values, and options before inserting markup. Highlight lookup compares `data-element-id` values directly instead of interpolating IDs into CSS selectors. Generated content is never accepted as raw HTML.

The `/elements` response includes additive viewport-relative `contentBounds` alongside live element coordinates. Players use a point inside that content rectangle for wheel scrolling. `/screen-text` reports each native select's current value for exact post-action confirmation and retains declared `data-element-type` values such as `menu_item`, `tab`, and `navigation`; native tag names are only fallbacks for elements without a declared semantic type.

## Variation Catalog Input

`scripts/generate-variation-catalog.py --apps` materializes one Electron source tree per finalized catalog workflow. Optional realism enrichment runs before `generate_electron_app` and before workflow/app hashes are calculated. The app generator receives ordinary validated JSON; it does not import the enrichment module or receive a Gemini credential.

The catalog pass may rewrite only allowlisted visible strings. Element IDs, `data-element-id` targeting, screen topology, bounds, waits, and action transitions are unchanged, so the persistent application shell and orchestrator continue to use the same structural contract. The 24/7 rotator disables VLM verification, selects the `normal` human behavior profile, and lets each embedded workflow supply its catalog seed. Playback is reproducible and model-free. See [Catalog Realism Enrichment](catalog-enrichment.md).

## Cross-Platform

All generated files use `encoding='utf-8'` for Windows compatibility. The main.js template detects `process.platform` and adjusts:
- Python command (`python3` vs `python`)
- PATH separator (`:` vs `;`)
- Pause mechanism (signals vs flag file)
- App close behavior
