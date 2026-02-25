def _screen_id(screen):
    """Canonical screen id: support both id and screen_id (SAP/enterprise schema)."""
    return screen.get("id") or screen.get("screen_id") or ""


def _screen_name(screen):
    """Canonical screen name: support both name and screen_name."""
    return screen.get("name") or screen.get("screen_name") or _screen_id(screen)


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
