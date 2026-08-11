"""Tests for seeded human-like orchestrator playback."""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

import pytest

from analyzer.generator import PythonAppGenerator
from analyzer.orchestrator import main as orchestrator_main
from analyzer.orchestrator import os_controller as os_controller_module
from analyzer.orchestrator.bundler import MODULE_ORDER, bundle
from analyzer.orchestrator.distraction_agent import DistractionAgent
from analyzer.orchestrator.human_behavior import (
    BEHAVIOR_PROFILES,
    HumanBehavior,
    is_password_action,
    resolve_behavior_profile,
    resolve_behavior_seed,
)


class MidpointRandom:
    """Predictable RNG that forces typo probability checks to pass."""

    def random(self) -> float:
        return 0.0

    def uniform(self, low: float, high: float) -> float:
        return (low + high) / 2.0

    def choice(self, values):
        return values[0]


class TextBuffer:
    def __init__(self):
        self.characters: list[str] = []
        self.backspaces = 0

    def write(self, value: str) -> None:
        self.characters.extend(value)

    def backspace(self) -> None:
        self.backspaces += 1
        if self.characters:
            self.characters.pop()

    @property
    def value(self) -> str:
        return "".join(self.characters)


class FakeKeyboard:
    def __init__(self):
        self.pressed: list[str] = []
        self.released: list[str] = []

    def press(self, key) -> None:
        self.pressed.append(key)

    def release(self, key) -> None:
        self.released.append(key)


class FakeKey:
    tab = "tab"
    enter = "enter"
    esc = "escape"
    backspace = "backspace"
    delete = "delete"
    home = "home"
    end = "end"
    down = "down"
    up = "up"
    page_down = "page_down"
    page_up = "page_up"


class FakePyAutoGUI:
    def __init__(self):
        self.FAILSAFE = True
        self.PAUSE = 0.0
        self.moves: list[tuple[int, int, float]] = []
        self.typed: list[tuple[str, float]] = []
        self.writes: list[str] = []
        self.scrolls: list[int] = []
        self.clicks: list[tuple[object, object]] = []
        self.hotkeys: list[tuple] = []
        self._position = (10, 10)

    def size(self):
        return (1920, 1080)

    def position(self):
        return self._position

    def moveTo(self, x, y, duration=0.0, _pause=True):  # noqa: N802
        self.moves.append((x, y, duration))
        self._position = (x, y)

    def typewrite(self, value, interval=0.0, _pause=True):
        self.typed.append((value, interval))

    def write(self, value, _pause=True):
        self.writes.append(value)

    def scroll(self, amount, _pause=True):
        self.scrolls.append(amount)

    def click(self, x=None, y=None):
        self.clicks.append((x, y))

    def hotkey(self, *args, _pause=True):
        self.hotkeys.append(args)

    def mouseDown(self):  # noqa: N802
        return None

    def mouseUp(self):  # noqa: N802
        return None


def _install_fake_os(monkeypatch: pytest.MonkeyPatch) -> FakePyAutoGUI:
    fake = FakePyAutoGUI()
    monkeypatch.setattr(os_controller_module, "pyautogui", fake, raising=False)
    monkeypatch.setattr(
        os_controller_module,
        "KeyboardController",
        FakeKeyboard,
        raising=False,
    )
    monkeypatch.setattr(os_controller_module, "Key", FakeKey, raising=False)
    return fake


def test_profile_and_seed_resolution_prefers_explicit_then_catalog() -> None:
    workflow = {
        "id": "workflow-alpha",
        "settings": {"humanize_behavior": True},
        "catalog": {"variation_seed": 18_446_744_073_709_551_557},
    }

    assert resolve_behavior_profile(workflow) == "normal"
    assert resolve_behavior_profile(workflow, "careful") == "careful"
    assert resolve_behavior_profile(workflow, "off") == "off"
    assert resolve_behavior_seed(workflow) == 18_446_744_073_709_551_557
    assert resolve_behavior_seed(workflow, "123") == 123
    assert resolve_behavior_seed({"id": "workflow-alpha"}) == resolve_behavior_seed(
        {"id": "workflow-alpha"}
    )


