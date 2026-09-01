def _screen_id(screen):
    """Canonical screen id: support both id and screen_id (SAP/enterprise schema)."""
    return screen.get("id") or screen.get("screen_id") or ""


def _screen_name(screen):
    """Canonical screen name: support both name and screen_name."""
    return screen.get("name") or screen.get("screen_name") or _screen_id(screen)


def _workflow_element_for_action(workflow: dict, action: dict, element_id: str):
    """Find an action target on its declared screen without cross-screen ID leakage."""
    action_screen_id = action.get("screen_id") or action.get("screen")
    for screen in workflow.get("screens") or []:
        if action_screen_id and _screen_id(screen) != action_screen_id:
            continue
        for element in screen.get("elements") or []:
            candidate_id = element.get("id") or element.get("element_id")
            if candidate_id == element_id:
                return element
    return None


def _select_action_details(workflow: dict, action: dict, element_id: str):
    """Return (value, option index, error) for a valid select action."""
    element = _workflow_element_for_action(workflow, action, element_id)
    if element is None:
        return None, None, f"target '{element_id}' is absent from the action screen"

    element_type = str(
        element.get("type") or element.get("element_type") or ""
    ).lower()
    if element_type not in {"select", "dropdown", "combobox"}:
        return None, None, f"target '{element_id}' is not a select control"

    options = element.get("options")
    if not isinstance(options, list) or not options:
        return None, None, f"target '{element_id}' has no selectable options"
    option_values = [str(option) for option in options]
    requested = action.get("value")
    if requested is None:
        return None, None, "select action has no value"
    requested_value = str(requested)
    if requested_value not in option_values:
        return (
            requested_value,
            None,
            f"value {requested_value!r} is absent from target options",
        )
    return requested_value, option_values.index(requested_value), None


def _ground_truth_element_value(ground_truth: dict, element_id: str):
    """Return the renderer ground-truth value for ``element_id``, or None if absent."""
    for element in ground_truth.get("elements") or []:
        if str(element.get("id") or "") != element_id:
            continue
        value = element.get("value")
        if value is None:
            return None
        return str(value)
    return None


def _ground_truth_has_value(ground_truth: dict, element_id: str, expected: str) -> bool:
    """Check the renderer ground-truth contract for an exact element value."""
    current = _ground_truth_element_value(ground_truth, element_id)
    if current is None:
        return False
    return current == expected


def _field_has_existing_value(ground_truth: dict, element_id: str) -> bool:
    """True when ground truth reports a non-empty value already in the field."""
    current = _ground_truth_element_value(ground_truth, element_id)
    return bool(current and current.strip())


def _action_navigation_target(action: dict):
    """Return the screen a click/submit action should navigate to, if any."""
    raw = action.get("target_screen_id")
    if raw is None:
        raw = action.get("next_screen_id")
    if raw is None:
        return None
    target = str(raw).strip()
    return target or None


def _ground_truth_screen_id(ground_truth: dict):
    """Return the renderer ground-truth screen id, or None when absent."""
    raw = ground_truth.get("screen")
    if raw is None:
        return None
    screen_id = str(raw).strip()
    return screen_id or None


def _navigation_click_succeeded(ground_truth: dict, expected_screen_id: str) -> bool:
    """True when ground truth shows the expected post-click screen."""
    return _ground_truth_screen_id(ground_truth) == expected_screen_id


def _content_scroll_anchor(
    window_offset: tuple,
    title_bar_height: int,
    viewport_width: int,
    control_panel_top: int,
    content_bounds,
) -> Optional[tuple[int, int]]:
    """Return a live content-pane wheel anchor, or None when bounds are unavailable."""
    if not isinstance(content_bounds, dict):
        return None
    width = int(content_bounds.get("width", 0) or 0)
    height = int(content_bounds.get("height", 0) or 0)
    if width <= 0 or height <= 0:
        return None
    local_x = int(content_bounds.get("x", 0) or 0) + min(12, width - 1)
    local_y = int(content_bounds.get("y", 0) or 0) + min(12, height - 1)

    local_x = max(0, min(local_x, max(0, viewport_width - 1)))
    local_y = max(0, min(local_y, max(0, control_panel_top - 1)))
    return (
        window_offset[0] + local_x,
        window_offset[1] + title_bar_height + local_y,
    )


def _normalize_element_bbox(elem: dict, window_offset: tuple, title_bar_height: int,
                            screen_width: int, screen_height: int) -> dict:
    """Convert viewport-relative element bounds to screen-relative 0-1000 coords.

    Matches the coordinate system used by innervision-ml where VLM bounding boxes
    and click coordinates are all normalized to 0-1000 relative to the full screen.
    """
    screen_x = window_offset[0] + elem['x']
    screen_y = window_offset[1] + title_bar_height + elem['y']
    return {
        "bbox_x": int(screen_x / screen_width * 1000),
        "bbox_y": int(screen_y / screen_height * 1000),
        "bbox_width": int(elem['width'] / screen_width * 1000),
        "bbox_height": int(elem['height'] / screen_height * 1000),
    }


def _screenshot_path(screenshots_dir: str, name: str) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name)).strip("._")[:64]
    if not safe_name:
        safe_name = "screen"
    ts = datetime.now().strftime("%H%M%S_%f")
    return os.path.join(screenshots_dir, f"{ts}_{safe_name}.png")


def _capture_renderer_screenshot(
    screenshots_dir: str,
    name: str,
    app_url: str,
) -> tuple[Optional[str], Optional["Image.Image"]]:
    """Capture the generated Electron renderer without relying on OS screen grab APIs."""
    try:
        request = urllib.request.Request(
            f"{app_url.rstrip('/')}/screenshot",
            headers={"Accept": "image/png"},
        )
        with urllib.request.urlopen(request, timeout=5.0) as response:
            if response.status != 200:
                raise ValueError("renderer_screenshot_status")
            content_type = response.headers.get_content_type()
            if content_type != "image/png":
                raise ValueError("renderer_screenshot_content_type")
            payload = response.read(MAX_SCREENSHOT_BYTES + 1)
        if not payload or len(payload) > MAX_SCREENSHOT_BYTES:
            raise ValueError("renderer_screenshot_size")
        with Image.open(io.BytesIO(payload)) as source:
            source.load()
            screenshot = source.convert("RGB")
        path = _screenshot_path(screenshots_dir, name)
        screenshot.save(path, format="PNG")
        return path, screenshot
    except Exception as error:
        print(f"   ⚠️  Renderer screenshot failed: {type(error).__name__}")
        return None, None


def _capture_screenshot(
    screenshots_dir: str,
    name: str,
    app_url: Optional[str] = None,
) -> tuple[Optional[str], Optional["Image.Image"]]:
    """Capture a screenshot and save to *screenshots_dir*.

    Returns ``(saved_path, pil_image)``.  Both are ``None`` when Screen
    Recording permission is missing or the capture otherwise fails.
    """
    try:
        screenshot = pyautogui.screenshot()
        path = _screenshot_path(screenshots_dir, name)
        screenshot.save(path)
        return path, screenshot
    except Exception as error:
        print(f"   ⚠️  OS screenshot failed: {type(error).__name__}")
    if app_url:
        return _capture_renderer_screenshot(screenshots_dir, name, app_url)
    return None, None
