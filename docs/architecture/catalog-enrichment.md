# Catalog Realism Enrichment

> Optional, bounded Gemini rewriting for user-visible strings during variation-catalog generation.

**Locations**:
- `analyzer/analyzer/catalog_enrichment.py`
- `analyzer/analyzer/variation_catalog.py`
- `scripts/generate-variation-catalog.py`

## Lifecycle Boundary

Enrichment exists only in the offline catalog-generation process:

```text
local templates
      |
      v
deterministic variation generation
      |
      +--> optional Gemini/cache enrichment
      |       |
      |       +--> deterministic local fallback
      |
      v
validated workflow JSON + optional Electron source
      |
      v
24/7 seeded human playback (JSON only; no enrichment import or model call)
```

The generated workflow contains no client, credential, prompt, or callable model configuration. The Windows 24/7 rotator disables verification, requests the `normal` behavior profile, and lets the orchestrator infer `catalog.variation_seed` from the embedded JSON. Mouse paths, timing, corrected typos, scrolling, and distraction choices are therefore reproducible without exposing the catalog seed to JavaScript number coercion or adding a runtime model dependency.

## CLI

Static generation remains the canonical Phase 0 default:

```bash
innervision-analyze catalog build --count 10 --apps --output variation-catalog
```

`innervision-analyze catalog build` defaults to an immutable ten-scenario
catalog. Opt in to generation-time enrichment without changing that baseline:

```bash
GEMINI_API_KEY=... innervision-analyze catalog build \
  --count 10 \
  --apps \
  --enrich \
  --model gemini-3.5-flash-lite \
  --cache ~/.cache/innervision/catalog-enrichment \
  --budget 10.00 \
  --output variation-catalog
```

`GEMINI_API_KEY` is read only from the environment. There is no enrichment API-key argument, and the key is never placed in URLs, prompts, logs, cache entries, manifests, or exceptions.

Larger catalogs are explicit stress or extended-rotation builds, not the
canonical Phase 0 catalog. The low-level script retains its historical
300-workflow default for compatibility. Pin the count and capacity controls
when intentionally producing a larger enriched catalog:

```bash
GEMINI_API_KEY=... python scripts/generate-variation-catalog.py \
  --count 300 \
  --apps \
  --enrich \
  --enrichment-model gemini-3.5-flash-lite \
  --enrichment-cache ~/.cache/innervision/catalog-enrichment \
  --enrichment-max-usd 10.00 \
  --enrichment-batch-size 20 \
  --enrichment-max-requests 2500 \
  --enrichment-max-slots 50000 \
  --enrichment-max-slots-per-workflow 512 \
  --output stress-rotation-catalog
```

The request, catalog-slot, and per-workflow-slot defaults remain conservative. The explicit stress-build values above are the validated capacity profile for a complete 300-workflow plan; `--enrichment-max-usd 10.00` covers the conservative reserved-cost envelope, while actual billed cost is recorded separately.

- `--enrichment-max-requests` caps logical client invocations across the catalog (default `1000`).
- `--enrichment-max-slots` caps all detected visible slots across the catalog (default `20000`).
- `--enrichment-max-slots-per-workflow` rejects oversized individual workflows into deterministic fallback without spending (default `512`).

Inspect a plan without writing the catalog, creating or modifying the cache, or calling a model. The catalog output and cache must be disjoint; equal or nested paths are rejected before catalog, cache, or model activity:

```bash
innervision-analyze catalog build \
  --count 10 \
  --plan \
  --enrich \
  --model gemini-3.5-flash-lite \
  --cache ~/.cache/innervision/catalog-enrichment \
  --budget 10.00 \
  --json
```

`--dry-run` is an alias for `--plan`. The JSON and human summaries preserve the selected model, detected slots, projected batches and calls, existing cache hits, fallback batches, and the conservatively reserved maximum cost. Because enrichment can change typed-text length, the plan labels its duration estimate as pre-enrichment; a published manifest records the duration recomputed from finalized workflows.

## Allowlisted Slots

Only string-valued, user-visible fields are eligible:

- Workflow `name`, `description`, and `source_application`
- Screen `name` and `description`
- Element `label`, `text`, `placeholder`, string `value`, and string options
- String action values

The scanner does not expose or change workflow IDs, screen IDs, element IDs, action IDs, element types, screen topology, dimensions, bounds, waits, action types, action targets, transitions, settings, or catalog metadata.

Dropdown option slots are canonical. A dropdown's current value and every `select` action value link to the matching option slot, so one replacement updates all references consistently.

## Transactional Application

Each workflow follows this sequence:

1. Detect allowlisted slots and their stable JSON paths.
2. Resolve every primary slot from a valid cache entry, structured Gemini response, or deterministic fallback.
3. Validate replacement IDs, types, lengths, forbidden content, configured brands, public IP addresses, credential-like secrets, domains, and printable-ASCII compatibility for typed action values.
4. Apply all replacements to a deep copy.
5. Compare the immutable projection before and after application.
6. Check unique select options and linked current values.
7. Run `validate_workflow_integrity`.
8. Publish the enriched copy only after every check succeeds.

