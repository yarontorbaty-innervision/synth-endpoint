"""Bounded, generation-time realism enrichment for static workflow catalogs.

This module is deliberately separate from playback. It rewrites only
user-visible strings while preserving workflow structure and provides a
deterministic local fallback whenever Gemini or its cache is unavailable.
"""

from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import math
import os
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

DEFAULT_ENRICHMENT_MODEL = "gemini-3.5-flash-lite"
ENRICHMENT_PROMPT_VERSION = "catalog-realism-v2"
ENRICHMENT_CACHE_VERSION = "1"
DEFAULT_ENRICHMENT_MAX_USD = 1.0
DEFAULT_ENRICHMENT_BATCH_SIZE = 20
DEFAULT_MAX_REQUEST_USD = 0.10
DEFAULT_MAX_REQUESTS = 1_000
DEFAULT_MAX_SLOTS = 20_000
DEFAULT_MAX_SLOTS_PER_WORKFLOW = 512
DEFAULT_MAX_CONSECUTIVE_MODEL_ERRORS = 8
MAX_BATCH_SIZE = 50
MAX_PROMPT_BYTES = 128 * 1024
MAX_REPLACEMENT_CHARS = 240
MAX_OUTPUT_TOKENS = 4_096
ALLOWED_FILE_TECH_EXTENSIONS = frozenset(
    {
        "avro",
        "c",
        "cc",
        "conf",
        "cpp",
        "csv",
        "css",
        "doc",
        "docx",
        "gif",
        "go",
        "gz",
        "h",
        "hpp",
        "html",
        "ini",
        "jpeg",
        "jpg",
        "js",
        "jsx",
        "json",
        "java",
        "log",
        "md",
        "parquet",
        "pdf",
        "php",
        "png",
        "ppt",
        "pptx",
        "py",
        "rb",
        "sql",
        "svg",
        "tar",
        "toml",
        "ts",
        "tsx",
        "txt",
        "webp",
        "xls",
        "xlsx",
        "xml",
        "yaml",
        "yml",
        "zip",
    }
)

# Conservative full-price estimates. Cached input is intentionally charged at
# the full input rate so a configured budget can never rely on a cache discount.
MODEL_PRICING_USD_PER_MILLION: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.5-flash": (1.50, 9.00),
}

FORBIDDEN_VISIBLE_WORDS = (
    "demo",
    "test",
    "sample",
    "synthetic",
    "example",
    "fictional",
)
KNOWN_BRAND_WORDS = (
    "adobe",
    "amazon",
    "apple",
    "atlassian",
    "coca-cola",
    "dhl",
    "fedex",
    "google",
    "hubspot",
    "ibm",
    "mastercard",
    "meta",
    "microsoft",
    "netflix",
    "nike",
    "openai",
    "oracle",
    "salesforce",
    "sap",
    "shopify",
    "slack",
    "stripe",
    "tesla",
    "ups",
    "visa",
    "walmart",
    "zoom",
)

_FORBIDDEN_RE = re.compile(
    rf"\b(?:{'|'.join(re.escape(word) for word in FORBIDDEN_VISIBLE_WORDS)})\b",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(
    r"(?<![\w.+-])[\w.+-]+@(?P<domain>[a-z0-9-]+(?:\.[a-z0-9-]+)+)",
    re.IGNORECASE,
)
_DOMAIN_RE = re.compile(
    r"(?<![@\w.-])(?:[a-z0-9-]+\.)+(?P<tld>[a-z]{2,})(?![\w.-])",
    re.IGNORECASE,
)
_IP_ADDRESS_RE = re.compile(
    r"(?<![\w.])(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f]*:[0-9a-f:]+)(?![\w.])",
    re.IGNORECASE,
)
_CREDENTIAL_ASSIGNMENT_RE = re.compile(
    r"\b(?:api[ _-]?key|access[ _-]?token|auth[ _-]?token|bearer|credential|"
    r"password|passwd|private[ _-]?key|secret)\b\s*(?::|=|\bis\b)\s*"
    r"['\"]?[^\s'\"]{6,}",
    re.IGNORECASE,
)
_SECRET_TOKEN_RE = re.compile(
    r"(?<![\w-])(?:"
    r"A(?:KI|SI)A[0-9A-Z]{16}|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|"
    r"sk-(?:live|test)-[A-Za-z0-9_-]{12,}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r")(?![\w-])",
)
_MODEL_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
_TYPED_ACTION_TYPES = {"input", "text_input", "type"}


class EnrichmentError(ValueError):
    """Base error for invalid or unsafe enrichment data."""


class EnrichmentUnavailableError(RuntimeError):
    """Raised when the configured model cannot be called."""


class EnrichmentAuthenticationError(EnrichmentUnavailableError):
    """Raised when Gemini rejects its environment-provided credential."""


class EnrichmentNetworkError(EnrichmentUnavailableError):
    """Raised after bounded retries cannot reach a usable Gemini service."""


class EnrichmentClientError(RuntimeError):
    """Raised when Gemini returns no usable structured output."""


@dataclass(frozen=True)
class EnrichmentSlot:
    """One allowlisted user-visible string in a workflow."""

    slot_id: str
    path: tuple[str | int, ...]
    kind: str
    current: str
    hint: str
    linked_slot_id: str | None = None

    @property
    def is_primary(self) -> bool:
        """Return whether this slot needs its own generated replacement."""

        return self.linked_slot_id is None

    def cache_value(self) -> dict[str, Any]:
        """Return stable slot material used by the disk-cache key."""

        return {
            "current": self.current,
            "hint": self.hint,
            "kind": self.kind,
            "linked_slot_id": self.linked_slot_id,
            "path": list(self.path),
            "slot_id": self.slot_id,
        }


@dataclass(frozen=True)
class GeminiUsage:
    """Gemini token counters normalized from ``usageMetadata``."""

    prompt_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    thought_tokens: int = 0

    @classmethod
    def from_metadata(cls, metadata: Mapping[str, Any] | None) -> GeminiUsage:
        """Build non-negative counters from an API response."""

        metadata = metadata or {}

        def counter(name: str) -> int:
            try:
                return max(0, int(metadata.get(name, 0) or 0))
            except (TypeError, ValueError):
                return 0

        output_tokens = counter("candidatesTokenCount")
        thought_tokens = counter("thoughtsTokenCount")
        total_tokens = counter("totalTokenCount")
        prompt_tokens = counter("promptTokenCount")
        if not prompt_tokens and total_tokens > output_tokens + thought_tokens:
            prompt_tokens = total_tokens - output_tokens - thought_tokens
        if not total_tokens:
            total_tokens = prompt_tokens + output_tokens + thought_tokens
        return cls(
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cached_tokens=counter("cachedContentTokenCount"),
            thought_tokens=thought_tokens,
        )

    def to_dict(self) -> dict[str, int]:
        """Serialize usage counters for JSON accounting."""

        return {
            "cached": self.cached_tokens,
            "output": self.output_tokens,
            "prompt": self.prompt_tokens,
            "thought": self.thought_tokens,
            "total": self.total_tokens,
        }


@dataclass(frozen=True)
class StructuredGeneration:
    """Validated transport result returned by a structured-output client."""

    payload: Mapping[str, Any]
    usage: GeminiUsage = field(default_factory=GeminiUsage)
    attempts: int = 1


class StructuredOutputClient(Protocol):
    """Small injectable interface used by catalog enrichment tests."""

    def generate(
        self,
        *,
        prompt: str,
        response_schema: Mapping[str, Any],
        max_output_tokens: int,
    ) -> StructuredGeneration | Mapping[str, Any]:
        """Generate one structured response."""


def default_enrichment_cache_dir() -> Path:
    """Return the per-user cache path without creating it."""

    root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return root / "innervision" / "catalog-enrichment"


