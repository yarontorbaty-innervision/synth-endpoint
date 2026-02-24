# Synth Endpoint — Linear Project Tasks

> Work completed by the team, organized for import into Linear.

## Project: Synth Endpoint

---

## Completed Work — Yaron Torbaty (@yaron)

### Epic: Synth Endpoint Studio (webapp/)

- [x] **INV-001** — Build Electron-based Synth Endpoint Studio UI
  - Mode selection (Prompt-only, Video-only, Video+Extend)
  - Business type presets (10 types)
  - UI style presets (10 styles)
  - Workflow type presets (8 types)
  - Duration configuration with preset buttons
  - AI settings (VLM provider, API key)
  - _Commits: cdff4ab..82848ac_

- [x] **INV-002** — Implement session generation pipeline in Studio
  - Python CLI spawning from Electron
  - Progress streaming via IPC
  - Output directory management
  - Video file selection with drag-and-drop
  - _Commits: 82848ac..cdff4ab_

- [x] **INV-003** — App packaging from Studio
  - electron-builder integration for macOS (.dmg/.zip)
  - electron-builder integration for Windows (.exe/NSIS)
  - Bundled Node.js for self-contained packaging
  - Pre-installed node_modules template for fast builds
  - _Commits: aa17712, 92c6090, f4b7280_

- [x] **INV-004** — AWS deployment integration
  - EC2 instance creation via bash script
  - Security group management
  - SSH key configuration
  - _Commit: within initial Studio build_

### Epic: Workflow Generation Engine

- [x] **INV-005** — Agent-based LLM workflow generation
  - Multi-step agent: plan categories → generate screens → expand → actions
  - 10-15 API calls per workflow for comprehensive output
  - 15-30 screens per workflow (vs 3-6 with templates)
  - _Commit: bae983c_

- [x] **INV-006** — Simulated error screens in workflows
  - LLM generates 3-5 contextual error screens per workflow
  - Duplicate record, validation, connection, permission errors
  - Error injection: ~15-20% of submit actions trigger errors
  - _Commit: fed87e5_

- [x] **INV-007** — Comprehensive placeholder substitution
  - 60+ placeholder types ({itemNumber}, {quantity}, {sku}, etc.)
  - Pattern matching for unknown placeholders
  - Generic fallback for unrecognized patterns
  - _Commit: 61da06b_

- [x] **INV-008** — Field naming enforcement
  - LLM prompts forbid generic names (field_1, field_12)
  - Examples of proper naming in prompts
  - _Commit: fed87e5_

### Epic: Orchestrator (Playback Engine)

- [x] **INV-009** — Orchestrator loop and iteration support
  - Iterations calculated from duration (1hr = 24 iterations)
  - Workflow loops N times based on iterations field
  - Connection retry between loops
  - _Commits: 036c354, 13d59bf_

- [x] **INV-010** — Pause/Resume functionality
  - macOS: SIGSTOP/SIGCONT signals
  - Windows: flag-file based pause mechanism
  - UI: Pause button toggles to Resume
  - Status indicator (green=running, amber=paused)
  - _Commit: 3bbf2c7_

- [x] **INV-011** — Loop mode for continuous playback
  - Loop checkbox in generated app control panel
  - Orchestrator --loop flag
  - Auto-restart with brief pause between loops
  - _Commit: 4dc7d0c_

- [x] **INV-012** — VLM verification error handling
  - Graceful screenshot failure handling (macOS permissions)
  - Assumes success when screenshot fails
  - _Commit: 5ad3eb4_

- [x] **INV-013** — Resolution-independent coordinates
  - Dynamic window position (updated every action)
  - Dynamic title bar height from app metrics
  - Removed hardcoded +28 offset
  - _Commit: 294bd19_

- [x] **INV-014** — Consistent bundle ID for generated apps
  - All apps share com.innervision.synth.app
  - Single accessibility permission grant on macOS
  - _Commit: f52b685_

- [x] **INV-015** — Screen_id assignment for LLM workflows
  - Post-processing assigns screen_id to actions
  - Maps element_id to parent screen
  - _Commit: ba30165_

- [x] **INV-016** — Dropdown selection improvement
  - Types value to filter dropdown options
  - Better select element handling in both modes
  - _Commit: 61da06b_

- [x] **INV-017** — Form centering for all UI styles
  - All styles (SAP, Win95, DOS, Modern) center forms
  - Flexbox centering on main content area
  - _Commit: 61da06b_

### Epic: 24/7 Continuous Mode

- [x] **INV-018** — 24/7 continuous mode in Studio
  - Random business/style/workflow selection
  - Auto-generate → package → launch cycle
  - Stop button for graceful shutdown
  - _Commit: 4dc7d0c_

### Epic: Windows Compatibility

- [x] **INV-019** — Complete Windows compatibility
  - Platform-aware Python/Node/npm paths
  - PATH separator (: vs ;)
  - fs.cpSync for cross-platform copy
  - shell:true for .cmd files on Windows
  - titleBarStyle conditional on platform
  - _Commit: 3d1de9f_

- [x] **INV-020** — Windows orchestrator support
  - Platform detection (IS_WIN, IS_MAC, MOD_KEY)
  - Windows distractions (Notepad, Calculator, Explorer)
  - Windows hotkeys (Alt+F4, Ctrl+W)
  - os.startfile() for opening URLs/files
  - _Commit: 3d1de9f_

- [x] **INV-021** — UTF-8 encoding fixes for Windows
  - All file writes use encoding='utf-8'
  - stdout/stderr reconfigure for orchestrator bundle
  - _Commits: e5eada5, 39967bf_

