"""Seeded, bounded human-like input behavior for orchestrator playback."""

from __future__ import annotations

import hashlib
import math
import random
import time
from collections.abc import Callable, Mapping
from typing import Any

BEHAVIOR_PROFILES = ("off", "normal", "careful", "deterministic")


def _stable_seed(value: Any) -> int:
    """Convert numeric or textual seed material to an unsigned 64-bit integer."""
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int):
        return value & ((1 << 64) - 1)
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value) & ((1 << 64) - 1)

    text = str(value or "workflow").strip()
    try:
        return int(text, 0) & ((1 << 64) - 1)
    except ValueError:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big")


def derive_behavior_seed(seed: Any, namespace: str) -> int:
    """Derive an independent deterministic RNG stream from a behavior seed."""
    material = f"{_stable_seed(seed)}:{namespace}".encode()
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big")


def resolve_behavior_profile(
    workflow: Mapping[str, Any],
    override: str | None = None,
) -> str:
    """Resolve an explicit profile or infer normal from workflow settings."""
    if override is not None and str(override).strip():
        profile = str(override).strip().lower()
        if profile not in BEHAVIOR_PROFILES:
            choices = ", ".join(BEHAVIOR_PROFILES)
            raise ValueError(f"Unknown behavior profile '{override}'; expected one of: {choices}")
        return profile

    settings = workflow.get("settings")
    if isinstance(settings, Mapping) and settings.get("humanize_behavior") is True:
        return "normal"
    return "off"


def resolve_behavior_seed(workflow: Mapping[str, Any], override: Any = None) -> int:
    """Prefer a CLI seed, then catalog variation seed, then workflow ID."""
    if override is not None and str(override).strip():
        return _stable_seed(override)

    catalog = workflow.get("catalog")
    if isinstance(catalog, Mapping) and catalog.get("variation_seed") is not None:
        return _stable_seed(catalog["variation_seed"])
    return _stable_seed(workflow.get("id") or workflow.get("name") or "workflow")


def is_password_action(
    workflow: Mapping[str, Any],
    action: Mapping[str, Any],
    target: str | None = None,
) -> bool:
    """Return whether a typing action targets a password-like field."""
    declared_type = str(
        action.get("element_type")
        or action.get("input_type")
        or action.get("target_type")
        or ""
    ).lower()
    if declared_type in {"password", "password_input"}:
        return True

    target_id = str(
        target
        or action.get("target_element_id")
        or action.get("element_id")
        or ""
    )
    normalized_target = target_id.lower().replace("-", "_")
    if any(marker in normalized_target for marker in ("password", "passwd", "passcode")):
        return True

    action_screen_id = action.get("screen_id") or action.get("screen")
    for screen in workflow.get("screens") or []:
        if not isinstance(screen, Mapping):
            continue
        screen_id = screen.get("id") or screen.get("screen_id")
        if action_screen_id and screen_id != action_screen_id:
            continue
        for element in screen.get("elements") or []:
            if not isinstance(element, Mapping):
                continue
            element_id = str(element.get("id") or element.get("element_id") or "")
            if element_id != target_id:
                continue
            element_type = str(
                element.get("type") or element.get("element_type") or ""
            ).lower()
            return element_type in {"password", "password_input"}
    return False


def is_date_action(
    workflow: Mapping[str, Any],
    action: Mapping[str, Any],
    target: str | None = None,
) -> bool:
    """Return whether a typing action targets a native date control."""
    declared_type = str(
        action.get("element_type")
        or action.get("input_type")
        or action.get("target_type")
        or ""
    ).lower()
    if declared_type in {"date", "date_picker"}:
        return True

    target_id = str(
        target
        or action.get("target_element_id")
        or action.get("element_id")
        or ""
    )
    action_screen_id = action.get("screen_id") or action.get("screen")
    for screen in workflow.get("screens") or []:
        if not isinstance(screen, Mapping):
            continue
        screen_id = screen.get("id") or screen.get("screen_id")
        if action_screen_id and screen_id != action_screen_id:
            continue
        for element in screen.get("elements") or []:
            if not isinstance(element, Mapping):
                continue
            element_id = str(element.get("id") or element.get("element_id") or "")
            if element_id != target_id:
                continue
            element_type = str(
                element.get("type") or element.get("element_type") or ""
            ).lower()
            return element_type in {"date", "date_picker"}
    return False