@dataclass(frozen=True)
class EnrichmentConfig:
    """Hard bounds and storage configuration for one catalog run."""

    model: str = DEFAULT_ENRICHMENT_MODEL
    cache_dir: Path = field(default_factory=default_enrichment_cache_dir)
    max_usd: float = DEFAULT_ENRICHMENT_MAX_USD
    batch_size: int = DEFAULT_ENRICHMENT_BATCH_SIZE
    max_request_usd: float = DEFAULT_MAX_REQUEST_USD
    max_requests: int = DEFAULT_MAX_REQUESTS
    max_slots: int = DEFAULT_MAX_SLOTS
    max_slots_per_workflow: int = DEFAULT_MAX_SLOTS_PER_WORKFLOW
    max_consecutive_model_errors: int = DEFAULT_MAX_CONSECUTIVE_MODEL_ERRORS
    max_prompt_bytes: int = MAX_PROMPT_BYTES
    max_replacement_chars: int = MAX_REPLACEMENT_CHARS
    usage_path: Path | None = None
    prompt_version: str = ENRICHMENT_PROMPT_VERSION
    additional_known_brands: tuple[str, ...] = ()

    @property
    def known_brands(self) -> tuple[str, ...]:
        """Return the default blocklist plus configured extensions."""

        return tuple(dict.fromkeys((*KNOWN_BRAND_WORDS, *self.additional_known_brands)))

    def __post_init__(self) -> None:
        if self.model not in MODEL_PRICING_USD_PER_MILLION:
            supported = ", ".join(sorted(MODEL_PRICING_USD_PER_MILLION))
            raise ValueError(
                f"Unsupported or unpriced enrichment model. Choose one of: {supported}."
            )
        if not _MODEL_RE.fullmatch(self.model):
            raise ValueError("Enrichment model contains invalid characters.")
        if not math.isfinite(self.max_usd) or self.max_usd < 0:
            raise ValueError("Enrichment max USD must be a finite non-negative number.")
        if not math.isfinite(self.max_request_usd) or self.max_request_usd <= 0:
            raise ValueError("Enrichment request max USD must be a finite positive number.")
        if not 1 <= self.batch_size <= MAX_BATCH_SIZE:
            raise ValueError(f"Enrichment batch size must be between 1 and {MAX_BATCH_SIZE}.")
        if self.max_requests < 1:
            raise ValueError("Enrichment max requests must be at least one.")
        if self.max_slots < 1 or self.max_slots_per_workflow < 1:
            raise ValueError("Enrichment slot limits must be at least one.")
        if self.max_slots_per_workflow > self.max_slots:
            raise ValueError("Per-workflow slot limit cannot exceed the catalog slot limit.")
        if not 1 <= self.max_consecutive_model_errors <= 100:
            raise ValueError("Consecutive model error limit must be between 1 and 100.")
        if self.max_prompt_bytes < 1_024:
            raise ValueError("Enrichment prompt byte limit is too small.")
        if self.max_replacement_chars < 16:
            raise ValueError("Enrichment replacement length limit is too small.")
        normalized_brands: list[str] = []
        for brand in self.additional_known_brands:
            if not isinstance(brand, str):
                raise ValueError("Additional known brands must be strings.")
            normalized = brand.strip().lower()
            if not normalized or len(normalized) > 80:
                raise ValueError("Additional known brands must contain 1 to 80 characters.")
            if any(ord(character) < 32 for character in normalized):
                raise ValueError("Additional known brands cannot contain control characters.")
            normalized_brands.append(normalized)

        object.__setattr__(self, "cache_dir", Path(self.cache_dir).expanduser())
        object.__setattr__(
            self,
            "additional_known_brands",
            tuple(dict.fromkeys(normalized_brands)),
        )
        if self.usage_path is not None:
            object.__setattr__(self, "usage_path", Path(self.usage_path).expanduser())


class GeminiStructuredClient:
    """Minimal Gemini REST client with strict structured output and retries.

    The credential has no constructor or command-line parameter. It is read
    only from ``GEMINI_API_KEY`` immediately before a request and is never
    included in a URL, exception, cache entry, or usage record.
    """

    def __init__(
        self,
        model: str = DEFAULT_ENRICHMENT_MODEL,
        *,
        max_retries: int = 2,
        deadline_seconds: float = 45.0,
    ) -> None:
        if model not in MODEL_PRICING_USD_PER_MILLION or not _MODEL_RE.fullmatch(model):
            raise ValueError("Gemini client requires a supported, safely formatted model.")
        if not 0 <= max_retries <= 3:
            raise ValueError("Gemini retries must be between zero and three.")
        if not 5.0 <= deadline_seconds <= 60.0:
            raise ValueError("Gemini deadline must be between 5 and 60 seconds.")
        self.model = model
        self.max_retries = max_retries
        self.deadline_seconds = deadline_seconds

    def generate(
        self,
        *,
        prompt: str,
        response_schema: Mapping[str, Any],
        max_output_tokens: int,
    ) -> StructuredGeneration:
        """Call Gemini and parse the JSON text from its first candidate."""

        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise EnrichmentUnavailableError("GEMINI_API_KEY is not configured.")
        if not 1 <= max_output_tokens <= MAX_OUTPUT_TOKENS:
            raise EnrichmentClientError("Gemini output token limit is invalid.")
        if _request_input_byte_upper(prompt, response_schema, max_output_tokens) > MAX_PROMPT_BYTES:
            raise EnrichmentClientError("Gemini request exceeds the hard input byte limit.")

        import httpx

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        )
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": max_output_tokens,
                "responseJsonSchema": dict(response_schema),
                "responseMimeType": "application/json",
                "temperature": 0.35,
            },
        }
        timeout = httpx.Timeout(connect=4.0, read=18.0, write=8.0, pool=4.0)
        deadline = time.monotonic() + self.deadline_seconds
        attempts = 0

        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            while attempts <= self.max_retries:
                attempts += 1
                try:
                    response = client.post(
                        url,
                        headers={
                            "Content-Type": "application/json",
                            "X-goog-api-key": api_key,
                        },
                        json=body,
                    )
                    if (
                        response.status_code in _RETRYABLE_STATUS_CODES
                        and attempts <= self.max_retries
                    ):
                        self._bounded_backoff(attempts, deadline)
                        continue
                    if response.status_code in {401, 403}:
                        raise EnrichmentAuthenticationError(
                            f"Gemini authentication failed with HTTP {response.status_code}."
                        )
                    if (
                        response.status_code in _RETRYABLE_STATUS_CODES
                        or response.status_code == 404
                    ):
                        raise EnrichmentNetworkError(
                            f"Gemini remained unavailable with HTTP {response.status_code}."
                        )
                    if response.status_code != 200:
                        raise EnrichmentClientError(f"Gemini returned HTTP {response.status_code}.")
                    if len(response.content) > 1024 * 1024:
                        raise EnrichmentClientError("Gemini response exceeds the byte limit.")
                    data = response.json()
                    payload = self._extract_payload(data)
                    usage = GeminiUsage.from_metadata(data.get("usageMetadata"))
                    return StructuredGeneration(payload=payload, usage=usage, attempts=attempts)
                except (httpx.TimeoutException, httpx.TransportError) as error:
                    if attempts > self.max_retries or time.monotonic() >= deadline:
                        raise EnrichmentNetworkError(
                            f"Gemini transport failed after {attempts} attempt(s)."
                        ) from error
                    self._bounded_backoff(attempts, deadline)
                except json.JSONDecodeError as error:
                    raise EnrichmentClientError("Gemini returned malformed JSON.") from error

        raise EnrichmentClientError("Gemini retry loop ended without a response.")

    @staticmethod
    def _bounded_backoff(attempt: int, deadline: float) -> None:
        delay = min(1.0, 0.2 * (2 ** (attempt - 1)))
        remaining = deadline - time.monotonic()
        if remaining <= delay:
            raise EnrichmentNetworkError("Gemini request deadline was exhausted.")
        time.sleep(delay)

    @staticmethod
    def _extract_payload(data: Any) -> Mapping[str, Any]:
        try:
            text = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as error:
            raise EnrichmentClientError("Gemini response has no structured candidate.") from error
        if not isinstance(text, str) or len(text.encode("utf-8")) > 1024 * 1024:
            raise EnrichmentClientError("Gemini candidate is missing or too large.")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as error:
            raise EnrichmentClientError("Gemini candidate is not valid JSON.") from error
        if not isinstance(payload, Mapping):
            raise EnrichmentClientError("Gemini candidate must be a JSON object.")
        return payload