- [x] **INV-022** — Windows build and packaging fixes
  - extraResources in generated package.json
  - publish:null to prevent auto-update errors
  - Coordinate clamping for RDP/headless environments
  - _Commits: 46ea94c, 8ac6d2d, 6a1a5d3_

- [x] **INV-023** — Bundle scripts Windows support
  - bundle-node.sh: win-x64 .zip download
  - bundle-python.sh: Windows MSVC triple
  - Platform-aware binary paths
  - _Commit: 3d1de9f_

- [x] **INV-024** — Windows server setup and testing
  - Tested on AWS Windows Server (EC2)
  - TightVNC installation and configuration
  - Firewall rules for VNC port 5900
  - Verified full pipeline: generate → build → run
  - _Session: Feb 18-19, 2026_

### Epic: Documentation

- [x] **INV-025** — README overhaul
  - Updated architecture diagram
  - Windows installation instructions
  - CLI usage examples
  - Environment variables
  - _Commit: d3bd97d_

- [x] **INV-026** — Architecture documentation restructure
  - Concise main ARCHITECTURE.md with overview
  - 7 detailed breakout documents in docs/architecture/
  - Component-level documentation
  - _Session: Feb 24, 2026_

### Epic: Bug Fixes

- [x] **INV-027** — Fix .gitignore ignoring analyzer/models/
  - models/ pattern was matching Python data models
  - Added !analyzer/analyzer/models/ exception
  - _Commit: 4aec91c_

- [x] **INV-028** — Fix destroyed window IPC crash
  - safeSend() helper for orchestrator output
  - Prevents "Object has been destroyed" error
  - _Commit: e9fde8f_

- [x] **INV-029** — Fix Optional import in orchestrator bundle
  - Added `from typing import Optional` to generated code
  - _Commit: 3b4f82e_

---

## Completed Work — Nathan Offers (@nathan)

### Epic: Session Logging & Ground Truth

- [x] **INV-030** — Session logging system (PR #1)
  - Comprehensive action logging to session_log.json
  - Timestamps, action types, screen navigation
  - Hardened npm/pyinstaller path lookup
  - _PR: #1, Commit: 1779b55_

- [x] **INV-031** — Screen text retrieval for OCR ground truth (PR #2)
  - getScreenText() function in generated apps
  - OCR ground truth capture during playback
  - _PR: #2, Commit: 8dce7f6_

- [x] **INV-032** — Ground truth text capture at OS action moment (PR #6)
  - Captures text state at exact action moment
  - Separate click + type events for compound actions
  - Post-action ground truth for verification
  - _PR: #6, Commit: e3f069d_

- [x] **INV-033** — Ground-truth bounding boxes in session log (PR #8)
  - Screen-entry screenshots with bbox overlays
  - Element bounding boxes in session log entries
  - visualize_bboxes.py script for debugging
  - _PR: #8, Commit: d16a283_

### Epic: Data Model Improvements

- [x] **INV-034** — Pydantic-AI for structured LLM output (PR #3)
  - Integrated pydantic-ai library
  - Typed discriminated-union models for elements
  - Schema validation on LLM responses
  - _PR: #3, Commit: a7c174c_

- [x] **INV-035** — Align session log action types with schema (PR #4)
  - Standardized action type naming
  - Consistent with frame_analysis schema
  - _PR: #4, Commit: 0a995e2_

- [x] **INV-036** — Replace LLMElement with typed union models
  - Discriminated-union element types
  - Proper type safety for screen elements
  - _Commit: 5472134_

### Epic: Orchestrator Enhancements

- [x] **INV-037** — Hover and drag action support (PR #7)
  - New action types: hover, drag
  - Both generator and orchestrator support
  - _PR: #7, Commit: 92d9993_

- [x] **INV-038** — Click boundary enforcement
  - Prevent orchestrator clicks outside app window
  - Prevent clicks on empty screens
  - _Commits: 98e4b1c, ccc2bb3 (branch)_

- [x] **INV-039** — Extract orchestrator into standalone modules
  - Refactored monolithic orchestrator
  - Standalone importable modules
  - _Branch: 02-20-refactor_analyzer_extract_orchestrator_into_standalone_modules_

- [x] **INV-040** — Click boundary enforcement and --output dir
  - Added --output-dir flag for orchestrator
  - Enforced click boundaries
  - _Branch: 02-23-feat_orchestrator_add_click_boundary_enforcement_and_--output_dir_

### Epic: Scripts & DevX

- [x] **INV-041** — Simplify generate-app.sh (PR #5)
  - Streamlined CLI app generation script
  - _PR: #5, Commit: 8c091f6_

- [x] **INV-042** — Canonical screen and element handling functions
  - Helper functions for screen/element operations
  - Consistent ID resolution across codebase
  - _Commit: deabb41_

---

## Open Branches (Nathan)

| Branch | Description | Status |
|--------|-------------|--------|
| `02-20-refactor_analyzer_extract_orchestrator_into_standalone_modules` | Modularize orchestrator | Open |
| `02-23-feat_orchestrator_add_click_boundary_enforcement_and_--output_dir` | Click boundaries + output dir | Open |
| `inn-319` | (Unknown scope) | Open |
| `inn_280` | (Unknown scope) | Open |
| `inn_306_add_drag_hover` | Drag and hover actions | Open |
| `feat_log_ocr_results` | OCR result logging | Open |
| `feat_session_logs` | Session logging | Open |