Any malformed, unsafe, incomplete, over-budget, or structurally inconsistent response is rejected. A final transaction failure discards all model replacements for that workflow and applies the complete deterministic fallback instead.

## Prompt and Output Contract

Gemini receives a JSON-schema-constrained request requiring exactly one `{slot_id, value}` object per requested slot. The prompt requests realistic generated content such as:

- People and organizations
- Postal addresses
- Invoice and order names/numbers
- Product names
- Enterprise labels and descriptions

Visible output may not contain the words `demo`, `test`, `sample`, `synthetic`, `example`, or `fictional`. The default known-brand blocklist is enforced and can be extended through `EnrichmentConfig.additional_known_brands`; it is a curated denylist, not exhaustive real-entity detection. Email addresses, hosts, and URLs must use plausible non-routable `.internal` domains.

Responses with extra fields, unknown or duplicate IDs, missing slots, markup, control characters, public domains, routable public IP addresses, credential-like secrets, forbidden words, or configured known-brand names are rejected. Reserved non-routable documentation IP addresses are allowed as plain text, but URLs and email addresses still require `.internal` hosts. Bare tokens ending in the explicit file/technology extension allowlist—such as `invoice.pdf`, `report.csv`, `Node.js`, and `data.json`—are treated as filenames or technology names rather than hostnames. The exception applies only to bare tokens: URLs and emails using those suffixes remain invalid.

## Bounds and Failure Behavior

`EnrichmentConfig` enforces:

- Supported priced Gemini 3.5 model allowlist
- Catalog maximum USD and conservative reserved-cost accounting
- Per-request maximum USD
- Maximum requests
- Maximum total and per-workflow slots
- Batch size of 1–50 slots
- Serialized request-input byte, output token, response byte, and replacement length bounds
- Connect/read/write/pool timeouts, a 45-second request deadline, and at most two retries
- A circuit breaker after eight consecutive model/validation failures

The active default is `gemini-3.5-flash-lite`; `gemini-3.5-flash` is also priced and supported. Unknown models are rejected because a strict USD ceiling cannot be enforced without a rate.

Cache hits are checked before the credential or budget is needed. Successful model batches and cache hits reset the consecutive model-error counter, so isolated malformed or unsafe responses do not disable later requests. Eight consecutive model/validation failures open the circuit; missing credentials, authentication rejection, transport failure, or service unavailability open it immediately. Invalid cache entries, request limits, slot limits, and budget exhaustion fall back locally. Partial catalogs remain usable and record `partial` or `partial_budget` status.

## Deterministic Fallback

The fallback preserves already-safe curated values and derives replacements for unsafe values from the workflow path, slot ID, current value, and catalog seed. It includes generated enterprise organizations, people, addresses, invoices, purchase orders, products, labels, statuses, and `.internal` email/URL values.

The same workflow and seed produce byte-for-byte identical fallback values. The fallback passes the same forbidden-word, configured-brand, public-IP, credential, domain, reference-consistency, and workflow-integrity checks as model output.

## Cache

Each cache key hashes:

- Model
- Full prompt
- Prompt version
- Cache format version
- Ordered slot IDs, paths, kinds, hints, current values, and link metadata

Cache writes use a temporary file followed by atomic replacement. Model batches remain pending in memory until every replacement for the workflow has been transactionally applied and passed select-reference, typed-value, structural-integrity, and safety validation. A workflow-level transaction fallback discards all pending model cache writes, so an individually valid batch cannot poison later runs through a cross-batch failure. Existing independently validated cache hits remain available and retain normal hit/accounting behavior. Entries contain only generated replacement payloads and cache metadata.

## Accounting and Manifest

An enriched catalog includes `enrichment-usage.jsonl`. Each batch record contains model, status, cache-hit flag, slot count, attempts, normalized token counters, reserved request ceiling, and estimated USD. It never contains the credential or full prompt.

The manifest's top-level `enrichment` object records:

- Model, prompt/cache versions, and batch size
- Status, model-success batches, and fallback batches
- Calls and cache hits
- Prompt, output, thought, cached, and total tokens
- Actual estimated cost and conservatively reserved maximum cost
- Catalog/request/slot bounds and the configured known-brand blocklist

Every entry records an `enrichment_sha256` over its ordered final visible slot paths and values, plus a per-workflow accounting/status object. Provenance metadata states `content_origin: generated`, `customer_input_pii_sourced: false`, and `real_entity_non_collision_guaranteed: false`. Common realistic names remain allowed, and generated values can coincidentally match real people or organizations.

`fake_data_only: true` remains only as a deprecated compatibility field. Its defined legacy meaning is “generated content with no customer or input PII source,” not a guarantee that every value is globally fictional or cannot coincide with a real entity. New consumers should use the explicit provenance fields.
