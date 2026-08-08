"""Integrated contracts for native select playback and content scrolling."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

from analyzer.orchestrator.bundler import bundle


@pytest.fixture
def bundled_orchestrator(tmp_path: Path):
    output = tmp_path / "orchestrator_bundle.py"
    bundle(output)
    module_name = "_test_orchestrator_bundle"
    spec = importlib.util.spec_from_file_location(module_name, output)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    try:
        yield module
    finally:
        sys.modules.pop(module_name, None)


def _sampling_verifier(bundled_orchestrator, sample_rate: float):
    verifier = bundled_orchestrator.VLMVerifier.__new__(bundled_orchestrator.VLMVerifier)
    verifier.sample_rate = sample_rate
    verifier._sample_accumulator = 1.0 - sample_rate
    return verifier


@pytest.mark.parametrize(
    ("sample_rate", "expected"),
    [
        (0.0, [False, False, False, False]),
        (1.0, [True, True, True, True]),
        (0.75, [True, False, True, True]),
        (0.4, [True, False, False, True, False]),
    ],
)
def test_vlm_sampling_has_exact_short_run_rates(
    bundled_orchestrator,
    sample_rate: float,
    expected: list[bool],
) -> None:
    verifier = _sampling_verifier(bundled_orchestrator, sample_rate)

    assert [verifier._should_sample() for _ in expected] == expected


@pytest.mark.parametrize(("sample_rate", "expected"), [(0.75, 7_500), (0.4, 4_000)])
def test_vlm_sampling_matches_configured_rate_over_time(
    bundled_orchestrator,
    sample_rate: float,
    expected: int,
) -> None:
    verifier = _sampling_verifier(bundled_orchestrator, sample_rate)

    sampled = sum(verifier._should_sample() for _ in range(10_000))

    assert sampled == expected


def test_vlm_usage_cost_includes_thought_tokens(
    bundled_orchestrator,
    tmp_path: Path,
) -> None:
    usage_path = tmp_path / "usage.jsonl"
    verifier = _sampling_verifier(bundled_orchestrator, 1.0)
    verifier.provider = "gemini"
    verifier.model = "gemini-3.5-flash-lite"
    verifier.usage_path = str(usage_path)

    verifier._record_usage(
        purpose="verify",
        status="success",
        usage={
            "promptTokenCount": 100,
            "candidatesTokenCount": 20,
            "thoughtsTokenCount": 5,
            "totalTokenCount": 125,
        },
    )

    record = json.loads(usage_path.read_text(encoding="utf-8"))
    expected_cost = (100 * 0.30 + 25 * 2.50) / 1_000_000
    assert record["thought_tokens"] == 5
    assert record["estimated_cost_usd"] == pytest.approx(expected_cost)


def _select_workflow() -> dict:
    return {
        "screens": [
            {
                "id": "first",
                "elements": [
                    {
                        "id": "status",
                        "type": "dropdown",
                        "options": ["First only"],
                    }
                ],
            },
            {
                "id": "second",
                "name": "Second",
                "elements": [
                    {
                        "id": "status",
                        "type": "dropdown",
                        "options": ["Pending", "Approved"],
                    }
                ],
            },
        ],
        "actions": [
            {
                "type": "select",
                "screen_id": "second",
                "element_id": "status",
                "value": "Approved",
            }
        ],
    }


def _scroll_workflow() -> dict:
    return {
        "screens": [{"id": "page", "name": "Page", "elements": []}],
        "actions": [
            {
                "type": "scroll",
                "screen_id": "page",
                "direction": "down",
                "value": -300,
            }
        ],
    }


def test_select_contract_scopes_options_to_action_screen(
    bundled_orchestrator,
) -> None:
    workflow = _select_workflow()
    action = workflow["actions"][0]

    assert bundled_orchestrator._select_action_details(
        workflow,
        action,
        "status",
    ) == ("Approved", 1, None)

    invalid = {**action, "value": "First only"}
    _, option_index, error = bundled_orchestrator._select_action_details(
        workflow,
        invalid,
        "status",
    )
    assert option_index is None
    assert "absent from target options" in error


@pytest.mark.parametrize("class_name", ["SimplePlayer", "VerifiedOrchestrator"])
def test_players_use_native_index_and_capture_exact_ground_truth(
    bundled_orchestrator,
    class_name: str,
) -> None:
    class FakeOS:
        def __init__(self) -> None:
            self.clicks = 0
            self.option_indexes: list[int] = []
            self.keys: list[str] = []

        def click(self) -> None:
            self.clicks += 1

        def select_option(self, option_index: int) -> None:
            self.option_indexes.append(option_index)

        def press_key(self, key: str) -> None:
            self.keys.append(key)

    async def no_sleep(_: float) -> None:
        return None

    async def ground_truth() -> dict:
        return {"elements": [{"id": "status", "type": "select", "value": "Approved"}]}

    player_class = getattr(bundled_orchestrator, class_name)
    player = player_class.__new__(player_class)
    player.os = FakeOS()
    player.get_screen_text = ground_truth
    bundled_orchestrator.asyncio = types.SimpleNamespace(sleep=no_sleep)

    _, captured, success = asyncio.run(player._select_and_capture("status", "Approved", 1))

    assert success is True
    assert captured["elements"][0]["value"] == "Approved"
    assert player.os.clicks == 1
    assert player.os.option_indexes == [1]
    assert player.os.keys == ["tab"]


def test_native_select_navigation_accounts_for_placeholder(
    bundled_orchestrator,
) -> None:
    controller = bundled_orchestrator.OSController.__new__(bundled_orchestrator.OSController)
    keys: list[str] = []
    controller.press_key = keys.append

    controller.select_option(1)

    assert keys == ["home", "down", "down", "enter"]


def test_simple_player_logs_failed_select_when_ground_truth_mismatches(
    bundled_orchestrator,
) -> None:
    workflow = _select_workflow()
    workflow["screens"] = [workflow["screens"][1]]
    player_class = bundled_orchestrator.SimplePlayer
    player = player_class.__new__(player_class)
    player.workflow = workflow
    player.distractor = None
    player.session_log = []
    player.window_offset = (0, 0)
    player.title_bar_height = 28
    player.screen_width = 1920
    player.screen_height = 1080
    player.screenshots_dir = ""

    class FakeOS:
        @staticmethod
        def check_bounds(_x: int, _y: int) -> str:
            return "inside"

    player.os = FakeOS()
    element = {
        "x": 300,
        "y": 100,
        "width": 200,
        "height": 40,
        "centerX": 400,
        "centerY": 120,
        "visible": True,
    }

    async def get_elements() -> dict:
        return {"screen": "second", "elements": {"status": element}}

    async def get_screen_text() -> dict:
        return {"elements": [{"id": "status", "value": "Pending"}]}

    async def ensure_visible(_target: str, elements: dict) -> dict:
        return elements

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def mismatched_select(*_args) -> tuple[str, dict, bool]:
        return "now", await get_screen_text(), False

    player.get_elements = get_elements
    player.get_screen_text = get_screen_text
    player.ensure_element_visible = ensure_visible
    player._before_action = no_action
    player._move_for_action = no_action
    player._select_and_capture = mismatched_select
    player._save_session_log = lambda: None
    bundled_orchestrator._capture_screenshot = lambda *_args: (None, None)

    asyncio.run(player.play())

    action_events = [event for event in player.session_log if event["event"] == "action"]
    assert len(action_events) == 1
    assert action_events[0]["action_type"] == "select"
    assert action_events[0]["value"] == "Approved"
    assert action_events[0]["success"] is False


def test_verified_player_retries_and_fails_unconfirmed_select(
    bundled_orchestrator,
) -> None:
    workflow = _select_workflow()
    player_class = bundled_orchestrator.VerifiedOrchestrator
    player = player_class.__new__(player_class)
    player.workflow = workflow
    player.max_retries = 1
    player.stats = {
        "total": 0,
        "success": 0,
        "failed": 0,
        "retried": 0,
        "distractions": 0,
    }
    player.window_offset = (0, 0)
    player.title_bar_height = 28

    class FakeOS:
        @staticmethod
        def check_bounds(_x: int, _y: int) -> str:
            return "inside"

    player.os = FakeOS()
    element = {"centerX": 400, "centerY": 120}
    select_calls = 0

    async def ensure_visible(_target: str, elements: dict) -> dict:
        return elements

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def get_screen_text() -> dict:
        return {"elements": [{"id": "status", "value": "Pending"}]}

    async def mismatched_select(*_args) -> tuple[str, dict, bool]:
        nonlocal select_calls
        select_calls += 1
        return "now", await get_screen_text(), False

    player.ensure_element_visible = ensure_visible
    player._before_action = no_action
    player._move_for_action = no_action
    player.get_screen_text = get_screen_text
    player._select_and_capture = mismatched_select

    success, events = asyncio.run(
        player.execute_verified(
            workflow["actions"][0],
            {"status": element},
        )
    )

    assert success is False
    assert select_calls == 2
    assert events[0]["ground_truth_text"]["elements"][0]["value"] == "Pending"
    assert player.stats["success"] == 0
    assert player.stats["retried"] == 1
    assert player.stats["failed"] == 1


@pytest.mark.parametrize("class_name", ["SimplePlayer", "VerifiedOrchestrator"])
def test_players_anchor_scroll_inside_content_not_sidebar(
    bundled_orchestrator,
    class_name: str,
) -> None:
    class FakeOS:
        def __init__(self) -> None:
            self.clicks: list[tuple[int, int]] = []

        def click(self, x: int, y: int) -> None:
            self.clicks.append((x, y))

    async def no_sleep(_: float) -> None:
        return None

    player_class = getattr(bundled_orchestrator, class_name)
    player = player_class.__new__(player_class)
    player.window_offset = (100, 50)
    player.title_bar_height = 28
    player.viewport_width = 1200
    player.control_panel_top = 700
    player.content_bounds = {
        "x": 280,
        "y": 100,
        "width": 900,
        "height": 600,
    }
    player.os = FakeOS()
    bundled_orchestrator.asyncio = types.SimpleNamespace(sleep=no_sleep)

    asyncio.run(player._defocus())

    assert player.os.clicks == [(392, 190)]
    assert player.os.clicks[0][0] > 100 + 280


@pytest.mark.parametrize("class_name", ["SimplePlayer", "VerifiedOrchestrator"])
@pytest.mark.parametrize("has_content_bounds", [True, False])
def test_explicit_scroll_anchors_in_content_or_fails_without_bounds(
    bundled_orchestrator,
    class_name: str,
    has_content_bounds: bool,
) -> None:
    class FakeBehavior:
        @staticmethod
        def normalize_scroll_amount(_action: dict) -> int:
            return -3

        @staticmethod
        def scale_delay(_delay: float) -> float:
            return 0.0

        @staticmethod
        def bounded_delay(_delay: float, _cap: float) -> float:
            return 0.0

    class FakeOS:
        def __init__(self) -> None:
            self.cursor = (105, 250)
            self.events: list[tuple] = []

        def click(self, x: int, y: int) -> None:
            self.cursor = (x, y)
            self.events.append(("click", self.cursor))

        def scroll(self, ticks: int) -> None:
            self.events.append(("scroll", ticks, self.cursor))

    async def no_sleep(_: float) -> None:
        return None

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def get_screen_text() -> dict:
        return {"screen": "page", "lines": ["Page"], "elements": []}

    workflow = _scroll_workflow()
    player_class = getattr(bundled_orchestrator, class_name)
    player = player_class.__new__(player_class)
    player.workflow = workflow
    player.window_offset = (100, 50)
    player.title_bar_height = 28
    player.viewport_width = 1200
    player.control_panel_top = 700
    player.content_bounds = (
        {"x": 280, "y": 100, "width": 900, "height": 600}
        if has_content_bounds
        else None
    )
    player.os = FakeOS()
    player.behavior = FakeBehavior()
    player.get_screen_text = get_screen_text
    player._before_action = no_action
    bundled_orchestrator.asyncio = types.SimpleNamespace(sleep=no_sleep)

    if class_name == "SimplePlayer":
        player.distractor = None
        player.session_log = []
        player.screen_width = 1920
        player.screen_height = 1080
        player.screenshots_dir = ""

        async def get_elements() -> dict:
            return {"screen": "page", "elements": {}}

        player.get_elements = get_elements
        player._save_session_log = lambda: None
        bundled_orchestrator._capture_screenshot = lambda *_args: (None, None)
        bundled_orchestrator.check_pause = no_action
        asyncio.run(player.play())
        action_event = next(
            event for event in player.session_log if event["event"] == "action"
        )
        success = action_event["success"]
        captured = action_event["ground_truth_text"]
    else:
        player.max_retries = 0
        player.stats = {
            "total": 0,
            "success": 0,
            "failed": 0,
            "retried": 0,
            "distractions": 0,
        }
        success, events = asyncio.run(
            player.execute_verified(workflow["actions"][0], {})
        )
        captured = events[0]["ground_truth_text"]

    assert captured["screen"] == "page"
    if has_content_bounds:
        assert success is True
        assert player.os.events == [
            ("click", (392, 190)),
            ("scroll", -3, (392, 190)),
        ]
    else:
        assert success is False
        assert player.os.events == []
