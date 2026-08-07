# Workflow Schema

> JSON format for defining screens, elements, actions, and transitions.

**Schema file**: `schemas/workflow.schema.json`

## Top-Level Structure

```json
{
  "id": "workflow_001",
  "name": "Payment Processing",
  "description": "Comprehensive retail payment workflow",
  "created_at": "2026-01-14T10:30:00Z",
  "source": "llm_generated",
  "prompt": "Create a payment processing workflow...",
  "style": "sap",
  "iterations": 24,
  "screens": [...],
  "actions": [...],
  "start_screen_id": "login_screen",
  "data_source": "llm"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Unique workflow identifier |
| `name` | string | Display name |
| `source` | enum | `video`, `prompt`, `llm_generated` |
| `style` | string | UI style (sap, win95, modern, dos, etc.) |
| `iterations` | int | Number of times orchestrator loops the workflow |
| `start_screen_id` | string | First screen to display |
| `data_source` | string | `llm` or `static` |

## Screen Definition

```json
{
  "id": "payment_entry",
  "name": "Payment Entry",
  "description": "Enter payment details and process transaction",
  "is_error_screen": false,
  "elements": [
    {"id": "customer_name", "type": "text", "label": "Customer Name"},
    {"id": "amount", "type": "number", "label": "Payment Amount"},
    {"id": "payment_method", "type": "select", "label": "Method", "options": ["Cash", "Credit Card", "Check"]},
    {"id": "process_btn", "type": "button", "label": "Process Payment"}
  ]
}
```

### Element Types

| Type | Description | Extra Fields |
|------|-------------|-------------|
| `text` | Text input | `placeholder` |
| `password` | Password input | |
| `email` | Email input | |
| `number` | Numeric input | |
| `date` | Date picker | |
| `select` | Dropdown | `options: string[]` |
| `button` | Action button | |
| `checkbox` | Toggle | |
| `radio` | Radio button | |
| `label` | Display text | |
| `heading` | Section heading | |
| `icon` | Icon display | |
| `table` | Data table | |

### Layout Hints

No additional layout fields are required. The app generator treats `menu_item` as a sidebar hint and renders `link` and `tab` as content navigation controls; all other elements remain in the content pane. A screen ID or name containing login, sign-in, sign-on, or authentication selects the minimal shell. Element `bounds` remain automation/source metadata and do not absolutely position controls in the responsive shell.

## Action Definition

```json
{
  "id": "action_001",
  "type": "click",
  "screen_id": "payment_entry",
  "element_id": "customer_name",
  "value": "John Smith",
  "x": 150,
  "y": 220
}
```

### Action Types

| Type | Purpose | Key Fields |
|------|---------|------------|
| `click` | Mouse click | `element_id` or `x, y` |
| `type` | Keyboard input | `element_id`, `value` |
| `select` | Dropdown selection | `element_id`, `value` |
| `navigate` | Screen transition | `target_screen_id` |
| `wait` | Pause | `duration` (ms) |
| `scroll` | Scroll action | direction |
| `hover` | Mouse hover | `element_id` or `x, y` |
| `drag` | Drag operation | source + target coords |

### Playback Timing Hints

| Field | Meaning |
|-------|---------|
| `delay_before` | Delay before a humanized action. Values greater than 10 are milliseconds; values up to 10 are seconds. Runtime normalization and speed scaling cap the combined pre-action delay at 3.5 seconds. |
| `typing_speed` | Typing rate for `type` actions. Values above 20 are treated as words per minute (catalog values are 35–65 WPM), converted to characters per second, and clamped to a profile-specific human range. |
| `mouse_speed` | Relative pointer speed multiplier for mouse actions, clamped to `0.5`–`2.0`. |
| `value` / `amount` / `delta` | Scroll magnitude. Pixel-like values are converted to at most eight pyautogui wheel ticks per action. |
| `direction` | Optional `up` or `down` override for a scroll action. |

`settings.humanize_behavior: true` opts the workflow into the `normal` profile when no CLI profile is provided. Runtime profile overrides are `off`, `normal`, `careful`, and `deterministic`. `catalog.variation_seed` seeds human behavior when no `--behavior-seed` is present; a stable workflow-ID seed is the final fallback. Password elements (`password` or `password_input`) never receive typo simulation.

A `select` action value must exactly match one option on the target control from the same `screen_id`; playback rejects missing or cross-screen matches and confirms the resulting renderer ground truth. Optional catalog enrichment limits values for `type`, `input`, and `text_input` actions to printable ASCII because the current cross-platform OS keyboard backend does not guarantee arbitrary Unicode entry.

### Coordinate Resolution Priority

1. `element_id` → lookup in `/elements` API response
2. `x, y` → direct coordinates from action
3. Current cursor position (for type actions only)

## Error Screens

Screens with `is_error_screen: true` represent application errors:

```json
{
  "id": "error_duplicate",
  "name": "Duplicate Record Error",
  "is_error_screen": true,
  "elements": [
    {"id": "error_icon", "type": "icon", "label": "⚠️"},
    {"id": "error_title", "type": "label", "label": "Duplicate Entry"},
    {"id": "error_message", "type": "label", "label": "A customer with this email already exists."},
    {"id": "ok_btn", "type": "button", "label": "OK"}
  ]
}
```

Error screens are triggered ~15-20% of the time after submit/save actions.

## Variation Catalog Guarantees

The variation catalog adds a `catalog` metadata object with explicit provenance (`content_origin: generated`, `customer_input_pii_sourced: false`, and `real_entity_non_collision_guaranteed: false`), the deterministic variation seed/index, source-template hash, and business profile. Common generated names can coincide with real entities. The legacy `fake_data_only: true` field is deprecated and means only that content was generated without sourcing customer or input PII; it does not guarantee globally fictional identity. Workflows set `settings.humanize_behavior: true`, so playback infers the normal profile and uses `catalog.variation_seed` unless the caller overrides either value. Optional generation-time realism enrichment is reported in the catalog manifest rather than as runtime workflow configuration.

Enrichment may replace only top-level visible names/descriptions/application names, screen names/descriptions, element labels/text/placeholders/string values/options, and string action values. It preserves every ID, screen/element/action topology, bounds, wait duration, action type, target, and transition. Select current values and `select` action values are linked to their option replacement, typed action values are printable ASCII, and the final workflow must pass `validate_workflow_integrity`.

Generated catalogs may therefore be replayed without a model client or credential. See [Catalog Realism Enrichment](catalog-enrichment.md).