def _mapping_sequence(value: Any) -> Sequence[Any]:
    return value if isinstance(value, Sequence) and not isinstance(value, (str, bytes)) else ()


def detect_enrichment_slots(workflow: Mapping[str, Any]) -> tuple[EnrichmentSlot, ...]:
    """Return only allowlisted user-visible string slots in stable order."""

    slots: list[EnrichmentSlot] = []
    option_slots: dict[tuple[str, str, str], str] = {}
    element_hints: dict[tuple[str, str], str] = {}

    def add(
        path: tuple[str | int, ...],
        kind: str,
        value: Any,
        hint: str,
        linked_slot_id: str | None = None,
    ) -> str | None:
        if not isinstance(value, str):
            return None
        slot_id = f"slot_{len(slots) + 1:04}"
        slots.append(
            EnrichmentSlot(
                slot_id=slot_id,
                path=path,
                kind=kind,
                current=value,
                hint=hint,
                linked_slot_id=linked_slot_id,
            )
        )
        return slot_id

    for key, kind in (
        ("name", "workflow_name"),
        ("description", "workflow_description"),
        ("source_application", "workflow_application"),
    ):
        add((key,), kind, workflow.get(key), "workflow")

    screens = _mapping_sequence(workflow.get("screens"))
    for screen_index, screen_value in enumerate(screens):
        if not isinstance(screen_value, Mapping):
            continue
        screen = screen_value
        screen_id = str(screen.get("id") or "")
        screen_name = str(screen.get("name") or f"screen {screen_index + 1}")
        add(("screens", screen_index, "name"), "screen_name", screen.get("name"), screen_name)
        add(
            ("screens", screen_index, "description"),
            "screen_description",
            screen.get("description"),
            screen_name,
        )

        elements = _mapping_sequence(screen.get("elements"))
        for element_index, element_value in enumerate(elements):
            if not isinstance(element_value, Mapping):
                continue
            element = element_value
            element_id = str(element.get("id") or "")
            element_type = str(element.get("type") or "element")
            label = str(element.get("label") or element.get("text") or element_type)
            hint = f"{screen_name} | {element_type} | {label}"
            element_hints[(screen_id, element_id)] = hint
            base_path: tuple[str | int, ...] = (
                "screens",
                screen_index,
                "elements",
                element_index,
            )
            add((*base_path, "label"), "element_label", element.get("label"), hint)
            add((*base_path, "text"), "element_text", element.get("text"), hint)
            add(
                (*base_path, "placeholder"),
                "element_placeholder",
                element.get("placeholder"),
                hint,
            )

            options = _mapping_sequence(element.get("options"))
            for option_index, option in enumerate(options):
                option_slot_id = add(
                    (*base_path, "options", option_index),
                    "element_option",
                    option,
                    hint,
                )
                if option_slot_id is not None:
                    option_slots.setdefault(
                        (screen_id, element_id, str(option)),
                        option_slot_id,
                    )

            raw_value = element.get("value")
            linked_slot_id = None
            if isinstance(raw_value, str):
                linked_slot_id = option_slots.get((screen_id, element_id, raw_value))
            add(
                (*base_path, "value"),
                "element_value",
                raw_value,
                hint,
                linked_slot_id,
            )

    actions = _mapping_sequence(workflow.get("actions"))
    for action_index, action_value in enumerate(actions):
        if not isinstance(action_value, Mapping):
            continue
        action = action_value
        value = action.get("value")
        if not isinstance(value, str):
            continue
        screen_id = str(action.get("screen_id") or "")
        element_id = str(action.get("element_id") or "")
        action_type = str(action.get("type") or "action")
        hint = f"{action_type} | {element_hints.get((screen_id, element_id), element_id)}"
        linked_slot_id = None
        if action_type == "select":
            linked_slot_id = option_slots.get((screen_id, element_id, value))
        add(
            ("actions", action_index, "value"),
            "action_value",
            value,
            hint,
            linked_slot_id,
        )

    return tuple(slots)


def iter_user_visible_strings(workflow: Mapping[str, Any]) -> tuple[str, ...]:
    """Return string values covered by the enrichment allowlist."""

    return tuple(slot.current for slot in detect_enrichment_slots(workflow))


def _contains_non_internal_domain(value: str) -> bool:
    for match in _EMAIL_RE.finditer(value):
        if not match.group("domain").lower().endswith(".internal"):
            return True

    for token in re.findall(r"https?://[^\s<>'\"]+", value, flags=re.IGNORECASE):
        hostname = urlsplit(token).hostname
        if not hostname or not hostname.lower().endswith(".internal"):
            return True

    without_emails_and_urls = _EMAIL_RE.sub("", value)
    without_emails_and_urls = re.sub(
        r"https?://[^\s<>'\"]+",
        "",
        without_emails_and_urls,
        flags=re.IGNORECASE,
    )
    return any(
        match.group("tld").lower() not in ALLOWED_FILE_TECH_EXTENSIONS | {"internal"}
        for match in _DOMAIN_RE.finditer(without_emails_and_urls)
    )


def _contains_public_ip_address(value: str) -> bool:
    for match in _IP_ADDRESS_RE.finditer(value):
        try:
            address = ipaddress.ip_address(match.group(0))
        except ValueError:
            continue
        if address.is_global:
            return True
    return False


@lru_cache(maxsize=64)
def _known_brand_pattern(known_brands: tuple[str, ...]) -> re.Pattern[str] | None:
    escaped = [re.escape(brand) for brand in known_brands if brand]
    if not escaped:
        return None
    return re.compile(
        rf"(?<!\w)(?:{'|'.join(sorted(escaped, key=len, reverse=True))})(?!\w)",
        re.IGNORECASE,
    )


def _contains_known_brand(value: str, known_brands: Sequence[str]) -> bool:
    normalized = tuple(
        dict.fromkeys(brand.strip().lower() for brand in known_brands if brand.strip())
    )
    pattern = _known_brand_pattern(normalized)
    return pattern is not None and pattern.search(value) is not None


def _contains_credential_like_secret(value: str) -> bool:
    return bool(_CREDENTIAL_ASSIGNMENT_RE.search(value) or _SECRET_TOKEN_RE.search(value))


def validate_visible_value(
    value: str,
    *,
    max_chars: int = MAX_REPLACEMENT_CHARS,
    known_brands: Sequence[str] = KNOWN_BRAND_WORDS,
) -> str:
    """Validate and normalize one generated user-visible value."""

    if not isinstance(value, str):
        raise EnrichmentError("Enrichment replacements must be strings.")
    normalized = value.strip()
    if not normalized:
        raise EnrichmentError("Enrichment replacements cannot be empty.")
    if len(normalized) > max_chars:
        raise EnrichmentError("Enrichment replacement exceeds the length bound.")
    if any(ord(character) < 32 for character in normalized):
        raise EnrichmentError("Enrichment replacement contains control characters.")
    if "<" in normalized or ">" in normalized:
        raise EnrichmentError("Enrichment replacement contains markup delimiters.")
    if _FORBIDDEN_RE.search(normalized):
        raise EnrichmentError("Enrichment replacement contains a forbidden visible word.")
    if _contains_known_brand(normalized, known_brands):
        raise EnrichmentError("Enrichment replacement contains a known brand.")
    if _contains_non_internal_domain(normalized):
        raise EnrichmentError("Visible domains must use the non-routable .internal suffix.")
    if _contains_public_ip_address(normalized):
        raise EnrichmentError("Enrichment replacement contains a public IP address.")
    if _contains_credential_like_secret(normalized):
        raise EnrichmentError("Enrichment replacement contains a credential-like secret.")
    return normalized


