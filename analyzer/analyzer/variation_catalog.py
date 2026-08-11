"""Deterministic workflow variation catalog generation.

Static generation uses only local templates and curated generated data. An
explicit batch-generation option may add bounded Gemini realism enrichment;
generated apps and 24/7 playback never import or call the enrichment client.
"""

from __future__ import annotations

import copy
import ctypes
import errno
import hashlib
import json
import math
import os
import random
import re
import shutil
import sys
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from analyzer.catalog_enrichment import EnrichmentConfig, StructuredOutputClient

CATALOG_FORMAT = "innervision-static-variation-catalog/v1"
ALGORITHM_VERSION = "3"
DEFAULT_SEED = 20260806
CANONICAL_PHASE_ZERO_CATALOG_COUNT = 10
DEFAULT_ENTRY_WEIGHT = 1.0
DEFAULT_TARGET_ENVIRONMENTS = ("stage",)
DURATION_ESTIMATION_VERSION = "1"
MIN_WAIT_MS = 250
MAX_WAIT_MS = 2_000
_BASE_ACTION_OVERHEAD_SECONDS = 0.75
_POINTER_OVERHEAD_SECONDS = 1.60
_SELECT_OVERHEAD_SECONDS = 0.25
_TYPE_COMMIT_OVERHEAD_SECONDS = 0.75
_NAVIGATION_OVERHEAD_SECONDS = 0.60
_SCROLL_OVERHEAD_SECONDS = 0.40
_TYPING_CADENCE_MULTIPLIER = 1.30
_TYPING_WORD_PAUSE_SECONDS = 0.11
_TYPING_PUNCTUATION_PAUSE_SECONDS = 0.32
_TYPING_CORRECTION_SECONDS = 0.13
_MAX_TYPING_CORRECTIONS = 2
_ENVIRONMENT_RE = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,63}")
_POINTER_ACTION_TYPES = {
    "blur",
    "check",
    "click",
    "double_click",
    "drag",
    "drop",
    "focus",
    "hover",
    "right_click",
    "select",
    "submit",
    "toggle",
    "type",
    "uncheck",
}
_GENERATED_CONTENT_PROVENANCE: dict[str, Any] = {
    "content_origin": "generated",
    "customer_input_pii_sourced": False,
    "fake_data_only": True,
    "fake_data_only_deprecated": True,
    "fake_data_only_definition": "generated content with no customer or input PII source",
    "real_entity_non_collision_guaranteed": False,
}

_DEFAULT_EXAMPLE_NAMES = (
    "sample-workflow.json",
    "credit-card-payments-workflow.json",
    "llm-clinic-workflow.json",
    "llm-restaurant-workflow.json",
    "prompt-generated-workflow.json",
    "vlm-extracted-workflow.json",
)

_STYLES = (
    "modern web",
    "dark",
    "sap enterprise",
    "windows 95",
    "dos terminal",
)

_BUSINESS_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "key": "inventory",
        "industry": "inventory and procurement operations",
        "companies": (
            "Alder Ridge Supply",
            "Blue Heron Goods",
            "Granite Vale Distribution",
        ),
        "applications": ("Depot Ledger", "Inventory Hub", "Stockline Operations"),
        "workflows": ("Inventory Intake", "Stock Reconciliation", "Purchase Order Review"),
        "screens": (
            "Operations Sign In",
            "Inventory Dashboard",
            "Inventory Search",
            "Item Review",
            "Adjustment Entry",
            "Reconciliation Confirmation",
        ),
    },
    {
        "key": "crm",
        "industry": "customer relationship operations",
        "companies": (
            "Cedar Hollow Client Services",
            "Marigold Bay Customer Operations",
            "Slate River Account Services",
        ),
        "applications": (
            "Customer Record Workspace",
            "Relationship Operations",
            "Client Service Desk",
        ),
        "workflows": ("Lead Intake", "Account Follow-Up", "Contact Record Update"),
        "screens": (
            "Representative Sign In",
            "Customer Dashboard",
            "Account Search",
            "Contact Record",
            "Follow-Up Entry",
            "Account Summary",
        ),
    },
    {
        "key": "clinic",
        "industry": "clinic administration",
        "companies": (
            "Harborlight Medical Group",
            "Juniper Vale Health",
            "Willowmere Care Network",
        ),
        "applications": ("Care Coordination", "Clinic Registry", "Patient Operations"),
        "workflows": ("Visit Intake", "Appointment Review", "Patient Check-In"),
        "screens": (
            "Staff Sign In",
            "Patient Search",
            "Coverage Review",
            "Appointment Details",
            "Visit Confirmation",
            "Care Summary",
        ),
    },
    {
        "key": "finance",
        "industry": "finance operations",
        "companies": (
            "Copper Finch Accounting",
            "Riverstone Ledger Group",
            "Silver Brook Finance",
        ),
        "applications": ("Ledgerline", "Payment Operations", "Receivables Console"),
        "workflows": ("Invoice Review", "Payment Entry", "Credit Application"),
        "screens": (
            "Account Sign In",
            "Invoice Queue",
            "Payment Details",
            "Approval Review",
            "Payment Receipt",
            "Ledger Summary",
        ),
    },
    {
        "key": "hr",
        "industry": "human resources operations",
        "companies": (
            "Birch Meadow People Services",
            "Clearbrook Workforce Operations",
            "Juniper Ridge People Administration",
        ),
        "applications": ("People Operations Desk", "Workforce Records", "Team Services Hub"),
        "workflows": ("Employee Onboarding", "Leave Request Review", "Role Change"),
        "screens": (
            "Coordinator Sign In",
            "People Dashboard",
            "Employee Search",
            "Employment Record",
            "Request Review",
            "Change Confirmation",
        ),
    },
    {
        "key": "order_entry",
        "industry": "order entry operations",
        "companies": (
            "Amber Grove Order Services",
            "Pine Crest Trade Operations",
            "Willow Bend Commerce Services",
        ),
        "applications": ("Order Entry Desk", "Sales Order Workspace", "Transaction Intake"),
        "workflows": ("Sales Order Entry", "Order Revision", "Return Request"),
        "screens": (
            "Order Clerk Sign In",
            "Customer Lookup",
            "Product Search",
            "Order Details",
            "Pricing Review",
            "Order Confirmation",
        ),
    },
    {
        "key": "logistics",
        "industry": "logistics coordination",
        "companies": (
            "Cedar Route Logistics",
            "Larkspur Freight Partners",
            "Pinehaven Transport",
        ),
        "applications": ("Dispatch Board", "Freight Registry", "Routecraft"),
        "workflows": ("Shipment Scheduling", "Load Review", "Delivery Update"),
        "screens": (
            "Dispatcher Sign In",
            "Load Board",
            "Route Details",
            "Carrier Selection",
            "Schedule Review",
            "Dispatch Confirmation",
        ),
    },
    {
        "key": "reporting",
        "industry": "business reporting operations",
        "companies": (
            "Blue Oak Reporting Services",
            "Golden Field Insights",
            "Silver Pine Analytics Operations",
        ),
        "applications": ("Report Builder", "Metrics Workspace", "Operations Reporting"),
        "workflows": (
            "Monthly Report Build",
            "Dashboard Filter Review",
            "Report Distribution",
        ),
        "screens": (
            "Analyst Sign In",
            "Report Library",
            "Dataset Selection",
            "Filter Configuration",
            "Report Preview",
            "Distribution Confirmation",
        ),
    },
    {
        "key": "facilities",
        "industry": "facilities management",
        "companies": (
            "Maple Strand Campus Services",
            "Northfield Building Operations",
            "Redwood Facility Group",
        ),
        "applications": ("Facilities Desk", "Maintenance Registry", "Service Workspace"),
        "workflows": ("Work Order", "Site Inspection", "Access Request"),
        "screens": (
            "Operator Sign In",
            "Request Queue",
            "Location Details",
            "Assignment Entry",
            "Review and Submit",
            "Service Completion",
        ),
    },
)

