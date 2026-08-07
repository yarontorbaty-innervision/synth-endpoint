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

### Application Shell Hints

Generated apps use navigation-oriented elements to build a persistent
application shell around each workflow screen:

- `menu_item`, `tab`, and navigation-oriented `link` elements are rendered in
  the sidebar while retaining their original `data-element-id`.
- `sidebar`, `navigation`, `toolbar`, and `panel` elements provide structural
  hints but do not create additional target IDs.
- Login and sign-in screens use a minimal shell; authenticated screens show the
  top bar, sidebar, breadcrumbs, user/status controls, and content pane.

The renderer partitions navigation from content without duplicating workflow
elements, so orchestrator target IDs and `/elements` bounds remain authoritative.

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

## Catalog Enrichment Guarantees

Variation workflows record generated-content provenance in `catalog`: content is
generated without sourcing customer/input PII, but common generated names may
coincide with real entities. The legacy `fake_data_only` field is deprecated and
must not be interpreted as a global non-collision guarantee.

Offline enrichment may replace only user-visible names, descriptions, labels,
text, placeholders, string values/options, and string action values. It preserves
all IDs, topology, bounds, waits, action types, targets, and transitions. Linked
select values remain members of their rewritten option lists, typed values are
printable ASCII, and the final workflow must pass `validate_workflow_integrity`.

Generated catalogs therefore require no model client or credential during
playback. See [Catalog Realism Enrichment](catalog-enrichment.md).