def test_invalid_profile_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown behavior profile"):
        resolve_behavior_profile({}, "fast-and-loose")


def test_seed_reproduces_curved_mouse_path_and_delays() -> None:
    first = HumanBehavior("normal", seed=9123)
    second = HumanBehavior("normal", seed=9123)
    action = {"type": "click", "delay_before": 450}

    first_delay = first.before_action_delay(action)
    second_delay = second.before_action_delay(action)
    first_path = first.mouse_path((0, 0), (500, 0), mouse_speed=1.1)
    second_path = second.mouse_path((0, 0), (500, 0), mouse_speed=1.1)

    assert first_delay == second_delay
    assert first_path == second_path
    assert len(first_path) >= 5
    assert any(abs(y) > 1 for _, y, _ in first_path[:-1])
    assert abs(first_path[-1][0] - 500) <= 3
    assert abs(first_path[-1][1]) <= 3
    assert sum(step[2] for step in first_path) <= HumanBehavior.MAX_MOUSE_SECONDS


def test_per_action_mouse_speed_changes_bounded_duration() -> None:
    slow = HumanBehavior("deterministic", seed=77)
    fast = HumanBehavior("deterministic", seed=77)

    slow_duration = sum(
        step[2] for step in slow.mouse_path((0, 0), (800, 300), mouse_speed=0.5)
    )
    fast_duration = sum(
        step[2] for step in fast.mouse_path((0, 0), (800, 300), mouse_speed=2.0)
    )

    assert fast_duration < slow_duration
    assert slow_duration <= HumanBehavior.MAX_MOUSE_SECONDS


def test_delay_before_normalization_scaling_caps_and_retry_skip() -> None:
    behavior = HumanBehavior("careful", seed=1, speed=0.01)

    assert behavior.normalize_delay_before(500) == 0.5
    assert behavior.normalize_delay_before(11) == 0.011
    assert behavior.normalize_delay_before(10) == HumanBehavior.MAX_PRE_ACTION_SECONDS
    assert behavior.before_action_delay(
        {"type": "click", "delay_before": 999_999}
    ) <= HumanBehavior.MAX_PRE_ACTION_SECONDS
    assert behavior.before_action_delay(
        {"type": "click", "delay_before": 999_999},
        retry=True,
    ) == 0.0
    assert 0.0 < behavior.hover_delay(retry=True) <= HumanBehavior.MAX_HOVER_SECONDS


def test_punctuation_and_word_boundaries_add_typing_pauses() -> None:
    letter = HumanBehavior("deterministic", seed=44).character_delay("a", 60)
    punctuation = HumanBehavior("deterministic", seed=44).character_delay(".", 60)
    word_boundary = HumanBehavior("deterministic", seed=44).character_delay(" ", 60)

    assert punctuation > letter
    assert word_boundary > letter
    assert punctuation <= HumanBehavior.MAX_CHARACTER_SECONDS
    assert word_boundary <= HumanBehavior.MAX_CHARACTER_SECONDS


def test_catalog_typing_speed_is_converted_and_clamped_to_human_range() -> None:
    behavior = HumanBehavior("normal", seed=3)

    assert behavior.effective_typing_cps(60) == 5.0
    assert behavior.effective_typing_cps(10_000) == 10.0
    assert behavior.effective_typing_cps(0.001) == 2.5


def test_corrected_typo_preserves_exact_final_text() -> None:
    sleeps: list[float] = []
    buffer = TextBuffer()
    behavior = HumanBehavior(
        "normal",
        seed=5,
        sleep_fn=sleeps.append,
        rng=MidpointRandom(),
    )

    summary = behavior.type_text(
        "human text.",
        typing_speed=55,
        write=buffer.write,
        backspace=buffer.backspace,
    )

    assert buffer.value == "human text."
    assert buffer.backspaces == HumanBehavior.MAX_TYPOS_PER_ACTION
    assert summary["typos"] == HumanBehavior.MAX_TYPOS_PER_ACTION
    assert sum(sleeps) <= HumanBehavior.MAX_TYPING_SLEEP_SECONDS