def validate_typed_action_value(value: str) -> str:
    """Reject characters that the current OS keyboard backend cannot type portably."""
    if any(ord(character) < 32 or ord(character) > 126 for character in value):
        raise EnrichmentError("Enriched typed action values must use printable ASCII characters.")
    return value


def _is_typed_action_slot(slot: EnrichmentSlot) -> bool:
    if slot.kind != "action_value":
        return False
    action_type = slot.hint.partition("|")[0].strip().lower()
    return action_type in _TYPED_ACTION_TYPES


def assert_safe_visible_content(
    workflow: Mapping[str, Any],
    *,
    known_brands: Sequence[str] = KNOWN_BRAND_WORDS,
) -> None:
    """Raise when any allowlisted workflow string violates realism rules."""

    for value in iter_user_visible_strings(workflow):
        validate_visible_value(value, known_brands=known_brands)


def _get_path(root: Any, path: Sequence[str | int]) -> Any:
    current = root
    for part in path:
        current = current[part]
    return current


def _set_path(root: Any, path: Sequence[str | int], value: Any) -> None:
    parent = _get_path(root, path[:-1])
    parent[path[-1]] = value


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _immutable_projection(
    workflow: Mapping[str, Any],
    slots: Sequence[EnrichmentSlot],
) -> str:
    projected = copy.deepcopy(workflow)
    for slot in slots:
        _set_path(projected, slot.path, None)
    return _canonical_hash(projected)


def _validate_select_values(workflow: Mapping[str, Any]) -> None:
    for screen_value in _mapping_sequence(workflow.get("screens")):
        if not isinstance(screen_value, Mapping):
            continue
        for element_value in _mapping_sequence(screen_value.get("elements")):
            if not isinstance(element_value, Mapping):
                continue
            options = element_value.get("options")
            if not isinstance(options, list):
                continue
            if len(options) != len(set(options)):
                raise EnrichmentError("Enrichment produced duplicate select options.")
            value = element_value.get("value")
            if isinstance(value, str) and value not in options:
                raise EnrichmentError("Enrichment detached a select value from its options.")


def apply_enrichment_replacements(
    workflow: dict[str, Any],
    slots: Sequence[EnrichmentSlot],
    replacements: Mapping[str, str],
    *,
    max_chars: int = MAX_REPLACEMENT_CHARS,
    known_brands: Sequence[str] = KNOWN_BRAND_WORDS,
) -> dict[str, Any]:
    """Apply a complete replacement set atomically and validate all references."""

    primary_slots = {slot.slot_id: slot for slot in slots if slot.is_primary}
    if set(replacements) != set(primary_slots):
        raise EnrichmentError("Replacement IDs must exactly match the primary slot IDs.")

    normalized: dict[str, str] = {}
    for slot_id, value in replacements.items():
        normalized_value = validate_visible_value(
            value,
            max_chars=max_chars,
            known_brands=known_brands,
        )
        if _is_typed_action_slot(primary_slots[slot_id]):
            normalized_value = validate_typed_action_value(normalized_value)
        normalized[slot_id] = normalized_value
    for slot in slots:
        try:
            current = _get_path(workflow, slot.path)
        except (KeyError, IndexError, TypeError) as error:
            raise EnrichmentError("Enrichment slots are stale or structurally invalid.") from error
        if current != slot.current:
            raise EnrichmentError("Enrichment slots no longer match the workflow.")

    before_projection = _immutable_projection(workflow, slots)
    enriched = copy.deepcopy(workflow)
    for slot in slots:
        source_slot_id = slot.linked_slot_id or slot.slot_id
        _set_path(enriched, slot.path, normalized[source_slot_id])

    if _immutable_projection(enriched, slots) != before_projection:
        raise EnrichmentError("Enrichment attempted to change immutable workflow structure.")

    _validate_select_values(enriched)
    from analyzer.variation_catalog import validate_workflow_integrity

    validate_workflow_integrity(enriched)
    assert_safe_visible_content(enriched, known_brands=known_brands)
    return enriched


_COMPANIES = (
    "Alder Ridge Operations",
    "Blue Heron Supply",
    "Cedar Vale Services",
    "Copper Finch Logistics",
    "Granite Harbor Group",
    "Juniper Field Partners",
    "Larkspur Works",
    "Maple Strand Industries",
    "Pinehaven Resources",
    "Silver Brook Cooperative",
)
_APPLICATIONS = (
    "Aperture Operations",
    "Clearpath Workspace",
    "Ledgerline",
    "Northfield Console",
    "Opsbridge",
    "Record Harbor",
    "Routecraft",
    "Service Registry",
)
_WORKFLOWS = (
    "Account Reconciliation",
    "Appointment Coordination",
    "Inventory Intake",
    "Invoice Approval",
    "Order Fulfillment",
    "Procurement Review",
    "Service Request Management",
    "Shipment Scheduling",
)
_SCREEN_NAMES = (
    "Account Overview",
    "Approval Queue",
    "Contact Details",
    "Invoice Review",
    "Operations Dashboard",
    "Order Details",
    "Record Search",
    "Request Summary",
    "Schedule Review",
    "Secure Sign In",
)
_FIELD_LABELS = (
    "Account Number",
    "Assigned Owner",
    "Billing Address",
    "Contact Name",
    "Department",
    "Effective Date",
    "Invoice Number",
    "Order Reference",
    "Priority",
    "Product Name",
    "Quantity",
    "Region",
    "Request Notes",
    "Status",
    "Supplier",
)
_OPTION_VALUES = (
    "Awaiting Approval",
    "Approved",
    "Assigned",
    "Completed",
    "Deferred",
    "In Progress",
    "Needs Review",
    "On Hold",
    "Scheduled",
    "Submitted",
)
_PEOPLE = (
    "Amelia Hart",
    "Caleb Moreno",
    "Daria Bennett",
    "Elias Ward",
    "Imani Brooks",
    "Jonah Patel",
    "Leona Kim",
    "Micah Foster",
    "Nora Castillo",
    "Theo Lawson",
)
_PRODUCTS = (
    "Atlas Filing Cabinet",
    "Cobalt Safety Kit",
    "Harbor Desk Lamp",
    "Juniper Storage Bin",
    "Meridian Label Printer",
    "Orchard Mobile Cart",
    "Ridgeway Sensor Pack",
    "Willow Conference Chair",
)
_ADDRESSES = (
    "184 Alder Passage, Northmere, OR 97031",
    "267 Bracken Way, Lakehurst, VT 05461",
    "418 Copperleaf Avenue, Westhaven, IA 50124",
    "735 Juniper Row, Pine Crossing, NM 87018",
    "902 Larkspur Street, Brookfield, ME 04019",
)
_TEXT_VALUES = (
    "Quarterly equipment renewal",
    "Regional inventory transfer",
    "Priority service coordination",
    "Scheduled facilities review",
    "Supplier account reconciliation",
    "Warehouse receiving adjustment",
)