class HumanBehavior:
    """Plans reproducible mouse, keyboard, pause, and scroll behavior."""

    MAX_PRE_ACTION_SECONDS = 3.5
    MAX_HOVER_SECONDS = 0.35
    MAX_MOUSE_SECONDS = 1.25
    MAX_CHARACTER_SECONDS = 0.55
    MAX_SCROLL_PAUSE_SECONDS = 0.18
    MAX_TYPING_SLEEP_SECONDS = 12.0
    MAX_SCROLL_TICKS = 8
    MAX_TYPOS_PER_ACTION = 2

    _TUNING = {
        "normal": {
            "mouse_factor": 1.0,
            "landing_jitter": 3.0,
            "think": (0.08, 0.22),
            "reading": (0.05, 0.18),
            "reading_chance": 0.45,
            "hesitation": (0.12, 0.32),
            "hesitation_chance": 0.08,
            "hover": (0.09, 0.20),
            "default_cps": 6.0,
            "cps_bounds": (2.5, 10.0),
            "word_pause": (0.035, 0.11),
            "punctuation_pause": (0.12, 0.32),
            "typo_rate": 0.012,
            "scroll_pause": (0.035, 0.10),
        },
        "careful": {
            "mouse_factor": 1.2,
            "landing_jitter": 2.0,
            "think": (0.16, 0.38),
            "reading": (0.10, 0.28),
            "reading_chance": 0.65,
            "hesitation": (0.18, 0.42),
            "hesitation_chance": 0.12,
            "hover": (0.15, 0.28),
            "default_cps": 4.5,
            "cps_bounds": (2.0, 8.0),
            "word_pause": (0.06, 0.16),
            "punctuation_pause": (0.18, 0.40),
            "typo_rate": 0.006,
            "scroll_pause": (0.055, 0.13),
        },
        "deterministic": {
            "mouse_factor": 1.0,
            "landing_jitter": 2.0,
            "think": (0.07, 0.14),
            "reading": (0.04, 0.10),
            "reading_chance": 0.35,
            "hesitation": (0.10, 0.20),
            "hesitation_chance": 0.05,
            "hover": (0.08, 0.14),
            "default_cps": 6.0,
            "cps_bounds": (3.0, 9.0),
            "word_pause": (0.03, 0.08),
            "punctuation_pause": (0.10, 0.24),
            "typo_rate": 0.0,
            "scroll_pause": (0.03, 0.075),
        },
    }

    _TYPO_NEIGHBORS = {
        "a": "sqwz",
        "b": "vghn",
        "c": "xdfv",
        "d": "serfcx",
        "e": "wsdr",
        "f": "drtgvc",
        "g": "ftyhbv",
        "h": "gyujnb",
        "i": "ujko",
        "j": "huikmn",
        "k": "jiolm",
        "l": "kop",
        "m": "njk",
        "n": "bhjm",
        "o": "iklp",
        "p": "ol",
        "q": "wa",
        "r": "edft",
        "s": "awedxz",
        "t": "rfgy",
        "u": "yhji",
        "v": "cfgb",
        "w": "qase",
        "x": "zsdc",
        "y": "tghu",
        "z": "asx",
    }

    def __init__(
        self,
        profile: str = "off",
        *,
        seed: Any = 0,
        speed: float = 1.0,
        no_typos: bool = False,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ):
        normalized_profile = str(profile or "off").strip().lower()
        if normalized_profile not in BEHAVIOR_PROFILES:
            choices = ", ".join(BEHAVIOR_PROFILES)
            raise ValueError(
                f"Unknown behavior profile '{profile}'; expected one of: {choices}"
            )
        self.profile = normalized_profile
        self.seed = _stable_seed(seed)
        self.speed = self._safe_speed(speed)
        self.no_typos = bool(no_typos)
        self.sleep_fn = sleep_fn
        self.rng = rng or random.Random(self.seed)

    @classmethod
    def from_workflow(
        cls,
        workflow: Mapping[str, Any],
        *,
        profile: str | None = None,
        seed: Any = None,
        speed: float = 1.0,
        no_typos: bool = False,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> HumanBehavior:
        return cls(
            resolve_behavior_profile(workflow, profile),
            seed=resolve_behavior_seed(workflow, seed),
            speed=speed,
            no_typos=no_typos,
            sleep_fn=sleep_fn,
        )

    @staticmethod
    def _safe_speed(value: Any) -> float:
        try:
            speed = float(value)
        except (TypeError, ValueError):
            return 1.0
        if not math.isfinite(speed):
            return 1.0
        return min(20.0, max(0.1, speed))

    @staticmethod
    def _finite_float(value: Any, default: float) -> float:
        try:
            result = float(value)
        except (TypeError, ValueError):
            return default
        return result if math.isfinite(result) else default

    @property
    def enabled(self) -> bool:
        return self.profile != "off"

    @property
    def tuning(self) -> dict[str, Any]:
        return self._TUNING.get(self.profile, {})

    def bounded_delay(self, seconds: Any, cap: float) -> float:
        """Scale a delay by playback speed and clamp it to a hard cap."""
        value = max(0.0, self._finite_float(seconds, 0.0))
        return min(max(0.0, cap), value / self.speed)

    def normalize_delay_before(self, value: Any) -> float:
        """Normalize action delay_before; values above 10 are milliseconds."""
        delay = max(0.0, self._finite_float(value, 0.0))
        if delay > 10.0:
            delay /= 1000.0
        return min(delay, self.MAX_PRE_ACTION_SECONDS)

    def before_action_delay(
        self,
        action: Mapping[str, Any],
        *,
        retry: bool = False,
    ) -> float:
        """Return explicit plus bounded think/reading/hesitation delay."""
        if not self.enabled or retry:
            return 0.0

        explicit = self.normalize_delay_before(action.get("delay_before", 0.0))
        think_low, think_high = self.tuning["think"]
        delay = explicit + self.rng.uniform(think_low, think_high)
        action_type = str(action.get("type") or "").lower()

        if action_type not in {"wait"} and self.rng.random() < self.tuning["reading_chance"]:
            low, high = self.tuning["reading"]
            delay += self.rng.uniform(low, high)
        if action_type not in {"type", "input", "text_input"} and (
            self.rng.random() < self.tuning["hesitation_chance"]
        ):
            low, high = self.tuning["hesitation"]
            delay += self.rng.uniform(low, high)
        return self.bounded_delay(delay, self.MAX_PRE_ACTION_SECONDS)

    def hover_delay(self, *, retry: bool = False) -> float:
        """Pause visibly over a click target; retries use only the minimum."""
        if not self.enabled:
            return 0.0
        low, high = self.tuning["hover"]
        delay = low if retry else self.rng.uniform(low, high)
        return self.bounded_delay(delay, self.MAX_HOVER_SECONDS)

    def mouse_path(
        self,
        start: tuple[int, int],
        target: tuple[int, int],
        *,
        duration: float = 0.3,
        mouse_speed: Any = None,
    ) -> list[tuple[int, int, float]]:
        """Build an eased cubic path ending within bounded landing jitter."""
        if not self.enabled:
            return [
                (
                    int(target[0]),
                    int(target[1]),
                    max(0.0, self._finite_float(duration, 0.3)) / self.speed,
                )
            ]

        sx, sy = float(start[0]), float(start[1])
        tx, ty = float(target[0]), float(target[1])
        jitter = float(self.tuning["landing_jitter"])
        tx += self.rng.uniform(-jitter, jitter)
        ty += self.rng.uniform(-jitter, jitter)
        dx, dy = tx - sx, ty - sy
        distance = math.hypot(dx, dy)
        total_duration = self._mouse_duration(distance, duration, mouse_speed)
        if distance < 2.0:
            return [(round(tx), round(ty), total_duration)]

        steps = max(5, min(14, int(distance / 70.0) + 5))
        perp_x, perp_y = -dy / distance, dx / distance
        bend_max = min(72.0, max(8.0, distance * 0.16))
        bend_min = min(bend_max, max(4.0, distance * 0.045))
        bend = self.rng.uniform(bend_min, bend_max)
        if self.rng.random() < 0.5:
            bend *= -1.0
        cp1 = (sx + dx * 0.28 + perp_x * bend, sy + dy * 0.28 + perp_y * bend)
        cp2 = (sx + dx * 0.72 + perp_x * bend, sy + dy * 0.72 + perp_y * bend)
        step_duration = total_duration / steps
        path: list[tuple[int, int, float]] = []
        for index in range(1, steps + 1):
            raw_t = index / steps
            eased_t = raw_t * raw_t * (3.0 - 2.0 * raw_t)
            inverse = 1.0 - eased_t
            x = (
                inverse**3 * sx
                + 3.0 * inverse**2 * eased_t * cp1[0]
                + 3.0 * inverse * eased_t**2 * cp2[0]
                + eased_t**3 * tx
            )
            y = (
                inverse**3 * sy
                + 3.0 * inverse**2 * eased_t * cp1[1]
                + 3.0 * inverse * eased_t**2 * cp2[1]
                + eased_t**3 * ty
            )
            point = (round(x), round(y), step_duration)
            if not path or point[:2] != path[-1][:2]:
                path.append(point)
        if not path:
            path.append((round(tx), round(ty), total_duration))
        return path

    def _mouse_duration(self, distance: float, duration: Any, mouse_speed: Any) -> float:
        requested = max(0.05, self._finite_float(duration, 0.3))
        distance_duration = 0.12 + min(distance, 1600.0) / 2100.0
        action_speed = self._finite_float(mouse_speed, 1.0)
        action_speed = min(2.0, max(0.5, action_speed))
        seconds = (
            max(requested, distance_duration)
            * float(self.tuning["mouse_factor"])
            / action_speed
        )
        return self.bounded_delay(seconds, self.MAX_MOUSE_SECONDS)

    def effective_typing_cps(self, typing_speed: Any = None) -> float:
        """Interpret catalog values above 20 as WPM and clamp to human CPS."""
        default_cps = float(self.tuning.get("default_cps", 6.0))
        cps = self._finite_float(typing_speed, default_cps)
        if cps > 20.0:
            cps /= 12.0  # Conventional five-character word plus a separating space.
        low, high = self.tuning.get("cps_bounds", (2.5, 10.0))
        return min(float(high), max(float(low), cps))

    def character_delay(self, character: str, typing_speed: Any = None) -> float:
        """Return jittered cadence with extra word and punctuation pauses."""
        cps = self.effective_typing_cps(typing_speed)
        delay = (1.0 / cps) * self.rng.uniform(0.72, 1.30)
        if character.isspace():
            low, high = self.tuning["word_pause"]
            delay += self.rng.uniform(low, high)
        elif character in ".,!?;:":
            low, high = self.tuning["punctuation_pause"]
            delay += self.rng.uniform(low, high)
        return self.bounded_delay(delay, self.MAX_CHARACTER_SECONDS)

    def type_text(
        self,
        text: str,
        *,
        typing_speed: Any = None,
        password: bool = False,
        write: Callable[[str], None],
        backspace: Callable[[], None],
    ) -> dict[str, float | int]:
        """Type characters with bounded cadence and immediately corrected typos."""
        value = str(text)
        if not self.enabled:
            write(value)
            return {"characters": len(value), "typos": 0, "slept": 0.0}

        slept = 0.0
        typos = 0
        index = 0
        while index < len(value):
            character = value[index]
            typo = None
            if self._should_typo(character, typos=typos, password=password):
                typo = self._typo_character(character)
            if typo is not None:
                write(typo)
                correction_pause = self.bounded_delay(
                    self.rng.uniform(0.055, 0.13),
                    self.MAX_CHARACTER_SECONDS,
                )
                if slept + correction_pause <= self.MAX_TYPING_SLEEP_SECONDS:
                    self.sleep_fn(correction_pause)
                    slept += correction_pause
                backspace()
                typos += 1

            write(character)
            delay = self.character_delay(character, typing_speed)
            if slept + delay > self.MAX_TYPING_SLEEP_SECONDS:
                if index + 1 < len(value):
                    write(value[index + 1 :])
                break
            self.sleep_fn(delay)
            slept += delay
            index += 1
        return {"characters": len(value), "typos": typos, "slept": slept}

    def _should_typo(self, character: str, *, typos: int, password: bool) -> bool:
        if (
            self.profile not in {"normal", "careful"}
            or self.no_typos
            or password
            or typos >= self.MAX_TYPOS_PER_ACTION
            or character.lower() not in self._TYPO_NEIGHBORS
        ):
            return False
        return self.rng.random() < float(self.tuning["typo_rate"])

    def _typo_character(self, character: str) -> str | None:
        candidates = self._TYPO_NEIGHBORS.get(character.lower())
        if not candidates:
            return None
        typo = self.rng.choice(candidates)
        return typo.upper() if character.isupper() else typo

    def normalize_scroll_amount(self, action: Mapping[str, Any]) -> int:
        """Convert pixel-like workflow deltas to bounded pyautogui wheel ticks."""
        raw = action.get("value", action.get("amount", action.get("delta", 0)))
        direction = str(action.get("direction") or "").lower()
        if isinstance(raw, str) and raw.lower() in {"up", "down"}:
            direction = raw.lower()
            raw = 3
        amount = self._finite_float(raw, 0.0)
        if abs(amount) > 20.0:
            amount /= 100.0
        ticks = int(round(amount))
        if ticks == 0:
            ticks = 3
        if direction == "down":
            ticks = -abs(ticks)
        elif direction == "up":
            ticks = abs(ticks)
        return max(-self.MAX_SCROLL_TICKS, min(self.MAX_SCROLL_TICKS, ticks))

    def scroll_plan(self, ticks: int) -> list[tuple[int, float]]:
        """Split a wheel action into small bounded chunks with brief pauses."""
        bounded = max(-self.MAX_SCROLL_TICKS, min(self.MAX_SCROLL_TICKS, int(ticks)))
        if bounded == 0:
            return []
        if not self.enabled:
            return [(bounded, 0.0)]

        sign = 1 if bounded > 0 else -1
        remaining = abs(bounded)
        plan: list[tuple[int, float]] = []
        while remaining:
            chunk = min(remaining, self.rng.choice((1, 1, 2)))
            remaining -= chunk
            low, high = self.tuning["scroll_pause"]
            pause = 0.0 if remaining == 0 else self.bounded_delay(
                self.rng.uniform(low, high),
                self.MAX_SCROLL_PAUSE_SECONDS,
            )
            plan.append((sign * chunk, pause))
        return plan