@pytest.mark.parametrize(
    ("profile", "password", "no_typos"),
    [
        ("normal", True, False),
        ("normal", False, True),
        ("deterministic", False, False),
    ],
)
def test_password_override_and_deterministic_profile_never_typo(
    profile: str,
    password: bool,
    no_typos: bool,
) -> None:
    buffer = TextBuffer()
    behavior = HumanBehavior(
        profile,
        seed=9,
        no_typos=no_typos,
        sleep_fn=lambda _: None,
        rng=MidpointRandom(),
    )

    behavior.type_text(
        "Secret-123",
        password=password,
        write=buffer.write,
        backspace=buffer.backspace,
    )

    assert buffer.value == "Secret-123"
    assert buffer.backspaces == 0


def test_typing_sleep_budget_batches_remainder_without_losing_text() -> None:
    sleeps: list[float] = []
    buffer = TextBuffer()
    text = "a" * 500
    behavior = HumanBehavior(
        "careful",
        seed=2,
        speed=0.1,
        no_typos=True,
        sleep_fn=sleeps.append,
    )

    behavior.type_text(
        text,
        typing_speed=2,
        write=buffer.write,
        backspace=buffer.backspace,
    )

    assert buffer.value == text
    assert sum(sleeps) <= HumanBehavior.MAX_TYPING_SLEEP_SECONDS


def test_password_detection_uses_workflow_element_metadata() -> None:
    workflow = {
        "screens": [
            {
                "id": "login",
                "elements": [
                    {"id": "credential", "type": "password"},
                    {"id": "username", "type": "text"},
                ],
            }
        ]
    }

    assert is_password_action(workflow, {"element_id": "credential"})
    assert not is_password_action(workflow, {"element_id": "username"})
    assert is_password_action({}, {"element_id": "new-password-field"})


def test_password_detection_scopes_duplicate_ids_to_action_screen() -> None:
    workflow = {
        "screens": [
            {
                "id": "login",
                "elements": [{"id": "credential", "type": "password"}],
            },
            {
                "id": "profile",
                "elements": [{"id": "credential", "type": "text"}],
            },
        ]
    }

    assert is_password_action(
        workflow,
        {"screen_id": "login", "element_id": "credential"},
    )
    assert not is_password_action(
        workflow,
        {"screen_id": "profile", "element_id": "credential"},
    )


def test_profile_off_preserves_single_move_and_type_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_os(monkeypatch)
    behavior = HumanBehavior("off", seed=1, speed=2.0)
    controller = os_controller_module.OSController(2.0, behavior)

    controller.move_to(100, 200, duration=0.4, mouse_speed=0.5)
    controller.type_text("legacy", interval=0.05, typing_speed=65)
    controller.scroll(-3)

    assert fake.moves == [(100, 200, 0.2)]
    assert fake.typed == [("legacy", 0.025)]
    assert fake.writes == []
    assert fake.scrolls == [-3]


def test_os_controller_clear_field_uses_platform_select_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_os(monkeypatch)
    sleeps: list[float] = []
    behavior = HumanBehavior("off", seed=1, sleep_fn=sleeps.append)
    controller = os_controller_module.OSController(1.0, behavior)

    controller.clear_field()

    assert len(fake.hotkeys) == 1
    assert fake.hotkeys[0][0] in {"ctrl", "command"}
    assert fake.hotkeys[0][1] == "a"
    assert controller.keyboard.pressed == ["backspace"]
    assert sleeps == [pytest.approx(0.05)]


def test_os_controller_page_scroll_and_scroll_raw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_os(monkeypatch)
    behavior = HumanBehavior("deterministic", seed=3, sleep_fn=lambda _: None)
    controller = os_controller_module.OSController(1.0, behavior)

    controller.page_scroll("down")
    controller.page_scroll("up")
    controller.scroll_raw(-20)

    assert controller.keyboard.pressed == ["page_down", "page_up"]
    assert fake.scrolls == [-20]


