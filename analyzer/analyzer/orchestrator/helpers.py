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


def _ground_truth_has_value(ground_truth: dict, element_id: str, expected: str) -> bool:
    """Check the renderer ground-truth contract for an exact element value."""
    for element in ground_truth.get("elements") or []:
        if str(element.get("id") or "") != element_id:
            continue
        return str(element.get("value") or "") == expected
    return False


def _content_scroll_anchor(
    window_offset: tuple,
    title_bar_height: int,
    viewport_width: int,
    control_panel_top: int,
    content_bounds,
) -> tuple[int, int]:
    """Return a viewport-safe wheel anchor inside content padding, never the sidebar."""
    if isinstance(content_bounds, dict):
        width = max(1, int(content_bounds.get("width", 0) or 0))
        height = max(1, int(content_bounds.get("height", 0) or 0))
        local_x = int(content_bounds.get("x", 0) or 0) + min(12, width - 1)
        local_y = int(content_bounds.get("y", 0) or 0) + min(12, height - 1)
    else:
        local_x = max(24, int(viewport_width * 0.35))
        local_y = min(max(24, control_panel_top - 1), 112)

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


def _capture_screenshot(screenshots_dir: str, name: str) -> tuple[Optional[str], Optional["Image.Image"]]:
    """Capture a screenshot and save to *screenshots_dir*.

    Returns ``(saved_path, pil_image)``.  Both are ``None`` when Screen
    Recording permission is missing or the capture otherwise fails.
    """
    try:
        screenshot = pyautogui.screenshot()
        ts = datetime.now().strftime("%H%M%S")
        path = os.path.join(screenshots_dir, f"{ts}_{name}.png")
        screenshot.save(path)
        return path, screenshot
    except Exception as e:
        print(f"   ⚠️  Screenshot failed (grant Screen Recording permission): {e}")
        return None, None