_FIELD_LABELS = (
    "Reference Number",
    "Account",
    "Contact Name",
    "Category",
    "Region",
    "Department",
    "Status",
    "Priority",
    "Assigned Owner",
    "Request Notes",
    "Quantity",
    "Effective Date",
    "Record Code",
    "Location",
    "Description",
)

_BUTTON_LABELS = (
    "Continue",
    "Review Record",
    "Save Changes",
    "Submit Entry",
    "Confirm Selection",
    "Search Records",
    "Open Item",
    "Complete Step",
)

_OPTION_POOLS = (
    ("Alder Team", "Cedar Team", "Juniper Team", "Maple Team", "Willow Team"),
    ("New", "Active", "Pending", "Complete", "Archived"),
    ("Northern Region", "Southern Region", "Eastern Region", "Western Region", "Central Region"),
    ("Low", "Normal", "High", "Urgent"),
    ("Finance", "Operations", "Procurement", "Service", "Warehouse"),
)

_TEXT_VALUES = (
    "REF-731048",
    "ITEM-48271",
    "ACCOUNT-9204",
    "Regional inventory transfer",
    "Quarterly equipment renewal",
    "Operations department 7",
)

_TYPE_ALIASES = {
    "text": "text_input",
    "input": "text_input",
    "email": "text_input",
    "number": "text_input",
    "password": "password_input",
    "select": "dropdown",
    "range": "slider",
}

_VALID_ELEMENT_TYPES = {
    "text_input",
    "password_input",
    "textarea",
    "dropdown",
    "combobox",
    "checkbox",
    "radio",
    "toggle",
    "button",
    "link",
    "tab",
    "menu_item",
    "table",
    "table_row",
    "table_cell",
    "date_picker",
    "time_picker",
    "slider",
    "progress_bar",
    "label",
    "heading",
    "icon",
    "image",
    "modal",
    "tooltip",
    "panel",
    "sidebar",
    "toolbar",
    "navigation",
}

_VALID_ACTION_TYPES = {
    "click",
    "double_click",
    "right_click",
    "type",
    "select",
    "check",
    "uncheck",
    "toggle",
    "scroll",
    "drag",
    "drop",
    "hover",
    "focus",
    "blur",
    "submit",
    "navigate",
    "wait",
}

_TARGETED_ACTION_TYPES = _VALID_ACTION_TYPES - {"navigate", "scroll", "wait"}
_TEXT_ELEMENT_TYPES = {
    "text_input",
    "password_input",
    "textarea",
    "date_picker",
    "time_picker",
}
_SELECT_ELEMENT_TYPES = {"dropdown", "combobox"}
_BOOLEAN_ELEMENT_TYPES = {"checkbox", "radio", "toggle"}


@dataclass(frozen=True)
class _Template:
    """A loaded workflow template and its stable source metadata."""

    path: Path
    data: dict[str, Any]
    sha256: str


def default_example_paths() -> tuple[Path, ...]:
    """Return the repository examples used when no base workflows are supplied."""

    repository_root = Path(__file__).resolve().parents[2]
    return tuple(repository_root / "examples" / name for name in _DEFAULT_EXAMPLE_NAMES)


