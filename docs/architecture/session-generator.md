# Session Generator

> LLM-powered agent that creates comprehensive, realistic workflows from text prompts.

**Location**: `analyzer/analyzer/session_generator.py`

## Architecture

```
PromptWorkflowGenerator
├── generate()                      # Template-based (fast, no LLM needed)
├── generate_full_workflow_with_llm()  # LLM agent (comprehensive, 15-30 screens)
│   ├── Step 1: _plan_workflow_categories()       # Plan 6-10 categories
│   ├── Step 2: _generate_screens_for_category()  # Generate screens per category
│   ├── Step 3: _generate_additional_screens()     # Expand if < 15 screens
│   ├── Step 4: _generate_error_screens()          # Realistic error/exception screens
│   ├── Step 5: _generate_actions_in_batches()     # User actions in batches of 8
│   └── Step 6: _inject_error_scenarios()          # Insert errors into action flow
└── _assign_screen_ids()            # Post-process: map element_id → screen_id
```

## Agent-Based Generation (LLM)

Instead of a single API call, the generator works as an **agent** making 10-15 separate API calls:

### Step 1: Plan Categories
Asks LLM to identify 6-10 screen categories:
- Authentication & Security
- Dashboard & Navigation
- Core Business Operations
- Search & Filtering
- Reports & Analytics
- Settings & Configuration
- User Management
- Help & Support

### Step 2: Generate Screens Per Category
For each category, makes a separate API call requesting 2-6 screens with 8-15 elements each.

**Critical prompt rules:**
- Every element MUST have a real, descriptive label
- NEVER use generic names like `field_1`, `field_12`, `input_3`
- Dropdown options must be realistic (not "Option A, B, C")

### Step 3: Expand If Needed
If total screens < 15, generates additional screens for:
- Advanced search, bulk import/export, print preview
- Audit logs, batch operations, onboarding

### Step 4: Error Screens
Generates 3-5 realistic error screens:
- Duplicate record errors
- Validation errors (missing required fields)
- Database connection failures
- Permission denied
- Business rule violations

### Step 5: Generate Actions
Actions generated in batches of 8 screens to avoid token limits.
Error screens are included so LLM can route to them after submit actions.

### Step 6: Inject Error Scenarios
Post-processes actions to insert error flows:
- Finds submit/save button clicks
- ~15-20% trigger an error screen
- Flow: submit → error screen → read error → dismiss → retry

## Template-Based Generation (No LLM)

Fallback when no API key is configured. Uses predefined templates:

| Template | Screens | Actions |
|----------|---------|---------|
| `login` | 1 (username, password, button) | Click → type → click → type → click |
| `payment` | 1 (amount, card select, description) | Click → type → select → type → click |
| `form` | 1 (name, email, phone, category) | Click → type fields → select → submit |
| `list_detail` | 2 (search/list + detail view) | Search → click item → wait → back |
| `confirmation` | 1 (confirm/cancel buttons) | Wait → click confirm |

## Placeholder Substitution

The generator replaces 60+ placeholder types with realistic data:

| Category | Placeholders |
|----------|-------------|
| **Identity** | `{name}`, `{email}`, `{phone}`, `{username}`, `{password}` |
| **Business** | `{company}`, `{vendor}`, `{customer}`, `{department}` |
| **Financial** | `{amount}`, `{price}`, `{invoice}`, `{tax}`, `{discount}` |
| **Inventory** | `{sku}`, `{quantity}`, `{lot}`, `{serial}`, `{warehouse}`, `{bin}` |
| **Logistics** | `{tracking}`, `{order}`, `{po}`, `{weight}` |
| **Location** | `{address}`, `{city}`, `{state}`, `{zip}`, `{country}` |
| **Meta** | `{date}`, `{status}`, `{type}`, `{code}`, `{reference}` |

Unknown placeholders are resolved via pattern matching (e.g., `{customerName}` matches `name`).

## WorkflowExtender

Extends existing workflows into multi-hour sessions:

```python
extender = WorkflowExtender(base_workflow, llm_generator=llm)
extended = await extender.generate(
    duration_hours=8.0,
    variation_level=0.3,
    include_breaks=True
)
```

- Calculates iterations from target duration
- Varies action data between iterations (LLM or static)
- Inserts realistic breaks (30s-3min) between iterations

## Data Generation

### LLM-Powered (`LLMDataGenerator`)
```python
llm = LLMDataGenerator(model="gemini-3.5-flash-lite")
data = await llm.generate_dataset("Restaurant POS", "vendor_name", count=20)
```

`gemini-3.5-flash-lite` is the active Gemini default. Interactive analyzer commands and catalog realism enrichment read `GEMINI_API_KEY` from the environment only; credential-valued CLI options are rejected. `LLMDataGenerator(api_key=...)` remains supported for trusted programmatic callers.

### Static Fallback (`DataGenerator`)
Generates realistic data without LLM:
- Names from diverse name pools
- Email addresses with professional domains
- Phone numbers, amounts, dates, invoice numbers
- Passwords, card numbers

## Catalog Enrichment Is Separate

`LLMDataGenerator` and `WorkflowExtender` are interactive session-authoring features. The static variation catalog does not call either one during playback.

Catalog realism enrichment is an optional offline batch-generation pass implemented in `catalog_enrichment.py`. It can rewrite only allowlisted visible strings, applies results transactionally, validates all action/option references, and falls back to seeded local values. Generated Electron apps and the 24/7 rotator receive finalized JSON and make no enrichment calls. See [Catalog Realism Enrichment](catalog-enrichment.md).