def _stable_index(slot: EnrichmentSlot, seed: int, salt: str, size: int) -> int:
    material = json.dumps(
        {
            "current": slot.current,
            "path": list(slot.path),
            "salt": salt,
            "seed": seed,
            "slot_id": slot.slot_id,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big") % size


def _pick(pool: Sequence[str], slot: EnrichmentSlot, seed: int, salt: str) -> str:
    return pool[_stable_index(slot, seed, salt, len(pool))]


def _numeric_token(slot: EnrichmentSlot, seed: int, digits: int = 5) -> int:
    lower: int = 10 ** (digits - 1)
    width = 9 * lower
    return lower + _stable_index(slot, seed, "number", width)


def _hint_has_token(hint: str, *tokens: str) -> bool:
    """Match whole hint tokens so 'date' does not hit 'description'."""

    return any(re.search(rf"\b{re.escape(token)}\b", hint) for token in tokens)


def _fallback_value(
    slot: EnrichmentSlot,
    seed: int,
    known_brands: Sequence[str],
) -> str:
    try:
        current = validate_visible_value(slot.current, known_brands=known_brands)
        if _is_typed_action_slot(slot):
            current = validate_typed_action_value(current)
        return current
    except EnrichmentError:
        pass

    hint = f"{slot.hint} {slot.current}".lower()
    if slot.kind == "workflow_name":
        return _pick(_APPLICATIONS, slot, seed, "application")
    if slot.kind == "workflow_description":
        return (
            f"Coordinate {_pick(_WORKFLOWS, slot, seed, 'flow').lower()} records "
            f"in {_pick(_APPLICATIONS, slot, seed, 'application')} "
            f"for {_pick(_COMPANIES, slot, seed, 'company')} regional teams."
        )
    if slot.kind == "workflow_application":
        return _pick(_APPLICATIONS, slot, seed, "application")
    if slot.kind == "screen_name":
        return _pick(_SCREEN_NAMES, slot, seed, "screen")
    if slot.kind == "screen_description":
        return (
            f"Review {_pick(_WORKFLOWS, slot, seed, 'flow').lower()} details "
            f"and coordinate the next operational step."
        )
    if slot.kind == "element_label":
        return _pick(_FIELD_LABELS, slot, seed, "label")
    if slot.kind == "element_placeholder":
        return f"Enter {_pick(_FIELD_LABELS, slot, seed, 'placeholder').lower()}"
    if slot.kind == "element_option":
        option_index = slot.path[-1] if isinstance(slot.path[-1], int) else 0
        start = _stable_index(slot, seed, "option-set", len(_OPTION_VALUES))
        return _OPTION_VALUES[(start + option_index) % len(_OPTION_VALUES)]

    if _hint_has_token(hint, "password"):
        return f"Cedar!{_numeric_token(slot, seed, 4)}"
    if _hint_has_token(hint, "email", "contact", "owner"):
        person = _pick(_PEOPLE, slot, seed, "person").lower().replace(" ", ".")
        domain = _pick(
            ("alderridge", "blueheron", "cedarvale", "copperfinch", "graniteharbor"),
            slot,
            seed,
            "domain",
        )
        return f"{person}@{domain}.internal"
    if _hint_has_token(hint, "url", "website"):
        domain = _pick(
            ("accounts", "operations", "procurement", "records", "service"),
            slot,
            seed,
            "url",
        )
        return f"https://portal.{domain}.internal"
    if _hint_has_token(hint, "address", "location"):
        return _pick(_ADDRESSES, slot, seed, "address")
    if _hint_has_token(hint, "invoice"):
        return f"INV-2031-{_numeric_token(slot, seed, 5)}"
    if _hint_has_token(hint, "order", "purchase"):
        return f"PO-31-{_numeric_token(slot, seed, 5)}"
    if _hint_has_token(hint, "product", "item"):
        return _pick(_PRODUCTS, slot, seed, "product")
    if _hint_has_token(hint, "person") or "contact name" in hint or hint.endswith(" name"):
        return _pick(_PEOPLE, slot, seed, "person")
    if _hint_has_token(hint, "company", "organization", "supplier", "vendor"):
        return _pick(_COMPANIES, slot, seed, "company")
    if _hint_has_token(hint, "date"):
        month = 1 + _stable_index(slot, seed, "month", 12)
        day = 10 + _stable_index(slot, seed, "day", 19)
        return f"2031-{month:02}-{day:02}"
    if _hint_has_token(hint, "time"):
        hour = 8 + _stable_index(slot, seed, "hour", 9)
        minute = (0, 15, 30, 45)[_stable_index(slot, seed, "minute", 4)]
        return f"{hour:02}:{minute:02}"
    if _hint_has_token(hint, "quantity", "amount") or "number of" in hint:
        return str(1 + _stable_index(slot, seed, "quantity", 250))
    if _hint_has_token(hint, "reference", "code", "account"):
        return f"REF-{_numeric_token(slot, seed, 6)}"
    if slot.kind in {"element_value", "action_value"}:
        return _pick(_TEXT_VALUES, slot, seed, "value")
    return _pick(
        (*_TEXT_VALUES, *_PRODUCTS, *_PEOPLE, *_COMPANIES),
        slot,
        seed,
        "text",
    )


def deterministic_fallback_replacements(
    workflow: Mapping[str, Any],
    slots: Sequence[EnrichmentSlot] | None = None,
    *,
    seed: int = 0,
    known_brands: Sequence[str] = KNOWN_BRAND_WORDS,
) -> dict[str, str]:
    """Return repeatable safe replacements without network access."""

    selected = tuple(slots or detect_enrichment_slots(workflow))
    replacements: dict[str, str] = {}
    used_options: dict[tuple[str | int, ...], set[str]] = {}
    for slot in selected:
        if not slot.is_primary:
            continue
        value = _fallback_value(slot, seed, known_brands)
        if slot.kind == "element_option":
            option_parent = slot.path[:-1]
            used = used_options.setdefault(option_parent, set())
            if value in used:
                value = next(
                    (candidate for candidate in _OPTION_VALUES if candidate not in used),
                    f"Operational Choice {int(slot.path[-1]) + 1}",
                )
            used.add(value)
        replacements[slot.slot_id] = validate_visible_value(
            value,
            known_brands=known_brands,
        )
    return replacements


def _primary_slots(slots: Sequence[EnrichmentSlot]) -> tuple[EnrichmentSlot, ...]:
    return tuple(slot for slot in slots if slot.is_primary)


def _build_prompt(
    workflow: Mapping[str, Any],
    slots: Sequence[EnrichmentSlot],
    prompt_version: str,
    known_brands: Sequence[str],
) -> str:
    context = {
        "business_profile": workflow.get("catalog", {}).get("business_profile")
        if isinstance(workflow.get("catalog"), Mapping)
        else None,
        "style": workflow.get("style"),
        "workflow_id": workflow.get("id"),
    }
    slot_payload = [
        {
            "current": slot.current,
            "hint": slot.hint,
            "kind": slot.kind,
            "slot_id": slot.slot_id,
        }
        for slot in slots
    ]
    forbidden = ", ".join(FORBIDDEN_VISIBLE_WORDS)
    brands = ", ".join(known_brands)
    return (
        f"Prompt version: {prompt_version}\n"
        "Rewrite the supplied user-visible UI strings for a believable enterprise workflow. "
        "Return exactly one replacement for every slot_id and no other IDs.\n\n"
        "All people, organizations, postal addresses, invoice names and numbers, order names "
        "and numbers, product names, and enterprise labels must be realistic but wholly "
        "invented. Never use a real or widely known brand. Preserve each slot's semantic "
        "purpose and data format. Keep labels concise and descriptions under 200 characters. "
        f"Visible output must never contain these words: {forbidden}. "
        f"Configured known brands that must not appear: {brands}. "
        "Any email, host, or URL must use a plausible non-routable .internal domain; never use "
        "a public, example, or testing domain. Do not emit public IP addresses, credentials, "
        "secrets, HTML, Markdown, explanations, IDs, workflow structure, or action targets as "
        "replacement values. Values for type, input, and text_input actions must contain "
        "printable ASCII characters only.\n\n"
        f"Workflow context:\n{json.dumps(context, ensure_ascii=False, sort_keys=True)}\n\n"
        f"Slots:\n{json.dumps(slot_payload, ensure_ascii=False, sort_keys=True)}"
    )


def _response_schema(slots: Sequence[EnrichmentSlot], max_chars: int) -> dict[str, Any]:
    slot_ids = [slot.slot_id for slot in slots]
    return {
        "additionalProperties": False,
        "properties": {
            "replacements": {
                "items": {
                    "additionalProperties": False,
                    "properties": {
                        "slot_id": {"enum": slot_ids, "type": "string"},
                        "value": {
                            "maxLength": max_chars,
                            "minLength": 1,
                            "type": "string",
                        },
                    },
                    "required": ["slot_id", "value"],
                    "type": "object",
                },
                "maxItems": len(slot_ids),
                "minItems": len(slot_ids),
                "type": "array",
            }
        },
        "required": ["replacements"],
        "type": "object",
    }


def _parse_structured_replacements(
    payload: Mapping[str, Any],
    slots: Sequence[EnrichmentSlot],
    max_chars: int,
    known_brands: Sequence[str] = KNOWN_BRAND_WORDS,
) -> dict[str, str]:
    if set(payload) != {"replacements"}:
        raise EnrichmentError("Structured response contains unexpected fields.")
    items = payload.get("replacements")
    if not isinstance(items, list):
        raise EnrichmentError("Structured response replacements must be an array.")

    expected = {slot.slot_id for slot in slots}
    replacements: dict[str, str] = {}
    for item in items:
        if not isinstance(item, Mapping) or set(item) != {"slot_id", "value"}:
            raise EnrichmentError("Structured replacement has unexpected fields.")
        slot_id = item.get("slot_id")
        if not isinstance(slot_id, str) or slot_id not in expected or slot_id in replacements:
            raise EnrichmentError("Structured replacement has an invalid or duplicate slot ID.")
        value = item.get("value")
        if not isinstance(value, str):
            raise EnrichmentError("Enrichment replacements must be strings.")
        replacements[slot_id] = validate_visible_value(
            value,
            max_chars=max_chars,
            known_brands=known_brands,
        )
    if set(replacements) != expected:
        raise EnrichmentError("Structured response omitted one or more slots.")
    return replacements


def enrichment_cache_key(
    *,
    model: str,
    prompt: str,
    prompt_version: str,
    slots: Sequence[EnrichmentSlot],
) -> str:
    """Hash all cache-key inputs required for deterministic reuse."""

    return _canonical_hash(
        {
            "cache_version": ENRICHMENT_CACHE_VERSION,
            "model": model,
            "prompt": prompt,
            "prompt_version": prompt_version,
            "slots": [slot.cache_value() for slot in slots],
        }
    )


class _DiskCache:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> Mapping[str, Any] | None:
        path = self._path(key)
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return None
        if not isinstance(envelope, Mapping):
            return None
        if envelope.get("cache_version") != ENRICHMENT_CACHE_VERSION or envelope.get("key") != key:
            return None
        payload = envelope.get("payload")
        if not isinstance(payload, Mapping):
            return None
        return payload

    def put(self, key: str, payload: Mapping[str, Any]) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        envelope = {
            "cache_version": ENRICHMENT_CACHE_VERSION,
            "key": key,
            "payload": payload,
        }
        try:
            temporary.write_text(
                json.dumps(envelope, ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()


@dataclass
class _UsageTotals:
    prompt_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    thought_tokens: int = 0

    def add(self, usage: GeminiUsage) -> None:
        self.prompt_tokens += usage.prompt_tokens
        self.output_tokens += usage.output_tokens
        self.total_tokens += usage.total_tokens
        self.cached_tokens += usage.cached_tokens
        self.thought_tokens += usage.thought_tokens

    def snapshot(self) -> tuple[int, int, int, int, int]:
        return (
            self.prompt_tokens,
            self.output_tokens,
            self.total_tokens,
            self.cached_tokens,
            self.thought_tokens,
        )

    def delta(self, before: tuple[int, int, int, int, int]) -> GeminiUsage:
        return GeminiUsage(
            prompt_tokens=self.prompt_tokens - before[0],
            output_tokens=self.output_tokens - before[1],
            total_tokens=self.total_tokens - before[2],
            cached_tokens=self.cached_tokens - before[3],
            thought_tokens=self.thought_tokens - before[4],
        )

    def to_dict(self) -> dict[str, int]:
        return GeminiUsage(
            prompt_tokens=self.prompt_tokens,
            output_tokens=self.output_tokens,
            total_tokens=self.total_tokens,
            cached_tokens=self.cached_tokens,
            thought_tokens=self.thought_tokens,
        ).to_dict()


def estimate_usage_cost_usd(model: str, usage: GeminiUsage) -> float:
    """Estimate full-price USD from normalized token counters."""

    input_rate, output_rate = MODEL_PRICING_USD_PER_MILLION[model]
    billable_output = usage.output_tokens + usage.thought_tokens
    return (usage.prompt_tokens * input_rate + billable_output * output_rate) / 1_000_000


def estimate_request_max_usd(
    model: str,
    prompt: str,
    max_output_tokens: int,
    response_schema: Mapping[str, Any] | None = None,
) -> float:
    """Return a conservative request envelope based on serialized input bytes."""

    input_rate, output_rate = MODEL_PRICING_USD_PER_MILLION[model]
    input_token_upper_bound = _request_input_byte_upper(
        prompt,
        response_schema,
        max_output_tokens,
    )
    return (input_token_upper_bound * input_rate + max_output_tokens * output_rate) / 1_000_000


def _request_input_byte_upper(
    prompt: str,
    response_schema: Mapping[str, Any] | None,
    max_output_tokens: int,
) -> int:
    if response_schema is None:
        return len(prompt.encode("utf-8"))
    request_body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": max_output_tokens,
            "responseJsonSchema": response_schema,
            "responseMimeType": "application/json",
            "temperature": 0.35,
        },
    }
    return len(
        json.dumps(
            request_body,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )


def _max_output_tokens(slot_count: int) -> int:
    return min(MAX_OUTPUT_TOKENS, max(256, slot_count * 64))


def _workflow_enrichment_hash(
    workflow: Mapping[str, Any],
    slots: Sequence[EnrichmentSlot],
) -> str:
    return _canonical_hash(
        [
            {
                "path": list(slot.path),
                "value": _get_path(workflow, slot.path),
            }
            for slot in slots
        ]
    )


@dataclass(frozen=True)
class WorkflowEnrichmentReport:
    """Per-workflow accounting recorded in the catalog manifest."""

    status: str
    enrichment_sha256: str
    slots: int
    primary_slots: int
    batches: int
    cache_hits: int
    calls: int
    tokens: GeminiUsage
    cost_usd: float
    fallback_batches: int
    model_success_batches: int
    budget_exhausted: bool

    def to_manifest(self) -> dict[str, Any]:
        return {
            "batches": self.batches,
            "budget_exhausted": self.budget_exhausted,
            "cache_hits": self.cache_hits,
            "calls": self.calls,
            "cost_usd": round(self.cost_usd, 8),
            "enrichment_sha256": self.enrichment_sha256,
            "fallback_batches": self.fallback_batches,
            "model_success_batches": self.model_success_batches,
            "primary_slots": self.primary_slots,
            "slots": self.slots,
            "status": self.status,
            "tokens": self.tokens.to_dict(),
        }


class CatalogEnricher:
    """Stateful bounded enricher shared across every workflow in a catalog."""

    def __init__(
        self,
        config: EnrichmentConfig,
        *,
        client: StructuredOutputClient | None = None,
    ) -> None:
        self.config = config
        self._client = client
        self._client_disabled = False
        self._consecutive_model_errors = 0
        self._cache = _DiskCache(config.cache_dir)
        self.calls = 0
        self.cache_hits = 0
        self.total_slots = 0
        self.reserved_usd = 0.0
        self.cost_usd = 0.0
        self.usage = _UsageTotals()
        self._reports: list[WorkflowEnrichmentReport] = []

    def _record(self, record: Mapping[str, Any]) -> None:
        path = self.config.usage_path
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "recorded_at": datetime.now(timezone.utc).isoformat(),  # noqa: UP017 - test Python 3.9
            "provider": "gemini",
            "model": self.config.model,
            **record,
        }
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")

    def _client_instance(self) -> StructuredOutputClient:
        if self._client_disabled:
            raise EnrichmentUnavailableError("Gemini enrichment circuit is open.")
        if self._client is None:
            if not os.environ.get("GEMINI_API_KEY"):
                self._client_disabled = True
                raise EnrichmentUnavailableError("GEMINI_API_KEY is not configured.")
            try:
                self._client = GeminiStructuredClient(self.config.model)
            except (ValueError, EnrichmentUnavailableError) as error:
                self._client_disabled = True
                raise EnrichmentUnavailableError("Gemini enrichment is unavailable.") from error
        return self._client

    def _coerce_generation(
        self,
        result: StructuredGeneration | Mapping[str, Any],
    ) -> StructuredGeneration:
        if isinstance(result, StructuredGeneration):
            return result
        if isinstance(result, Mapping):
            return StructuredGeneration(payload=result)
        raise EnrichmentClientError("Structured client returned an unsupported result.")

    def enrich_workflow(
        self,
        workflow: dict[str, Any],
        *,
        fallback_seed: int = 0,
    ) -> tuple[dict[str, Any], WorkflowEnrichmentReport]:
        """Enrich one workflow, falling back locally for every failed batch."""

        slots = detect_enrichment_slots(workflow)
        primary = _primary_slots(slots)
        fallback_replacements = deterministic_fallback_replacements(
            workflow,
            slots,
            seed=fallback_seed,
            known_brands=self.config.known_brands,
        )
        usage_before = self.usage.snapshot()
        calls_before = self.calls
        cache_before = self.cache_hits
        cost_before = self.cost_usd
        fallback_batches = 0
        model_success_batches = 0
        batch_sources: list[str] = []
        budget_exhausted = False

        if not primary:
            enriched = copy.deepcopy(workflow)
            report = WorkflowEnrichmentReport(
                status="no_slots",
                enrichment_sha256=_workflow_enrichment_hash(enriched, slots),
                slots=len(slots),
                primary_slots=0,
                batches=0,
                cache_hits=0,
                calls=0,
                tokens=GeminiUsage(),
                cost_usd=0.0,
                fallback_batches=0,
                model_success_batches=0,
                budget_exhausted=False,
            )
            self._reports.append(report)
            return enriched, report

        slot_limit_hit = (
            len(slots) > self.config.max_slots_per_workflow
            or self.total_slots + len(slots) > self.config.max_slots
        )
        self.total_slots += len(slots)
        if slot_limit_hit:
            if primary:
                limited_batches = [
                    primary[index : index + self.config.batch_size]
                    for index in range(0, len(primary), self.config.batch_size)
                ]
            else:
                limited_batches = [[]]
            batch_count = len(limited_batches)
            enriched = apply_enrichment_replacements(
                workflow,
                slots,
                fallback_replacements,
                max_chars=self.config.max_replacement_chars,
                known_brands=self.config.known_brands,
            )
            report = WorkflowEnrichmentReport(
                status="slot_limit_fallback",
                enrichment_sha256=_workflow_enrichment_hash(enriched, slots),
                slots=len(slots),
                primary_slots=len(primary),
                batches=batch_count,
                cache_hits=0,
                calls=0,
                tokens=GeminiUsage(),
                cost_usd=0.0,
                fallback_batches=batch_count,
                model_success_batches=0,
                budget_exhausted=False,
            )
            self._record(
                {
                    "batch": 0,
                    "cache_hit": False,
                    "cost_usd": 0.0,
                    "slot_count": len(primary),
                    "status": "slot_limit_fallback",
                    "tokens": GeminiUsage().to_dict(),
                    "workflow_id": workflow.get("id"),
                }
            )
            self._reports.append(report)
            return enriched, report

        replacements: dict[str, str] = {}
        pending_cache_writes: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        batches = [
            primary[index : index + self.config.batch_size]
            for index in range(0, len(primary), self.config.batch_size)
        ]
        for batch_index, batch in enumerate(batches):
            prompt = _build_prompt(
                workflow,
                batch,
                self.config.prompt_version,
                self.config.known_brands,
            )
            schema = _response_schema(batch, self.config.max_replacement_chars)
            key = enrichment_cache_key(
                model=self.config.model,
                prompt=prompt,
                prompt_version=self.config.prompt_version,
                slots=batch,
            )
            cached_payload = self._cache.get(key)
            if cached_payload is not None:
                try:
                    batch_replacements = _parse_structured_replacements(
                        cached_payload,
                        batch,
                        self.config.max_replacement_chars,
                        self.config.known_brands,
                    )
                except EnrichmentError:
                    cached_payload = None
                else:
                    replacements.update(batch_replacements)
                    self.cache_hits += 1
                    self._consecutive_model_errors = 0
                    batch_sources.append("cache")
                    self._record(
                        {
                            "batch": batch_index,
                            "cache_hit": True,
                            "cost_usd": 0.0,
                            "slot_count": len(batch),
                            "status": "cache_hit",
                            "tokens": GeminiUsage().to_dict(),
                            "workflow_id": workflow.get("id"),
                        }
                    )
                    continue

            max_output_tokens = _max_output_tokens(len(batch))
            request_max_usd = estimate_request_max_usd(
                self.config.model,
                prompt,
                max_output_tokens,
                schema,
            )
            request_input_byte_upper = _request_input_byte_upper(
                prompt,
                schema,
                max_output_tokens,
            )
            accounted_usage = GeminiUsage()
            accounted_cost = 0.0
            accounted_attempts = 0
            reason: str | None = None
            if request_input_byte_upper > self.config.max_prompt_bytes:
                reason = "prompt_bound"
            elif request_max_usd > self.config.max_request_usd:
                reason = "request_cost_bound"
            elif self.calls >= self.config.max_requests:
                reason = "request_limit"
            elif self.reserved_usd + request_max_usd > self.config.max_usd + 1e-12:
                reason = "budget_exhausted"
                budget_exhausted = True
            elif self._client_disabled:
                reason = "client_unavailable"

            client: StructuredOutputClient | None = None
            if reason is None:
                try:
                    client = self._client_instance()
                except EnrichmentUnavailableError:
                    reason = "client_unavailable"

            if reason is None and client is not None:
                self.calls += 1
                self.reserved_usd += request_max_usd
                try:
                    result = client.generate(
                        prompt=prompt,
                        response_schema=schema,
                        max_output_tokens=max_output_tokens,
                    )
                    generation = self._coerce_generation(result)
                    accounted_usage = generation.usage
                    accounted_attempts = generation.attempts
                    self.usage.add(generation.usage)
                    request_cost = estimate_usage_cost_usd(self.config.model, generation.usage)
                    accounted_cost = request_cost
                    self.cost_usd += request_cost
                    if generation.usage.prompt_tokens > request_input_byte_upper:
                        raise EnrichmentError("Usage exceeded the prompt token envelope.")
                    if (
                        generation.usage.output_tokens + generation.usage.thought_tokens
                        > max_output_tokens
                    ):
                        raise EnrichmentError("Usage exceeded the output token envelope.")
                    if request_cost > self.config.max_request_usd + 1e-12:
                        raise EnrichmentError("Usage exceeded the per-request cost bound.")
                    if self.cost_usd > self.config.max_usd + 1e-12:
                        budget_exhausted = True
                        raise EnrichmentError("Usage exceeded the catalog cost bound.")
                    batch_replacements = _parse_structured_replacements(
                        generation.payload,
                        batch,
                        self.config.max_replacement_chars,
                        self.config.known_brands,
                    )
                except EnrichmentAuthenticationError:
                    self._client_disabled = True
                    reason = "authentication_error"
                except EnrichmentNetworkError:
                    self._client_disabled = True
                    reason = "network_error"
                except EnrichmentUnavailableError:
                    self._client_disabled = True
                    reason = "client_unavailable"
                except OSError:
                    self._client_disabled = True
                    reason = "network_error"
                except (EnrichmentClientError, EnrichmentError, RuntimeError):
                    self._consecutive_model_errors += 1
                    if self._consecutive_model_errors >= self.config.max_consecutive_model_errors:
                        self._client_disabled = True
                    reason = "model_error"
                else:
                    self._consecutive_model_errors = 0
                    model_success_batches += 1
                    replacements.update(batch_replacements)
                    batch_sources.append("model")
                    pending_cache_writes.append(
                        (
                            key,
                            {
                                "replacements": [
                                    {"slot_id": slot_id, "value": value}
                                    for slot_id, value in sorted(batch_replacements.items())
                                ]
                            },
                            {
                                "attempts": generation.attempts,
                                "batch": batch_index,
                                "cache_hit": False,
                                "cost_usd": round(request_cost, 8),
                                "reserved_max_usd": round(request_max_usd, 8),
                                "slot_count": len(batch),
                                "tokens": generation.usage.to_dict(),
                                "workflow_id": workflow.get("id"),
                            },
                        )
                    )
                    continue

            fallback_batches += 1
            batch_sources.append(reason or "fallback")
            replacements.update(
                {slot.slot_id: fallback_replacements[slot.slot_id] for slot in batch}
            )
            self._record(
                {
                    "batch": batch_index,
                    "cache_hit": False,
                    "cost_usd": round(accounted_cost, 8),
                    "attempts": accounted_attempts,
                    "slot_count": len(batch),
                    "status": reason or "fallback",
                    "tokens": accounted_usage.to_dict(),
                    "workflow_id": workflow.get("id"),
                }
            )

        transaction_valid = True
        try:
            enriched = apply_enrichment_replacements(
                workflow,
                slots,
                replacements,
                max_chars=self.config.max_replacement_chars,
                known_brands=self.config.known_brands,
            )
        except (EnrichmentError, ValueError):
            transaction_valid = False
            fallback_batches = len(batches)
            batch_sources = ["transaction_fallback"] * len(batches)
            enriched = apply_enrichment_replacements(
                workflow,
                slots,
                fallback_replacements,
                max_chars=self.config.max_replacement_chars,
                known_brands=self.config.known_brands,
            )

        for key, payload, usage_record in pending_cache_writes:
            cache_status = "transaction_invalidated"
            if transaction_valid:
                cache_status = "success"
                try:
                    self._cache.put(key, payload)
                except OSError:
                    cache_status = "success_cache_write_error"
            self._record({**usage_record, "status": cache_status})

        successful_sources = {"model", "cache"}.intersection(batch_sources)
        fallback_sources = set(batch_sources) - {"model", "cache"}
        if not fallback_sources and batch_sources == ["cache"] * len(batch_sources):
            status = "cache_hit"
        elif not fallback_sources:
            status = "complete"
        elif successful_sources and budget_exhausted:
            status = "partial_budget"
        elif successful_sources:
            status = "partial"
        elif budget_exhausted:
            status = "budget_exhausted"
        else:
            status = "fallback"

        report = WorkflowEnrichmentReport(
            status=status,
            enrichment_sha256=_workflow_enrichment_hash(enriched, slots),
            slots=len(slots),
            primary_slots=len(primary),
            batches=len(batches),
            cache_hits=self.cache_hits - cache_before,
            calls=self.calls - calls_before,
            tokens=self.usage.delta(usage_before),
            cost_usd=self.cost_usd - cost_before,
            fallback_batches=fallback_batches,
            model_success_batches=model_success_batches,
            budget_exhausted=budget_exhausted,
        )
        self._reports.append(report)
        return enriched, report

    def manifest_summary(self) -> dict[str, Any]:
        """Return aggregate accounting for the catalog manifest."""

        statuses = {report.status for report in self._reports}
        if statuses <= {"complete", "cache_hit", "no_slots"}:
            status = "complete"
        elif "partial_budget" in statuses or (
            "budget_exhausted" in statuses and statuses - {"budget_exhausted"}
        ):
            status = "partial_budget"
        elif statuses == {"budget_exhausted"}:
            status = "budget_exhausted"
        elif statuses.intersection({"complete", "cache_hit", "partial"}):
            status = "partial"
        else:
            status = "fallback"
        return {
            "batch_size": self.config.batch_size,
            "cache_hits": self.cache_hits,
            "cache_version": ENRICHMENT_CACHE_VERSION,
            "calls": self.calls,
            "cost_usd": round(self.cost_usd, 8),
            "enabled": True,
            "max_request_usd": self.config.max_request_usd,
            "max_requests": self.config.max_requests,
            "max_slots": self.config.max_slots,
            "max_slots_per_workflow": self.config.max_slots_per_workflow,
            "max_consecutive_model_errors": self.config.max_consecutive_model_errors,
            "max_usd": self.config.max_usd,
            "model": self.config.model,
            "model_success_batches": sum(report.model_success_batches for report in self._reports),
            "known_brand_blocklist": list(self.config.known_brands),
            "prompt_version": self.config.prompt_version,
            "reserved_max_usd": round(self.reserved_usd, 8),
            "slots": self.total_slots,
            "status": status,
            "tokens": self.usage.to_dict(),
            "usage_log": "enrichment-usage.jsonl",
            "fallback_batches": sum(report.fallback_batches for report in self._reports),
        }


def plan_catalog_enrichment(
    workflows: Sequence[Mapping[str, Any]],
    config: EnrichmentConfig,
) -> dict[str, Any]:
    """Build a read-only cache/cost/request plan without making model calls."""

    cache = _DiskCache(config.cache_dir)
    total_slots = 0
    cache_hits = 0
    projected_calls = 0
    fallback_batches = 0
    reserved_usd = 0.0
    workflows_plan: list[dict[str, Any]] = []
    for workflow in workflows:
        slots = detect_enrichment_slots(workflow)
        primary = _primary_slots(slots)
        workflow_calls = 0
        workflow_hits = 0
        workflow_fallback = 0
        slot_limit_hit = (
            len(slots) > config.max_slots_per_workflow
            or total_slots + len(slots) > config.max_slots
        )
        total_slots += len(slots)
        batches = [
            primary[index : index + config.batch_size]
            for index in range(0, len(primary), config.batch_size)
        ]
        if slot_limit_hit:
            workflow_fallback = len(batches) or 1
        else:
            for batch in batches:
                prompt = _build_prompt(
                    workflow,
                    batch,
                    config.prompt_version,
                    config.known_brands,
                )
                schema = _response_schema(batch, config.max_replacement_chars)
                key = enrichment_cache_key(
                    model=config.model,
                    prompt=prompt,
                    prompt_version=config.prompt_version,
                    slots=batch,
                )
                cached = cache.get(key)
                if cached is not None:
                    try:
                        _parse_structured_replacements(
                            cached,
                            batch,
                            config.max_replacement_chars,
                            config.known_brands,
                        )
                    except EnrichmentError:
                        cached = None
                if cached is not None:
                    cache_hits += 1
                    workflow_hits += 1
                    continue

                output_tokens = _max_output_tokens(len(batch))
                request_max = estimate_request_max_usd(
                    config.model,
                    prompt,
                    output_tokens,
                    schema,
                )
                request_input_byte_upper = _request_input_byte_upper(
                    prompt,
                    schema,
                    output_tokens,
                )
                if (
                    request_input_byte_upper > config.max_prompt_bytes
                    or request_max > config.max_request_usd
                    or projected_calls >= config.max_requests
                    or reserved_usd + request_max > config.max_usd + 1e-12
                ):
                    fallback_batches += 1
                    workflow_fallback += 1
                    continue
                projected_calls += 1
                workflow_calls += 1
                reserved_usd += request_max

        workflows_plan.append(
            {
                "batches": len(batches),
                "cache_hits": workflow_hits,
                "fallback_batches": workflow_fallback,
                "id": workflow.get("id"),
                "primary_slots": len(primary),
                "projected_calls": workflow_calls,
                "slots": len(slots),
            }
        )

    if fallback_batches or any(item["fallback_batches"] for item in workflows_plan):
        status = "partial" if projected_calls or cache_hits else "fallback"
    else:
        status = "ready"
    projected_batches = sum(item["batches"] for item in workflows_plan)
    return {
        "batch_size": config.batch_size,
        "batches": projected_batches,
        "cache_hits": cache_hits,
        "dry_run": True,
        "fallback_batches": sum(item["fallback_batches"] for item in workflows_plan),
        "max_requests": config.max_requests,
        "max_slots": config.max_slots,
        "max_slots_per_workflow": config.max_slots_per_workflow,
        "max_usd": config.max_usd,
        "model": config.model,
        "projected_batches": projected_batches,
        "projected_calls": projected_calls,
        "prompt_version": config.prompt_version,
        "reserved_max_usd": round(reserved_usd, 8),
        "slots": total_slots,
        "status": status,
        "workflow_count": len(workflows),
        "workflows": workflows_plan,
    }