def sha256_file(path: Path) -> str:
    """Return a lowercase SHA-256 digest for *path*."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_tree(path: Path) -> str:
    """Hash a directory canonically across case-sensitive and Windows hosts."""

    digest = hashlib.sha256()
    files = [item for item in path.rglob("*") if item.is_file()]
    files.sort(
        key=lambda file_path: (
            file_path.relative_to(path).as_posix().casefold(),
            file_path.relative_to(path).as_posix(),
        )
    )
    for file_path in files:
        relative = file_path.relative_to(path).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(bytes.fromhex(sha256_file(file_path)))
    return digest.hexdigest()


def _canonical_json_hash(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def validate_catalog_output_cache_separation(
    output_dir: Path,
    cache_dir: Path,
) -> None:
    """Reject equal or nested catalog/cache paths without creating either path."""

    resolved_output = Path(output_dir).expanduser().resolve()
    resolved_cache = Path(cache_dir).expanduser().resolve()
    output_key = os.path.normcase(str(resolved_output))
    cache_key = os.path.normcase(str(resolved_cache))
    try:
        common = os.path.commonpath((output_key, cache_key))
    except ValueError:
        return
    if common in {output_key, cache_key}:
        raise ValueError(
            "Catalog output and enrichment cache directories must not overlap: "
            f"{resolved_output} and {resolved_cache}."
        )


def _normalize_target_environments(
    target_environments: Sequence[str] | None,
) -> tuple[str, ...]:
    if isinstance(target_environments, (str, bytes)):
        raise ValueError("Target environments must be a nonempty sequence of strings.")
    selected = (
        DEFAULT_TARGET_ENVIRONMENTS
        if target_environments is None
        else tuple(target_environments)
    )
    if not selected:
        raise ValueError("Target environments must contain at least one environment.")

    normalized: list[str] = []
    for environment in selected:
        if not isinstance(environment, str):
            raise ValueError("Target environments must be strings.")
        value = environment.strip()
        if not value or _ENVIRONMENT_RE.fullmatch(value) is None:
            raise ValueError(
                "Target environments must be 1 to 64 characters and use only "
                "letters, digits, dots, underscores, or hyphens."
            )
        if value not in normalized:
            normalized.append(value)
    return tuple(normalized)


def _normalize_entry_weight(weight: float) -> float:
    if isinstance(weight, bool):
        raise ValueError("Catalog entry weight must be a finite positive number.")
    try:
        normalized = float(weight)
    except (TypeError, ValueError) as error:
        raise ValueError("Catalog entry weight must be a finite positive number.") from error
    if not math.isfinite(normalized) or normalized <= 0:
        raise ValueError("Catalog entry weight must be a finite positive number.")
    return normalized


def _normalized_delay_seconds(value: Any) -> float:
    try:
        delay = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(delay) or delay <= 0:
        return 0.0
    return delay / 1000.0 if delay > 10.0 else delay


def _wait_duration_seconds(value: Any) -> float:
    try:
        duration_ms = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(duration_ms) or duration_ms <= 0:
        return 0.0
    return duration_ms / 1000.0


def _typing_characters_per_second(value: Any) -> float:
    try:
        speed = float(value)
    except (TypeError, ValueError):
        speed = 6.0
    if not math.isfinite(speed) or speed <= 0:
        speed = 6.0
    if speed > 20.0:
        speed /= 12.0
    return min(10.0, max(2.5, speed))


def _typing_duration_seconds(action: Mapping[str, Any]) -> float:
    text = str(action.get("value") or action.get("text") or "")
    characters_per_second = _typing_characters_per_second(action.get("typing_speed"))
    cadence = len(text) * _TYPING_CADENCE_MULTIPLIER / characters_per_second
    word_pauses = sum(character.isspace() for character in text)
    punctuation_pauses = sum(character in ".,!?;:" for character in text)
    correction_candidates = sum(character.isalpha() for character in text)
    corrections = min(_MAX_TYPING_CORRECTIONS, correction_candidates)
    return (
        cadence
        + word_pauses * _TYPING_WORD_PAUSE_SECONDS
        + punctuation_pauses * _TYPING_PUNCTUATION_PAUSE_SECONDS
        + corrections * _TYPING_CORRECTION_SECONDS
    )


def duration_estimation_contract() -> dict[str, Any]:
    """Return the versioned constants used for catalog duration estimates."""

    return {
        "base_action_overhead_seconds": _BASE_ACTION_OVERHEAD_SECONDS,
        "delay_before_units": "seconds_when_at_most_10_otherwise_milliseconds",
        "navigation_overhead_seconds": _NAVIGATION_OVERHEAD_SECONDS,
        "pointer_overhead_seconds": _POINTER_OVERHEAD_SECONDS,
        "rounding": "ceiling_seconds",
        "scroll_overhead_seconds": _SCROLL_OVERHEAD_SECONDS,
        "select_overhead_seconds": _SELECT_OVERHEAD_SECONDS,
        "type_commit_overhead_seconds": _TYPE_COMMIT_OVERHEAD_SECONDS,
        "typing_cadence_multiplier": _TYPING_CADENCE_MULTIPLIER,
        "typing_correction_seconds": _TYPING_CORRECTION_SECONDS,
        "typing_max_corrections": _MAX_TYPING_CORRECTIONS,
        "typing_punctuation_pause_seconds": _TYPING_PUNCTUATION_PAUSE_SECONDS,
        "typing_speed_units": "wpm_when_above_20_otherwise_characters_per_second",
        "typing_word_pause_seconds": _TYPING_WORD_PAUSE_SECONDS,
        "version": DURATION_ESTIMATION_VERSION,
        "wait_units": "milliseconds",
    }


def estimate_expected_duration_seconds(workflow: Mapping[str, Any]) -> int:
    """Return a deterministic conservative whole-second playback estimate.

    Version 1 sums every explicit pre-action delay, wait duration, a bounded
    per-action allowance, pointer/select/navigation/scroll overhead, and typed
    text cadence derived from its length and declared speed. The result is
    rounded up so a fractional second is never discarded.
    """

    actions = workflow.get("actions")
    if not isinstance(actions, list):
        raise ValueError("Workflow actions must be a list.")

    total = 0.0
    for action in actions:
        if not isinstance(action, Mapping):
            continue
        action_type = str(action.get("type") or "").strip().lower()
        total += _BASE_ACTION_OVERHEAD_SECONDS
        total += _normalized_delay_seconds(action.get("delay_before", 0))

        if action_type == "wait":
            total += _wait_duration_seconds(action.get("duration", 0))
        if action_type in _POINTER_ACTION_TYPES:
            total += _POINTER_OVERHEAD_SECONDS
        if action_type == "select":
            total += _SELECT_OVERHEAD_SECONDS
        elif action_type == "type":
            total += _TYPE_COMMIT_OVERHEAD_SECONDS
            total += _typing_duration_seconds(action)
        elif action_type == "navigate":
            total += _NAVIGATION_OVERHEAD_SECONDS
        elif action_type == "scroll":
            total += _SCROLL_OVERHEAD_SECONDS

    return max(1, math.ceil(total))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _slug(value: str, fallback: str) -> str:
    result = "".join(character.lower() if character.isalnum() else "-" for character in value)
    result = "-".join(part for part in result.split("-") if part)
    return result[:64] or fallback


def _derived_seed(seed: int, index: int) -> int:
    payload = f"{seed}:{index}:{ALGORITHM_VERSION}".encode()
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def _deterministic_timestamp(seed: int, index: int) -> str:
    base = datetime(2030, 1, 1, tzinfo=timezone.utc)  # noqa: UP017 - local test venv is 3.9
    offset = ((_derived_seed(seed, index) % (366 * 24 * 60 * 60)) + index * 97) % (
        366 * 24 * 60 * 60
    )
    return (base + timedelta(seconds=offset)).isoformat().replace("+00:00", "Z")


def _normal_element_type(value: Any) -> str:
    element_type = str(value or "label").strip().lower()
    element_type = _TYPE_ALIASES.get(element_type, element_type)
    return element_type if element_type in _VALID_ELEMENT_TYPES else "label"


def _source_screen_id(screen: Mapping[str, Any], index: int) -> str:
    return str(screen.get("id") or screen.get("screen_id") or f"screen_{index + 1}")


def _source_element_id(element: Mapping[str, Any], index: int) -> str:
    return str(element.get("id") or element.get("element_id") or f"element_{index + 1}")


def _bounds(index: int, width: int, height: int) -> dict[str, int]:
    columns = 2 if width >= 900 else 1
    column = index % columns
    row = index // columns
    field_width = max(180, min(360, (width - 180) // columns))
    return {
        "x": 70 + column * (field_width + 50),
        "y": 75 + row * 58,
        "width": field_width,
        "height": min(42, max(24, height // 16)),
    }


def _options(rng: random.Random) -> list[str]:
    source = list(rng.choice(_OPTION_POOLS))
    rng.shuffle(source)
    return source[: rng.randint(3, min(5, len(source)))]


def _screen_name(profile: Mapping[str, Any], position: int, rng: random.Random) -> str:
    names = profile["screens"]
    base = names[position % len(names)]
    return f"{base} {rng.choice(('View', 'Workspace', 'Panel', 'Step'))}"


def _element_content(
    element_type: str,
    rng: random.Random,
    ordinal: int,
    screen_name: str,
) -> dict[str, Any]:
    label = f"{rng.choice(_FIELD_LABELS)} {ordinal + 1}"
    content: dict[str, Any] = {"label": label}

    if element_type == "button":
        button_label = rng.choice(_BUTTON_LABELS)
        return {"label": button_label, "text": button_label}
    if element_type in {"heading", "navigation", "toolbar", "sidebar"}:
        return {"label": screen_name, "text": screen_name}
    if element_type in {
        "label",
        "link",
        "tab",
        "menu_item",
        "table",
        "table_row",
        "table_cell",
        "progress_bar",
        "icon",
        "image",
        "modal",
        "tooltip",
        "panel",
    }:
        return {"label": label, "text": f"{label}: {rng.choice(_TEXT_VALUES)}"}
    if element_type in _TEXT_ELEMENT_TYPES:
        content["placeholder"] = f"Enter {label.lower()}"
        if element_type == "date_picker":
            content["value"] = f"203{rng.randint(0, 5)}-{rng.randint(1, 12):02}-15"
        elif element_type == "time_picker":
            content["value"] = f"{rng.randint(8, 16):02}:30"
        return content
    if element_type in _SELECT_ELEMENT_TYPES:
        choices = _options(rng)
        content.update({"options": choices, "value": rng.choice(choices)})
        return content
    if element_type in _BOOLEAN_ELEMENT_TYPES:
        content["value"] = bool(rng.randint(0, 1))
        return content
    if element_type == "slider":
        content.update({"min": 0, "max": 100, "value": rng.randrange(10, 100, 5)})
    return content


def _element_prefix(element_type: str) -> str:
    if element_type in _TEXT_ELEMENT_TYPES:
        return "input"
    if element_type in _SELECT_ELEMENT_TYPES:
        return "select"
    if element_type in _BOOLEAN_ELEMENT_TYPES:
        return "choice"
    if element_type == "button":
        return "button"
    return "display"


def _action_accepts(action_type: str, element_type: str) -> bool:
    if action_type == "type":
        return element_type in _TEXT_ELEMENT_TYPES
    if action_type == "select":
        return element_type in _SELECT_ELEMENT_TYPES
    if action_type in {"check", "uncheck", "toggle"}:
        return element_type in _BOOLEAN_ELEMENT_TYPES
    if action_type in {"drag", "drop"}:
        return element_type == "slider"
    if action_type == "submit":
        return element_type == "button"
    return True


def _action_value(
    action_type: str,
    target: Mapping[str, Any],
    rng: random.Random,
) -> Any:
    element_type = str(target["type"])
    label = str(target.get("label", "")).lower()
    if action_type == "select":
        return rng.choice(target["options"])
    if action_type in {"check", "toggle"}:
        return True
    if action_type == "uncheck":
        return False
    if action_type in {"drag", "drop"}:
        return rng.randrange(20, 90, 5)
    if action_type != "type":
        return None
    if element_type == "password_input":
        return f"CedarGate!{rng.randint(1000, 9999)}"
    if element_type == "date_picker" or "date" in label:
        return f"203{rng.randint(0, 5)}-{rng.randint(1, 12):02}-{rng.randint(10, 28):02}"
    if element_type == "time_picker" or "time" in label:
        return f"{rng.randint(8, 16):02}:{rng.choice((0, 15, 30, 45)):02}"
    if "contact" in label or "account" in label or "owner" in label:
        return f"operations.user{rng.randint(10, 999)}@alderridge.internal"
    if "quantity" in label:
        return str(rng.randint(1, 250))
    return rng.choice(_TEXT_VALUES)


def _load_templates(paths: Sequence[Path] | None) -> list[_Template]:
    selected = tuple(paths) if paths else default_example_paths()
    if not selected:
        raise ValueError("At least one base workflow is required.")

    templates: list[_Template] = []
    for raw_path in selected:
        path = Path(raw_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Base workflow does not exist: {path}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"Base workflow is not valid JSON: {path}: {error}") from error
        if not isinstance(data, dict):
            raise ValueError(f"Base workflow must be a JSON object: {path}")
        screens = data.get("screens")
        if not isinstance(screens, list) or not screens:
            raise ValueError(f"Base workflow must contain at least one screen: {path}")
        templates.append(_Template(path=path, data=data, sha256=sha256_file(path)))
    return templates


def _build_screens(
    base: Mapping[str, Any],
    profile: Mapping[str, Any],
    rng: random.Random,
    variation_index: int,
) -> tuple[
    list[dict[str, Any]],
    dict[str, str],
    dict[tuple[str, str], str],
    dict[str, str],
    dict[str, list[str]],
    dict[str, dict[str, Any]],
]:
    source_screens = base["screens"]
    source_ids = [_source_screen_id(screen, index) for index, screen in enumerate(source_screens)]
    if len(source_ids) != len(set(source_ids)):
        raise ValueError("Base workflow contains duplicate screen IDs.")

    order = list(range(len(source_screens)))
    rng.shuffle(order)
    if len(order) > 1 and order == list(range(len(order))):
        shift = 1 + variation_index % (len(order) - 1)
        order = order[shift:] + order[:shift]

    dimensions = ((1024, 768), (1200, 800), (1280, 800), (1100, 760))
    screen_map: dict[str, str] = {}
    element_map: dict[tuple[str, str], str] = {}
    element_owners: dict[str, str] = {}
    source_elements_by_screen: dict[str, list[str]] = {}
    generated_elements: dict[str, dict[str, Any]] = {}
    screens: list[dict[str, Any]] = []

    for new_position, source_index in enumerate(order):
        source_screen = source_screens[source_index]
        source_id = source_ids[source_index]
        screen_name = _screen_name(profile, new_position, rng)
        screen_id = f"screen_{new_position + 1:02}_{_slug(screen_name, 'view')}"
        screen_map[source_id] = screen_id
        width, height = dimensions[(variation_index + new_position) % len(dimensions)]

        source_elements = source_screen.get("elements")
        if not isinstance(source_elements, list):
            source_elements = []
        source_elements_by_screen[source_id] = []
        elements: list[dict[str, Any]] = []

        for element_index, source_element in enumerate(source_elements):
            if not isinstance(source_element, Mapping):
                continue
            source_element_id = _source_element_id(source_element, element_index)
            if source_element_id in source_elements_by_screen[source_id]:
                raise ValueError(
                    f"Base workflow screen {source_id!r} contains duplicate element IDs."
                )
            source_elements_by_screen[source_id].append(source_element_id)
            element_type = _normal_element_type(
                source_element.get("type") or source_element.get("element_type")
            )
            element_id = (
                f"{_element_prefix(element_type)}_{new_position + 1:02}_{element_index + 1:02}"
            )
            generated = {
                "id": element_id,
                "type": element_type,
                "bounds": _bounds(element_index, width, height),
                "enabled": True,
                "visible": True,
                **_element_content(element_type, rng, element_index, screen_name),
            }
            if element_type in _TEXT_ELEMENT_TYPES:
                generated["required"] = bool(rng.randint(0, 1))
            elements.append(generated)
            element_map[(source_id, source_element_id)] = element_id
            element_owners.setdefault(source_element_id, source_id)
            generated_elements[element_id] = generated

        extra_count = rng.randint(2, 6)
        extra_types = ("text_input", "dropdown", "checkbox", "label", "slider")
        for extra_index in range(extra_count):
            element_type = rng.choice(extra_types)
            element_index = len(elements)
            element_id = f"extra_{new_position + 1:02}_{extra_index + 1:02}"
            generated = {
                "id": element_id,
                "type": element_type,
                "bounds": _bounds(element_index, width, height),
                "enabled": True,
                "visible": True,
                "catalog_extra": True,
                **_element_content(element_type, rng, element_index, screen_name),
            }
            elements.append(generated)
            generated_elements[element_id] = generated

        screens.append(
            {
                "id": screen_id,
                "name": screen_name,
                "description": (
                    f"{screen_name} for coordinated {str(profile['industry']).lower()}."
                ),
                "width": width,
                "height": height,
                "elements": elements,
                "background_color": rng.choice(
                    ("#f8fafc", "#ffffff", "#eef2ff", "#111827", "#d4d0c8")
                ),
                "catalog": {
                    "template_screen_index": source_index,
                    "extra_field_count": extra_count,
                },
            }
        )

    return (
        screens,
        screen_map,
        element_map,
        element_owners,
        source_elements_by_screen,
        generated_elements,
    )


def _find_source_target(
    *,
    action_type: str,
    source_screen_id: str,
    requested_target: str | None,
    element_map: Mapping[tuple[str, str], str],
    element_owners: Mapping[str, str],
    source_elements_by_screen: Mapping[str, list[str]],
    generated_elements: Mapping[str, Mapping[str, Any]],
    last_target_by_screen: Mapping[str, str],
) -> tuple[str, str] | None:
    candidates: list[tuple[str, str]] = []
    if requested_target:
        requested_owner = element_owners.get(requested_target)
        if (source_screen_id, requested_target) in element_map:
            candidates.append((source_screen_id, requested_target))
        elif requested_owner:
            candidates.append((requested_owner, requested_target))

    previous = last_target_by_screen.get(source_screen_id)
    if previous:
        candidates.append((source_screen_id, previous))
    candidates.extend(
        (source_screen_id, element_id) for element_id in source_elements_by_screen[source_screen_id]
    )

    seen: set[tuple[str, str]] = set()
    for candidate_screen, candidate_element in candidates:
        key = (candidate_screen, candidate_element)
        if key in seen or key not in element_map:
            continue
        seen.add(key)
        generated = generated_elements[element_map[key]]
        if _action_accepts(action_type, str(generated["type"])):
            return key
    return None


def _build_actions(
    base: Mapping[str, Any],
    screens: Sequence[Mapping[str, Any]],
    screen_map: Mapping[str, str],
    element_map: Mapping[tuple[str, str], str],
    element_owners: Mapping[str, str],
    source_elements_by_screen: Mapping[str, list[str]],
    generated_elements: Mapping[str, Mapping[str, Any]],
    rng: random.Random,
) -> list[dict[str, Any]]:
    source_screen_ids = list(screen_map)
    screen_positions = {screen_id: index for index, screen_id in enumerate(source_screen_ids)}
    raw_actions = base.get("actions")
    if not isinstance(raw_actions, list):
        raw_actions = []

    repaired: list[dict[str, Any]] = []
    current_screen = source_screen_ids[0]
    last_target_by_screen: dict[str, str] = {}

    for raw_action in raw_actions:
        if not isinstance(raw_action, Mapping):
            continue
        action_type = str(raw_action.get("type") or "").strip().lower()
        if action_type not in _VALID_ACTION_TYPES:
            continue

        requested_target_value = raw_action.get("target_element_id") or raw_action.get("element_id")
        requested_target = (
            str(requested_target_value) if requested_target_value is not None else None
        )
        raw_screen_value = (
            raw_action.get("screen_id") or raw_action.get("screen") or raw_action.get("from_screen")
        )
        raw_screen = str(raw_screen_value) if raw_screen_value is not None else None
        if raw_screen is not None and raw_screen in screen_map:
            source_screen = raw_screen
        elif requested_target is not None and requested_target in element_owners:
            source_screen = element_owners[requested_target]
        elif (
            requested_target is not None
            and requested_target in screen_map
            and action_type in {"navigate", "wait"}
        ):
            source_screen = requested_target
        else:
            source_screen = current_screen

        if action_type == "navigate":
            target_value = (
                raw_action.get("target_screen_id")
                or raw_action.get("next_screen_id")
                or raw_action.get("to_screen")
            )
            if (
                target_value is None
                and requested_target is not None
                and requested_target in screen_map
            ):
                target_value = requested_target
            target_screen = str(target_value) if target_value is not None else None
            if target_screen not in screen_map:
                next_position = screen_positions[source_screen] + 1
                target_screen = (
                    source_screen_ids[next_position]
                    if next_position < len(source_screen_ids)
                    else None
                )
            if target_screen is None:
                continue
            generated_target = screen_map[target_screen]
            repaired.append(
                {
                    "type": "navigate",
                    "screen_id": screen_map[source_screen],
                    "target_screen_id": generated_target,
                    "next_screen_id": generated_target,
                    "delay_before": rng.randrange(100, 901, 50),
                }
            )
            current_screen = target_screen
            continue

        if action_type == "wait":
            repaired.append(
                {
                    "type": "wait",
                    "screen_id": screen_map[source_screen],
                    "duration": rng.randrange(MIN_WAIT_MS, MAX_WAIT_MS + 1, 50),
                    "delay_before": 0,
                }
            )
            current_screen = source_screen
            continue

        if action_type == "scroll":
            repaired.append(
                {
                    "type": "scroll",
                    "screen_id": screen_map[source_screen],
                    "value": rng.choice((-300, -200, 200, 300)),
                    "delay_before": rng.randrange(100, 701, 50),
                }
            )
            current_screen = source_screen
            continue

        source_target = _find_source_target(
            action_type=action_type,
            source_screen_id=source_screen,
            requested_target=requested_target,
            element_map=element_map,
            element_owners=element_owners,
            source_elements_by_screen=source_elements_by_screen,
            generated_elements=generated_elements,
            last_target_by_screen=last_target_by_screen,
        )
        if source_target is None:
            continue

        source_screen, source_element = source_target
        generated_element_id = element_map[source_target]
        generated_element = generated_elements[generated_element_id]
        action: dict[str, Any] = {
            "type": action_type,
            "screen_id": screen_map[source_screen],
            "element_id": generated_element_id,
            "delay_before": rng.randrange(100, 901, 50),
        }
        value = _action_value(action_type, generated_element, rng)
        if value is not None:
            action["value"] = value
        if action_type == "type":
            action["typing_speed"] = rng.randrange(35, 66, 5)
        if action_type in {"click", "double_click", "right_click", "hover", "drag", "drop"}:
            action["mouse_speed"] = round(rng.uniform(0.7, 1.3), 2)

        next_screen_value = raw_action.get("next_screen_id")
        if next_screen_value is not None and str(next_screen_value) in screen_map:
            action["next_screen_id"] = screen_map[str(next_screen_value)]

        repaired.append(action)
        last_target_by_screen[source_screen] = source_element
        current_screen = source_screen

    if not any(action["type"] == "wait" for action in repaired):
        repaired.append(
            {
                "type": "wait",
                "screen_id": str(screens[0]["id"]),
                "duration": rng.randrange(MIN_WAIT_MS, MAX_WAIT_MS + 1, 50),
                "delay_before": 0,
            }
        )

    order = {str(screen["id"]): index for index, screen in enumerate(screens)}
    repaired.sort(key=lambda action: order[action["screen_id"]])
    for action_index, action in enumerate(repaired):
        action["id"] = f"action_{action_index + 1:03}"
    return repaired


def generate_workflow_variation(
    base_workflow: Mapping[str, Any],
    *,
    index: int,
    seed: int = DEFAULT_SEED,
    template_sha256: str = "in-memory-template",
) -> dict[str, Any]:
    """Create one deterministic, internally valid workflow variation."""

    if index < 0:
        raise ValueError("Variation index must be non-negative.")
    if not isinstance(base_workflow.get("screens"), list) or not base_workflow["screens"]:
        raise ValueError("Base workflow must contain at least one screen.")

    variation_seed = _derived_seed(seed, index)
    rng = random.Random(variation_seed)
    profile = _BUSINESS_PROFILES[(seed + index) % len(_BUSINESS_PROFILES)]
    style = _STYLES[(seed + index) % len(_STYLES)]
    company = rng.choice(profile["companies"])
    application = rng.choice(profile["applications"])
    workflow_kind = rng.choice(profile["workflows"])
    token = hashlib.sha256(f"{seed}:{index}".encode()).hexdigest()[:10]

    (
        screens,
        screen_map,
        element_map,
        element_owners,
        source_elements_by_screen,
        generated_elements,
    ) = _build_screens(base_workflow, profile, rng, index)
    actions = _build_actions(
        base_workflow,
        screens,
        screen_map,
        element_map,
        element_owners,
        source_elements_by_screen,
        generated_elements,
        rng,
    )

    workflow = {
        "id": f"variation_{index + 1:04}_{token}",
        # Product title only — workflow/task names stay in description/catalog,
        # and tenant companies stay in organization context.
        "name": application,
        "description": (
            f"{workflow_kind} in {application} for {company} "
            f"({profile['industry'].lower()})."
        ),
        "version": "1.0.0",
        "source_video": None,
        "source_application": application,
        "screens": screens,
        "actions": actions,
        "start_screen_id": screens[0]["id"],
        "style": style,
        "settings": {
            "applications": [
                {
                    "name": application,
                    "type": "synthetic",
                    "url": f"https://{_slug(application, 'operations')}.internal",
                }
            ],
            "catalog_generated": True,
            "humanize_behavior": True,
            "no_external_generation": True,
            "simulation_speed": rng.choice((0.8, 0.9, 1.0, 1.1)),
            "theme": style,
        },
        "created_at": _deterministic_timestamp(seed, index),
        "updated_at": _deterministic_timestamp(seed, index),
        "catalog": {
            "algorithm_version": ALGORITHM_VERSION,
            "business_profile": profile["key"],
            "organization": company,
            "workflow_kind": workflow_kind,
            **_GENERATED_CONTENT_PROVENANCE,
            "template_sha256": template_sha256,
            "variation_index": index,
            "variation_seed": variation_seed,
        },
    }
    validate_workflow_integrity(workflow)
    return workflow


def validate_workflow_integrity(workflow: Mapping[str, Any]) -> None:
    """Raise ``ValueError`` when screen, target, option, or wait integrity is broken."""

    screens = workflow.get("screens")
    actions = workflow.get("actions")
    if not isinstance(screens, list) or not screens:
        raise ValueError("Workflow has no screens.")
    if not isinstance(actions, list):
        raise ValueError("Workflow actions must be a list.")

    screen_ids = [str(screen.get("id") or "") for screen in screens]
    if any(not screen_id for screen_id in screen_ids) or len(screen_ids) != len(set(screen_ids)):
        raise ValueError("Workflow screen IDs must be non-empty and unique.")
    if workflow.get("start_screen_id") not in screen_ids:
        raise ValueError("Workflow start_screen_id does not reference a screen.")

    elements_by_screen: dict[str, dict[str, Mapping[str, Any]]] = {}
    extra_ids: set[str] = set()
    for screen in screens:
        screen_id = str(screen["id"])
        elements = screen.get("elements")
        if not isinstance(elements, list):
            raise ValueError(f"Screen {screen_id} elements must be a list.")
        element_map: dict[str, Mapping[str, Any]] = {}
        for element in elements:
            element_id = str(element.get("id") or "")
            if not element_id or element_id in element_map:
                raise ValueError(f"Screen {screen_id} has invalid or duplicate element IDs.")
            element_map[element_id] = element
            if element.get("catalog_extra"):
                extra_ids.add(element_id)
        elements_by_screen[screen_id] = element_map

    action_ids: set[str] = set()
    for action in actions:
        action_id = str(action.get("id") or "")
        action_type = str(action.get("type") or "")
        screen_id = str(action.get("screen_id") or "")
        if not action_id or action_id in action_ids:
            raise ValueError("Workflow action IDs must be non-empty and unique.")
        action_ids.add(action_id)
        if action_type not in _VALID_ACTION_TYPES:
            raise ValueError(f"Action {action_id} has invalid type {action_type!r}.")
        if screen_id not in elements_by_screen:
            raise ValueError(f"Action {action_id} references missing screen {screen_id!r}.")

        if action_type in _TARGETED_ACTION_TYPES:
            element_id = str(action.get("element_id") or "")
            if element_id not in elements_by_screen[screen_id]:
                raise ValueError(f"Action {action_id} references missing element {element_id!r}.")
            if element_id in extra_ids:
                raise ValueError(f"Action {action_id} targets catalog extra field {element_id!r}.")
            target = elements_by_screen[screen_id][element_id]
            if not _action_accepts(action_type, str(target["type"])):
                raise ValueError(
                    f"Action {action_id} is incompatible with target type {target['type']!r}."
                )
            if action_type == "select":
                options = target.get("options")
                if not isinstance(options, list) or action.get("value") not in options:
                    raise ValueError(f"Action {action_id} selects a value absent from options.")

        if action_type == "navigate":
            target_screen = action.get("target_screen_id")
            if target_screen not in screen_ids:
                raise ValueError(f"Action {action_id} navigates to a missing screen.")

        next_screen = action.get("next_screen_id")
        if next_screen is not None and next_screen not in screen_ids:
            raise ValueError(f"Action {action_id} has an invalid next_screen_id.")

        if action_type == "wait":
            duration = action.get("duration")
            if not isinstance(duration, int) or not MIN_WAIT_MS <= duration <= MAX_WAIT_MS:
                raise ValueError(f"Action {action_id} has an out-of-bounds wait.")


def _catalog_owned(output_dir: Path) -> bool:
    manifest_path = output_dir / "manifest.json"
    if not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return False
    catalog_format: object = manifest.get("catalog_format")
    return catalog_format == CATALOG_FORMAT


def _immutable_publish_exists_error(destination: Path) -> FileExistsError:
    return FileExistsError(
        errno.EEXIST,
        f"Refusing to replace immutable catalog output: {destination}.",
        str(destination),
    )


def _raise_immutable_publish_error(
    destination: Path,
    error_number: int,
) -> None:
    if error_number in {errno.EEXIST, errno.ENOTEMPTY}:
        raise _immutable_publish_exists_error(destination)
    normalized_error = error_number or errno.EIO
    raise OSError(
        normalized_error,
        os.strerror(normalized_error),
        str(destination),
    )


def _publish_directory_no_replace_posix(source: Path, destination: Path) -> None:
    libc: Any = ctypes.CDLL(None, use_errno=True)
    source_bytes = os.fsencode(source)
    destination_bytes = os.fsencode(destination)
    ctypes.set_errno(0)
    if sys.platform.startswith("linux"):
        renameat2 = getattr(libc, "renameat2", None)
        if renameat2 is None:
            raise OSError(
                errno.ENOSYS,
                "Atomic no-replace directory publication is unavailable.",
                str(destination),
            )
        renameat2.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        renameat2.restype = ctypes.c_int
        result = renameat2(
            -100,  # AT_FDCWD
            source_bytes,
            -100,  # AT_FDCWD
            destination_bytes,
            1,  # RENAME_NOREPLACE
        )
    elif sys.platform == "darwin":
        renamex_np = getattr(libc, "renamex_np", None)
        if renamex_np is None:
            raise OSError(
                errno.ENOSYS,
                "Atomic no-replace directory publication is unavailable.",
                str(destination),
            )
        renamex_np.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        renamex_np.restype = ctypes.c_int
        result = renamex_np(
            source_bytes,
            destination_bytes,
            0x00000004,  # RENAME_EXCL
        )
    else:
        raise OSError(
            errno.ENOTSUP,
            "Atomic no-replace directory publication is unsupported on this platform.",
            str(destination),
        )
    if result != 0:
        _raise_immutable_publish_error(destination, ctypes.get_errno())


def _publish_directory_no_replace_windows(source: Path, destination: Path) -> None:
    win_dll: Any = getattr(ctypes, "WinDLL")
    kernel32: Any = win_dll("kernel32", use_last_error=True)
    move_file_ex = kernel32.MoveFileExW
    move_file_ex.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint,
    ]
    move_file_ex.restype = ctypes.c_int
    if move_file_ex(str(source), str(destination), 0x00000008):  # MOVEFILE_WRITE_THROUGH
        return

    get_last_error: Any = getattr(ctypes, "get_last_error")
    error_number = int(get_last_error())
    if error_number in {5, 80, 183} and os.path.lexists(destination):
        raise _immutable_publish_exists_error(destination)
    format_error: Any = getattr(ctypes, "FormatError")
    raise OSError(
        error_number,
        format_error(error_number),
        str(destination),
    )


def publish_directory_no_replace(source: Path, destination: Path) -> None:
    """Atomically publish one directory while refusing every existing destination."""

    source_path = Path(os.path.abspath(os.fspath(source)))
    destination_path = Path(os.path.abspath(os.fspath(destination)))
    if not source_path.is_dir():
        raise FileNotFoundError(f"Staged catalog directory does not exist: {source_path}.")
    if os.name == "nt":
        _publish_directory_no_replace_windows(source_path, destination_path)
    else:
        _publish_directory_no_replace_posix(source_path, destination_path)


def _install_staged_catalog(
    staging_dir: Path,
    output_dir: Path,
    *,
    materialize_apps: bool,
) -> None:
    token = uuid.uuid4().hex
    targets = ["workflows"]
    if materialize_apps:
        targets.append("apps")
    if (staging_dir / "enrichment-usage.jsonl").is_file():
        targets.append("enrichment-usage.jsonl")
    backups: dict[Path, Path] = {}
    installed: list[Path] = []

    def remove_path(path: Path) -> None:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()

    try:
        for name in targets:
            target = output_dir / name
            if target.exists():
                backup = output_dir / f".{name}.backup-{token}"
                target.replace(backup)
                backups[target] = backup
            (staging_dir / name).replace(target)
            installed.append(target)

        temporary_manifest = output_dir / f".manifest-{token}.json"
        shutil.copy2(staging_dir / "manifest.json", temporary_manifest)
        os.replace(temporary_manifest, output_dir / "manifest.json")
        # Drop a prior enrichment ledger when this publish did not include one,
        # so disabled/unenriched installs do not keep stale usage accounting.
        if "enrichment-usage.jsonl" not in targets:
            stale_usage = output_dir / "enrichment-usage.jsonl"
            if stale_usage.exists() or stale_usage.is_symlink():
                remove_path(stale_usage)
    except Exception:
        for target in reversed(installed):
            if target.exists():
                remove_path(target)
        for target, backup in backups.items():
            if backup.exists():
                backup.replace(target)
        raise
    else:
        for backup in backups.values():
            if backup.exists():
                remove_path(backup)


def plan_variation_catalog(
    *,
    count: int = 300,
    seed: int = DEFAULT_SEED,
    base_workflow_paths: Sequence[Path] | None = None,
    enrichment_config: EnrichmentConfig | None = None,
    materialize_apps: bool = False,
    target_environments: Sequence[str] | None = None,
    weight: float = DEFAULT_ENTRY_WEIGHT,
) -> dict[str, Any]:
    """Return a read-only slot/cache/cost plan without writing or calling Gemini."""

    if count < 1:
        raise ValueError("Catalog count must be at least one.")
    normalized_environments = _normalize_target_environments(target_environments)
    normalized_weight = _normalize_entry_weight(weight)
    templates = _load_templates(base_workflow_paths)
    workflows: list[dict[str, Any]] = []
    for index in range(count):
        template = templates[(seed + index) % len(templates)]
        workflows.append(
            generate_workflow_variation(
                copy.deepcopy(template.data),
                index=index,
                seed=seed,
                template_sha256=template.sha256,
            )
        )

    entries = [
        {
            "expected_duration_seconds": estimate_expected_duration_seconds(workflow),
            "id": workflow["id"],
            "index": index,
            "target_environments": list(normalized_environments),
            "weight": normalized_weight,
        }
        for index, workflow in enumerate(workflows)
    ]
    enrichment_plan: dict[str, Any]
    if enrichment_config is None:
        enrichment_plan = {
            "enabled": False,
            "projected_calls": 0,
            "status": "disabled",
        }
        plan: dict[str, Any] = {
            "projected_calls": 0,
            "status": "ready",
            "workflow_count": count,
        }
    else:
        from analyzer.catalog_enrichment import plan_catalog_enrichment

        enrichment_plan = plan_catalog_enrichment(workflows, enrichment_config)
        enrichment_plan = {"enabled": True, **enrichment_plan}
        plan = dict(enrichment_plan)

    return {
        **plan,
        "algorithm_version": ALGORITHM_VERSION,
        "catalog_format": CATALOG_FORMAT,
        "count": count,
        "dry_run": True,
        "duration_estimation": duration_estimation_contract(),
        "enrichment": enrichment_plan,
        "entries": entries,
        "materialized_apps": materialize_apps,
        "seed": seed,
        "target_environments": list(normalized_environments),
        "total_expected_duration_seconds": sum(
            entry["expected_duration_seconds"] for entry in entries
        ),
        "weight": normalized_weight,
    }


def generate_variation_catalog(
    output_dir: Path,
    *,
    count: int = 300,
    seed: int = DEFAULT_SEED,
    base_workflow_paths: Sequence[Path] | None = None,
    materialize_apps: bool = False,
    enrichment_config: EnrichmentConfig | None = None,
    enrichment_client: StructuredOutputClient | None = None,
    target_environments: Sequence[str] | None = None,
    weight: float = DEFAULT_ENTRY_WEIGHT,
    immutable_output: bool = False,
) -> dict[str, Any]:
    """Generate workflows and an optional Electron source tree for every entry.

    Existing generated catalog directories are replaced only when their
    ``manifest.json`` identifies them as owned by this generator. Immutable
    publication uses the host's atomic no-replace rename primitive.
    """

    if count < 1:
        raise ValueError("Catalog count must be at least one.")
    normalized_environments = _normalize_target_environments(target_environments)
    normalized_weight = _normalize_entry_weight(weight)
    output_dir = Path(output_dir).expanduser().resolve()
    if enrichment_config is not None:
        validate_catalog_output_cache_separation(
            output_dir,
            enrichment_config.cache_dir,
        )
    if immutable_output:
        if os.path.lexists(output_dir):
            raise _immutable_publish_exists_error(output_dir)
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        staging_dir = (
            output_dir.parent
            / f".{output_dir.name or 'catalog'}.variation-catalog-{uuid.uuid4().hex}"
        )
    else:
        output_dir.mkdir(parents=True, exist_ok=True)
        generated_paths = (output_dir / "workflows", output_dir / "apps")
        if any(path.exists() for path in generated_paths) and not _catalog_owned(output_dir):
            raise FileExistsError(
                f"Refusing to replace unowned workflows/apps directories in {output_dir}."
            )
        staging_dir = output_dir / f".variation-catalog-{uuid.uuid4().hex}"

    templates = _load_templates(base_workflow_paths)
    workflows_dir = staging_dir / "workflows"
    apps_dir = staging_dir / "apps"
    try:
        workflows_dir.mkdir(parents=True)
        if materialize_apps:
            apps_dir.mkdir(parents=True)

        entries: list[dict[str, Any]] = []
        enricher = None
        if enrichment_config is not None:
            from analyzer.catalog_enrichment import CatalogEnricher

            enrichment_config = replace(
                enrichment_config,
                usage_path=staging_dir / "enrichment-usage.jsonl",
            )
            enricher = CatalogEnricher(enrichment_config, client=enrichment_client)
    except BaseException:
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        raise

    try:
        for index in range(count):
            template = templates[(seed + index) % len(templates)]
            workflow = generate_workflow_variation(
                copy.deepcopy(template.data),
                index=index,
                seed=seed,
                template_sha256=template.sha256,
            )
            enrichment_report = None
            if enricher is not None:
                workflow, enrichment_report = enricher.enrich_workflow(
                    workflow,
                    fallback_seed=_derived_seed(seed, index),
                )
                validate_workflow_integrity(workflow)
            filename = f"{index + 1:04}-{_slug(str(workflow['name']), 'workflow')}.json"
            workflow_path = workflows_dir / filename
            _write_json(workflow_path, workflow)

            app_relative_path: str | None = None
            app_sha256: str | None = None
            if materialize_apps:
                from analyzer.generator import generate_electron_app

                app_dir = apps_dir / f"{index + 1:04}-{_slug(str(workflow['name']), 'app')}"
                generate_electron_app(
                    workflow_path,
                    app_dir,
                    install_deps=False,
                    bundle_orchestrator=False,
                )
                app_relative_path = app_dir.relative_to(staging_dir).as_posix()
                app_sha256 = sha256_tree(app_dir)

            extra_field_count = sum(
                int(screen["catalog"]["extra_field_count"]) for screen in workflow["screens"]
            )
            entry = {
                "action_count": len(workflow["actions"]),
                "app_path": app_relative_path,
                "app_sha256": app_sha256,
                "business_profile": workflow["catalog"]["business_profile"],
                "expected_duration_seconds": estimate_expected_duration_seconds(workflow),
                "extra_field_count": extra_field_count,
                "id": workflow["id"],
                "index": index,
                "name": workflow["name"],
                "screen_count": len(workflow["screens"]),
                "style": workflow["style"],
                "target_environments": list(normalized_environments),
                "template_sha256": template.sha256,
                "weight": normalized_weight,
                "workflow_path": workflow_path.relative_to(staging_dir).as_posix(),
                "workflow_sha256": sha256_file(workflow_path),
            }
            if enrichment_report is not None:
                entry["enrichment"] = enrichment_report.to_manifest()
                entry["enrichment_sha256"] = enrichment_report.enrichment_sha256
            entries.append(entry)

        catalog_identity = {
            "algorithm_version": ALGORITHM_VERSION,
            "entries": [
                {
                    "app_sha256": entry["app_sha256"],
                    "expected_duration_seconds": entry["expected_duration_seconds"],
                    "id": entry["id"],
                    "target_environments": entry["target_environments"],
                    "weight": entry["weight"],
                    "workflow_sha256": entry["workflow_sha256"],
                }
                for entry in entries
            ],
            "materialized_apps": materialize_apps,
            "target_environments": list(normalized_environments),
        }
        manifest = {
            "algorithm_version": ALGORITHM_VERSION,
            "catalog_format": CATALOG_FORMAT,
            "catalog_sha256": _canonical_json_hash(catalog_identity),
            "count": count,
            "duration_estimation": duration_estimation_contract(),
            "entries": entries,
            "enrichment": (
                enricher.manifest_summary()
                if enricher is not None
                else {"enabled": False, "status": "disabled"}
            ),
            **_GENERATED_CONTENT_PROVENANCE,
            "immutable_output": immutable_output,
            "materialized_apps": materialize_apps,
            "seed": seed,
            "target_environments": list(normalized_environments),
            "templates": [
                {
                    "name": template.path.name,
                    "sha256": template.sha256,
                }
                for template in templates
            ],
            "total_expected_duration_seconds": sum(
                entry["expected_duration_seconds"] for entry in entries
            ),
            "wait_bounds_ms": {
                "maximum": MAX_WAIT_MS,
                "minimum": MIN_WAIT_MS,
            },
        }
        _write_json(staging_dir / "manifest.json", manifest)
        if immutable_output:
            publish_directory_no_replace(staging_dir, output_dir)
        else:
            _install_staged_catalog(
                staging_dir,
                output_dir,
                materialize_apps=materialize_apps,
            )
        return manifest
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir)


def iter_catalog_workflows(
    catalog_dir: Path,
    manifest: Mapping[str, Any] | None = None,
) -> Iterable[dict[str, Any]]:
    """Yield catalog workflows in manifest order."""

    catalog_dir = Path(catalog_dir)
    if manifest is None:
        manifest = json.loads((catalog_dir / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("catalog_format") != CATALOG_FORMAT:
        raise ValueError("Unsupported variation catalog manifest.")
    for entry in manifest.get("entries", []):
        path = catalog_dir / str(entry["workflow_path"])
        yield json.loads(path.read_text(encoding="utf-8"))