def test_humanized_os_controller_executes_curved_scroll_and_typing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_os(monkeypatch)
    sleeps: list[float] = []
    behavior = HumanBehavior(
        "deterministic",
        seed=22,
        sleep_fn=sleeps.append,
    )
    controller = os_controller_module.OSController(1.0, behavior)

    controller.move_to(500, 300, duration=0.3, mouse_speed=1.3)
    controller.type_text("Hi.", typing_speed=45)
    controller.scroll(behavior.normalize_scroll_amount({"value": -300}))

    assert len(fake.moves) >= 5
    assert "".join(fake.writes) == "Hi."
    assert sum(fake.scrolls) == -3
    assert all(abs(amount) <= 2 for amount in fake.scrolls)
    assert all(delay <= HumanBehavior.MAX_CHARACTER_SECONDS for delay in sleeps)


def test_distraction_agent_uses_its_seeded_rng_stream() -> None:
    first = DistractionAgent(object(), frequency=0.4, seed=1234)
    second = DistractionAgent(object(), frequency=0.4, seed=1234)

    first_sequence = [
        first.should_distract(),
        first.get_next_distraction(),
        first.should_distract(),
    ]
    second_sequence = [
        second.should_distract(),
        second.get_next_distraction(),
        second.should_distract(),
    ]

    assert first_sequence == second_sequence


def test_cli_accepts_behavior_profile_seed_and_no_typos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(orchestrator_main, "argparse", argparse, raising=False)
    monkeypatch.setattr(
        orchestrator_main,
        "BEHAVIOR_PROFILES",
        BEHAVIOR_PROFILES,
        raising=False,
    )

    args = orchestrator_main.build_parser().parse_args(
        [
            "--workflow",
            "workflow.json",
            "--behavior-profile",
            "careful",
            "--behavior-seed",
            "18446744073709551557",
            "--no-typos",
        ]
    )

    assert args.behavior_profile == "careful"
    assert args.behavior_seed == "18446744073709551557"
    assert args.no_typos is True


def test_bundle_includes_behavior_before_controller(tmp_path: Path) -> None:
    output = tmp_path / "orchestrator_bundle.py"
    bundle(output)
    source = output.read_text(encoding="utf-8")

    assert "human_behavior.py" in MODULE_ORDER
    assert source.index("class HumanBehavior:") < source.index("class OSController:")
    assert "--behavior-profile" in source
    assert "--behavior-seed" in source
    assert "--no-typos" in source


def test_generated_app_forwards_behavior_flags_and_bundles_policy(
    tmp_path: Path,
) -> None:
    workflow = {
        "id": "generated-human-smoke",
        "name": "Generated Human Smoke",
        "settings": {"humanize_behavior": True},
        "catalog": {"variation_seed": 1234567890123456789},
        "start_screen_id": "form",
        "screens": [
            {
                "id": "form",
                "name": "Form",
                "elements": [
                    {"id": "name", "type": "text", "label": "Name"},
                    {"id": "save", "type": "button", "label": "Save"},
                ],
            }
        ],
        "actions": [
            {
                "id": "type-name",
                "type": "type",
                "screen_id": "form",
                "element_id": "name",
                "value": "Ada Lovelace",
                "typing_speed": 55,
            }
        ],
    }
    output = tmp_path / "generated-app"

    PythonAppGenerator(workflow, output).generate()

    main_js_path = output / "src/main/index.js"
    main_js = main_js_path.read_text(encoding="utf-8")
    orchestrator = (
        output / "orchestrator/orchestrator_bundle.py"
    ).read_text(encoding="utf-8")
    assert "behaviorProfileArg = getArgValue('--behavior-profile')" in main_js
    assert "behaviorSeed: getArgValue('--behavior-seed')" in main_js
    assert "noTypos: hasArg('--no-typos')" in main_js
    assert "args.push('--behavior-profile', behaviorProfile)" in main_js
    assert "args.push('--behavior-seed', behaviorSeed)" in main_js
    assert "args.push('--no-typos')" in main_js
    assert "PYTHONUTF8: '1'" in main_js
    assert "PYTHONIOENCODING: 'utf-8'" in main_js
    assert "class HumanBehavior:" in orchestrator
    assert "resolve_behavior_profile(workflow, args.behavior_profile)" in orchestrator

    node = shutil.which("node")
    if node is not None:
        result = subprocess.run(
            [node, "--check", str(main_js_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
