"""Integrated contracts for native select playback and content scrolling."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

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


def test_screen_capture_falls_back_to_bounded_renderer_png(
    bundled_orchestrator,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload_buffer = io.BytesIO()
    Image.new("RGB", (800, 600), color=(18, 52, 86)).save(
        payload_buffer,
        format="PNG",
    )
    payload = payload_buffer.getvalue()

    class FakeResponse:
        status = 200
        headers = types.SimpleNamespace(get_content_type=lambda: "image/png")

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def read(self, limit: int) -> bytes:
            assert limit == bundled_orchestrator.MAX_SCREENSHOT_BYTES + 1
            return payload

    monkeypatch.setattr(
        bundled_orchestrator.pyautogui,
        "screenshot",
        lambda: (_ for _ in ()).throw(RuntimeError("unavailable")),
    )
    monkeypatch.setattr(
        bundled_orchestrator.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(),
    )

    saved_path, image = bundled_orchestrator._capture_screenshot(
        str(tmp_path),
        "../unsafe screen",
        "http://127.0.0.1:9876",
    )

    assert saved_path is not None
    assert Path(saved_path).parent == tmp_path
    assert "unsafe_screen" in Path(saved_path).name
    assert image is not None and image.size == (800, 600)
    with Image.open(saved_path) as saved:
        assert saved.size == (800, 600)


@pytest.mark.parametrize(
    ("environment_value", "expected"),
    [
        (None, 0.10),
        ("0", 0.0),
        ("0.25", 0.25),
        ("1", 1.0),
    ],
)
def test_vlm_sample_rate_environment_default_and_overrides(
    bundled_orchestrator,
    monkeypatch: pytest.MonkeyPatch,
    environment_value: str | None,
    expected: float,
) -> None:
    monkeypatch.setattr(
        bundled_orchestrator.httpx,
        "AsyncClient",
        lambda **_kwargs: object(),
    )
    if environment_value is None:
        monkeypatch.delenv("SYNTH_VLM_SAMPLE_RATE", raising=False)
    else:
        monkeypatch.setenv("SYNTH_VLM_SAMPLE_RATE", environment_value)

    verifier = bundled_orchestrator.VLMVerifier()

    assert verifier.sample_rate == pytest.approx(expected)


@pytest.mark.parametrize(
    "environment_value",
    ["invalid", "nan", "inf", "-inf", "-0.01", "1.01"],
)
def test_vlm_sample_rate_environment_rejects_invalid_values(
    bundled_orchestrator,
    monkeypatch: pytest.MonkeyPatch,
    environment_value: str,
) -> None:
    monkeypatch.setattr(
        bundled_orchestrator.httpx,
        "AsyncClient",
        lambda **_kwargs: object(),
    )
    monkeypatch.setenv("SYNTH_VLM_SAMPLE_RATE", environment_value)

    with pytest.raises(ValueError, match="finite number between 0.0 and 1.0"):
        bundled_orchestrator.VLMVerifier()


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


def test_gemini_verifier_rejects_unpriced_model_before_creating_client(
    bundled_orchestrator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_created = False

    def unexpected_client(**_kwargs):
        nonlocal client_created
        client_created = True
        return object()

    monkeypatch.setattr(bundled_orchestrator.httpx, "AsyncClient", unexpected_client)
    monkeypatch.setenv("SYNTH_GEMINI_MODEL", "gemini-unpriced-preview")

    with pytest.raises(ValueError, match="not present in the verification price card"):
        bundled_orchestrator.VLMVerifier(provider="gemini")

    assert client_created is False


def test_local_verifier_allows_unpriced_gemini_environment_model(
    bundled_orchestrator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        bundled_orchestrator.httpx,
        "AsyncClient",
        lambda **_kwargs: object(),
    )
    monkeypatch.setenv("SYNTH_GEMINI_MODEL", "local-mode-model")

    verifier = bundled_orchestrator.VLMVerifier(provider="local")

    assert verifier.model == "local-mode-model"


def test_gemini_usage_record_rejects_unpriced_model_instead_of_zero_cost(
    bundled_orchestrator,
    tmp_path: Path,
) -> None:
    usage_path = tmp_path / "usage.jsonl"
    verifier = _sampling_verifier(bundled_orchestrator, 1.0)
    verifier.provider = "gemini"
    verifier.model = "gemini-unpriced-preview"
    verifier.usage_path = str(usage_path)

    with pytest.raises(ValueError, match="not present in the verification price card"):
        verifier._record_usage(
            purpose="verify",
            status="success",
            usage={"promptTokenCount": 1, "candidatesTokenCount": 1},
        )

    assert not usage_path.exists()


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
                "id": "select-status",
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


def test_clear_field_selects_all_then_deletes(bundled_orchestrator) -> None:
    hotkeys: list[tuple] = []
    keys: list[str] = []
    sleeps: list[float] = []

    controller = bundled_orchestrator.OSController.__new__(bundled_orchestrator.OSController)
    controller.speed = 1.0
    controller.behavior = types.SimpleNamespace(enabled=False, sleep_fn=sleeps.append)
    controller.press_key = keys.append
    controller._without_global_pause = lambda fn, *args, **kwargs: fn(*args, **kwargs)
    bundled_orchestrator.pyautogui.hotkey = lambda *args: hotkeys.append(args)

    controller.clear_field()

    assert len(hotkeys) == 1
    assert hotkeys[0][0] in {"ctrl", "command"}
    assert hotkeys[0][1] == "a"
    assert keys == ["backspace"]
    assert sleeps == [pytest.approx(0.05)]


@pytest.mark.parametrize("class_name", ["SimplePlayer", "VerifiedOrchestrator"])
def test_type_and_capture_clears_before_typing_and_validates_value(
    bundled_orchestrator,
    class_name: str,
) -> None:
    class FakeOS:
        def __init__(self) -> None:
            self.events: list[tuple] = []

        def clear_field(self) -> None:
            self.events.append(("clear",))

        def type_text(self, text: str, typing_speed=None, password: bool = False) -> None:
            self.events.append(("type", text, password, typing_speed))

        def press_key(self, key: str) -> None:
            self.events.append(("key", key))

    async def no_sleep(_: float) -> None:
        return None

    async def ground_truth() -> dict:
        return {"elements": [{"id": "customer-name", "type": "text", "value": "Ada"}]}

    player_class = getattr(bundled_orchestrator, class_name)
    player = player_class.__new__(player_class)
    player.os = FakeOS()
    player.speed = 1.0
    player.get_screen_text = ground_truth
    bundled_orchestrator.asyncio = types.SimpleNamespace(sleep=no_sleep)

    _, captured, success = asyncio.run(
        player._type_and_capture(
            "Ada",
            {"typing_speed": 40},
            target="customer-name",
            pre_type_ground_truth={
                "elements": [{"id": "customer-name", "value": "Old Name"}]
            },
        )
    )

    assert success is True
    assert captured["elements"][0]["value"] == "Ada"
    assert player.os.events[0] == ("clear",)
    assert player.os.events[1][0] == "type"
    assert player.os.events[1][1] == "Ada"
    assert ("key", "tab") in player.os.events


def test_simple_player_logs_failed_type_when_ground_truth_mismatches(
    bundled_orchestrator,
) -> None:
    action = {
        "id": "type-customer-name",
        "type": "type",
        "screen_id": "page",
        "element_id": "customer-name",
        "value": "Ada",
    }
    workflow = {
        "screens": [
            {
                "id": "page",
                "name": "Page",
                "elements": [{"id": "customer-name", "type": "text"}],
            }
        ],
        "actions": [action],
    }
    player = bundled_orchestrator.SimplePlayer.__new__(
        bundled_orchestrator.SimplePlayer
    )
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
        return {"screen": "page", "elements": {"customer-name": element}}

    async def get_screen_text() -> dict:
        return {
            "elements": [{"id": "customer-name", "value": "Old NameAda"}],
        }

    async def ensure_visible(_target: str, elements: dict) -> dict:
        return elements

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def click_capture() -> tuple[str, dict]:
        return "click-time", {
            "elements": [{"id": "customer-name", "value": "Old Name"}],
        }

    async def mismatched_type(*_args, **_kwargs) -> tuple[str, dict, bool]:
        return "type-time", await get_screen_text(), False

    player.get_elements = get_elements
    player.get_screen_text = get_screen_text
    player.ensure_element_visible = ensure_visible
    player._before_action = no_action
    player._move_for_action = no_action
    player._click_and_capture = click_capture
    player._type_and_capture = mismatched_type
    player._save_session_log = lambda: None
    bundled_orchestrator._capture_screenshot = lambda *_args: (None, None)
    bundled_orchestrator.check_pause = no_action

    asyncio.run(player.play())

    action_events = [
        event for event in player.session_log if event["event"] == "action"
    ]
    assert [event["action_type"] for event in action_events] == ["CLICK", "type"]
    assert action_events[1]["success"] is False
    assert action_events[1]["value"] == "Ada"
    assert action_events[1]["ground_truth_text"]["elements"][0]["value"] == "Old NameAda"


def test_field_existing_value_helpers(bundled_orchestrator) -> None:
    gt = {"elements": [{"id": "name", "value": "Ada"}]}
    assert bundled_orchestrator._ground_truth_element_value(gt, "name") == "Ada"
    assert bundled_orchestrator._field_has_existing_value(gt, "name") is True
    assert bundled_orchestrator._field_has_existing_value(
        {"elements": [{"id": "name", "value": "  "}]},
        "name",
    ) is False
    assert bundled_orchestrator._ground_truth_has_value(gt, "name", "Ada") is True
    assert bundled_orchestrator._ground_truth_has_value(gt, "name", "Bob") is False


def test_navigation_target_helpers_prefer_target_then_next(
    bundled_orchestrator,
) -> None:
    assert (
        bundled_orchestrator._action_navigation_target(
            {"target_screen_id": "b", "next_screen_id": "c"}
        )
        == "b"
    )
    assert (
        bundled_orchestrator._action_navigation_target({"next_screen_id": "c"})
        == "c"
    )
    assert bundled_orchestrator._action_navigation_target({"type": "click"}) is None
    assert bundled_orchestrator._navigation_click_succeeded(
        {"screen": "b"},
        "b",
    )
    assert not bundled_orchestrator._navigation_click_succeeded(
        {"screen": "a"},
        "b",
    )


def test_discovery_scroll_uses_raw_wheel_then_page_key_fallback(
    bundled_orchestrator,
) -> None:
    class FakeOS:
        def __init__(self) -> None:
            self.events: list[tuple] = []

        def page_scroll(self, direction: str) -> None:
            self.events.append(("page", direction))

        def scroll_raw(self, ticks: int) -> None:
            self.events.append(("raw", ticks))

    scroll_readings = iter(
        [
            {"scrollY": 10, "clientHeight": 800},
            {"scrollY": 10},  # raw wheel no-op
            {"scrollY": 410},  # page key moved
        ]
    )

    async def get_scroll_info() -> dict:
        return next(scroll_readings)

    async def no_sleep(_: float) -> None:
        return None

    player = bundled_orchestrator.SimplePlayer.__new__(
        bundled_orchestrator.SimplePlayer
    )
    player.os = FakeOS()
    player._scroll_down_sign = -1
    player._get_scroll_info = get_scroll_info
    bundled_orchestrator.asyncio = types.SimpleNamespace(sleep=no_sleep)

    before, after = asyncio.run(player._discovery_scroll("down"))

    assert (before, after) == (10, 410)
    assert player.os.events == [("raw", -8), ("page", "down")]


def test_is_date_action_detects_date_picker(bundled_orchestrator) -> None:
    workflow = {
        "screens": [
            {
                "id": "s1",
                "elements": [
                    {"id": "input_02_16", "type": "date_picker"},
                    {"id": "input_02_12", "type": "text_input"},
                ],
            }
        ]
    }
    assert bundled_orchestrator.is_date_action(
        workflow,
        {"screen_id": "s1", "type": "type"},
        "input_02_16",
    )
    assert not bundled_orchestrator.is_date_action(
        workflow,
        {"screen_id": "s1", "type": "type"},
        "input_02_12",
    )


def test_simple_player_fails_navigation_click_when_screen_does_not_change(
    bundled_orchestrator,
) -> None:
    action = {
        "id": "click-next",
        "type": "click",
        "screen_id": "page-a",
        "element_id": "next-btn",
        "next_screen_id": "page-b",
    }
    workflow = {
        "screens": [
            {
                "id": "page-a",
                "name": "Page A",
                "elements": [{"id": "next-btn", "type": "button", "label": "Next"}],
            }
        ],
        "actions": [action],
    }
    player = bundled_orchestrator.SimplePlayer.__new__(
        bundled_orchestrator.SimplePlayer
    )
    player.workflow = workflow
    player.distractor = None
    player.session_log = []
    player.window_offset = (0, 0)
    player.title_bar_height = 28
    player.screen_width = 1920
    player.screen_height = 1080
    player.screenshots_dir = ""
    player.speed = 1.0

    class FakeOS:
        @staticmethod
        def check_bounds(_x: int, _y: int) -> str:
            return "inside"

    player.os = FakeOS()
    element = {
        "x": 300,
        "y": 100,
        "width": 120,
        "height": 40,
        "centerX": 360,
        "centerY": 120,
        "visible": True,
    }

    async def get_elements() -> dict:
        return {"screen": "page-a", "elements": {"next-btn": element}}

    async def get_screen_text() -> dict:
        return {"screen": "page-a", "elements": [{"id": "next-btn", "value": "Next"}]}

    async def ensure_visible(_target: str, elements: dict) -> dict:
        return elements

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def click_capture() -> tuple[str, dict]:
        return "click-time", await get_screen_text()

    player.get_elements = get_elements
    player.get_screen_text = get_screen_text
    player.ensure_element_visible = ensure_visible
    player._before_action = no_action
    player._move_for_action = no_action
    player._click_and_capture = click_capture
    player._save_session_log = lambda: None
    bundled_orchestrator._capture_screenshot = lambda *_args: (None, None)
    bundled_orchestrator.check_pause = no_action
    bundled_orchestrator.asyncio = types.SimpleNamespace(sleep=no_action)

    asyncio.run(player.play())

    action_events = [
        event for event in player.session_log if event["event"] == "action"
    ]
    assert len(action_events) == 1
    assert action_events[0]["action_type"] == "click"
    assert action_events[0]["success"] is False
    assert action_events[0]["workflow_action_id"] == "click-next"


def test_verified_player_fails_navigation_click_when_screen_does_not_change(
    bundled_orchestrator,
) -> None:
    action = {
        "id": "click-save",
        "type": "submit",
        "screen_id": "page-a",
        "element_id": "save-btn",
        "target_screen_id": "page-b",
    }
    player = bundled_orchestrator.VerifiedOrchestrator.__new__(
        bundled_orchestrator.VerifiedOrchestrator
    )
    player.workflow = {"actions": [action]}
    player.max_retries = 0
    player.stats = {
        "total": 0,
        "success": 0,
        "failed": 0,
        "retried": 0,
        "distractions": 0,
    }
    player.window_offset = (0, 0)
    player.title_bar_height = 28
    player.speed = 1.0

    class FakeOS:
        @staticmethod
        def check_bounds(_x: int, _y: int) -> str:
            return "inside"

    player.os = FakeOS()

    async def ensure_visible(_target: str, elements: dict) -> dict:
        return elements

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def get_screen_text() -> dict:
        return {"screen": "page-a", "elements": [{"id": "save-btn", "value": "Save"}]}

    async def click_capture() -> tuple[str, dict]:
        return "click-time", await get_screen_text()

    player.ensure_element_visible = ensure_visible
    player._before_action = no_action
    player._move_for_action = no_action
    player.get_screen_text = get_screen_text
    player._click_and_capture = click_capture
    bundled_orchestrator.asyncio = types.SimpleNamespace(sleep=no_action)

    success, events = asyncio.run(
        player.execute_verified(
            action,
            {"save-btn": {"centerX": 400, "centerY": 120}},
        )
    )

    assert success is False
    assert events[0]["action_type"] == "submit"
    assert events[0]["value"] == "page-b"
    assert events[0]["ground_truth_text"]["screen"] == "page-a"
    assert player.stats["failed"] == 1
    assert player.stats["success"] == 0


def test_simple_player_logs_failed_type_when_target_is_missing(
    bundled_orchestrator,
) -> None:
    workflow = {
        "screens": [{"id": "page", "name": "Page", "elements": []}],
        "actions": [
            {
                "id": "type-missing-field",
                "type": "type",
                "screen_id": "page",
                "element_id": "missing-field",
                "value": "expected text",
            }
        ],
    }
    player = bundled_orchestrator.SimplePlayer.__new__(
        bundled_orchestrator.SimplePlayer
    )
    player.workflow = workflow
    player.distractor = None
    player.session_log = []
    player.window_offset = (0, 0)
    player.title_bar_height = 28
    player.screen_width = 1920
    player.screen_height = 1080
    player.screenshots_dir = ""

    async def get_elements() -> dict:
        return {"screen": "page", "elements": {}}

    async def get_screen_text() -> dict:
        return {"screen": "page", "lines": ["Page"], "elements": []}

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def no_scroll_target() -> bool:
        return False

    async def no_scroll_info() -> dict:
        return {}

    async def unexpected_type(*_args, **_kwargs):
        raise AssertionError("missing type target must not produce physical typing")

    player.get_elements = get_elements
    player.get_screen_text = get_screen_text
    player._before_action = no_action
    player._defocus = no_scroll_target
    player._get_scroll_info = no_scroll_info
    player._type_and_capture = unexpected_type
    player._save_session_log = lambda: None
    bundled_orchestrator._capture_screenshot = lambda *_args: (None, None)
    bundled_orchestrator.check_pause = no_action

    asyncio.run(player.play())

    action_events = [
        event for event in player.session_log if event["event"] == "action"
    ]
    assert len(action_events) == 1
    assert action_events[0]["action_type"] == "type"
    assert action_events[0]["success"] is False
    assert action_events[0]["workflow_action_id"] == "type-missing-field"


def test_simple_player_click_and_type_events_share_logical_action_id(
    bundled_orchestrator,
) -> None:
    action = {
        "id": "type-customer-name",
        "type": "type",
        "screen_id": "page",
        "element_id": "customer-name",
        "value": "Ada",
    }
    workflow = {
        "screens": [
            {
                "id": "page",
                "name": "Page",
                "elements": [{"id": "customer-name", "type": "text"}],
            }
        ],
        "actions": [action],
    }
    player = bundled_orchestrator.SimplePlayer.__new__(
        bundled_orchestrator.SimplePlayer
    )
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
        return {"screen": "page", "elements": {"customer-name": element}}

    async def get_screen_text() -> dict:
        return {"screen": "page", "elements": []}

    async def ensure_visible(_target: str, elements: dict) -> dict:
        return elements

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def click_capture() -> tuple[str, dict]:
        return "click-time", await get_screen_text()

    async def type_capture(*_args, **_kwargs) -> tuple[str, dict, bool]:
        return "type-time", await get_screen_text(), True

    player.get_elements = get_elements
    player.get_screen_text = get_screen_text
    player.ensure_element_visible = ensure_visible
    player._before_action = no_action
    player._move_for_action = no_action
    player._click_and_capture = click_capture
    player._type_and_capture = type_capture
    player._save_session_log = lambda: None
    bundled_orchestrator._capture_screenshot = lambda *_args: (None, None)
    bundled_orchestrator.check_pause = no_action

    asyncio.run(player.play())

    action_events = [
        event for event in player.session_log if event["event"] == "action"
    ]
    assert [event["action_type"] for event in action_events] == ["CLICK", "type"]
    assert {
        event["workflow_action_id"] for event in action_events
    } == {"type-customer-name"}


def test_verified_click_and_type_events_share_logical_action_id(
    bundled_orchestrator,
) -> None:
    action = {
        "id": "type-customer-name",
        "type": "type",
        "screen_id": "page",
        "element_id": "customer-name",
        "value": "Ada",
    }
    player = bundled_orchestrator.VerifiedOrchestrator.__new__(
        bundled_orchestrator.VerifiedOrchestrator
    )
    player.workflow = {
        "screens": [
            {
                "id": "page",
                "elements": [{"id": "customer-name", "type": "text"}],
            }
        ],
        "actions": [action],
    }
    player.max_retries = 0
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

    async def ensure_visible(_target: str, elements: dict) -> dict:
        return elements

    async def no_action(*_args, **_kwargs) -> None:
        return None

    async def click_capture() -> tuple[str, dict]:
        return "click-time", {"elements": []}

    async def type_capture(*_args, **_kwargs) -> tuple[str, dict, bool]:
        return "type-time", {"elements": []}, True

    player.ensure_element_visible = ensure_visible
    player._before_action = no_action
    player._move_for_action = no_action
    player._click_and_capture = click_capture
    player._type_and_capture = type_capture
    player.capture = lambda _name: None

    success, events = asyncio.run(
        player.execute_verified(
            action,
            {"customer-name": {"centerX": 400, "centerY": 120}},
        )
    )

    assert success is True
    assert [event["action_type"] for event in events] == ["CLICK", "type"]
    assert {
        event["workflow_action_id"] for event in events
    } == {"type-customer-name"}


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
    assert action_events[0]["workflow_action_id"] == "select-status"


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
    assert events[0]["workflow_action_id"] == "select-status"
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


def test_players_never_invent_fallback_clicks_for_actionless_screens() -> None:
    orchestrator_root = Path(__file__).resolve().parents[1] / "analyzer" / "orchestrator"

    for filename in ("simple_player.py", "verified_orchestrator.py"):
        source = (orchestrator_root / filename).read_text(encoding="utf-8")
        assert ":fallback:" not in source
        assert "if not screen_actions:" not in source
