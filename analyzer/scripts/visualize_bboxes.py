# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "Pillow",
# ]
# ///
"""Visualize ground-truth bounding boxes from a session log on screenshots.

Reads a session log JSON, denormalizes 0-1000 bboxes back to pixel
coordinates, and draws labeled rectangles on the screenshots.

Each screen event may embed a direct 'screenshot' filename captured at
screen-entry time. When present, that image is used directly. For older
session logs without this field, the script falls back to timestamp-based
matching against the screenshots directory.

Usage:
    uv run analyzer/scripts/visualize_bboxes.py path/to/session_log.json [--out output_dir]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

COLORS = [
    "#FF4136", "#2ECC40", "#0074D9", "#FF851B", "#B10DC9",
    "#FFDC00", "#01FF70", "#7FDBFF", "#F012BE", "#39CCCC",
    "#3D9970", "#85144b", "#001f3f", "#AAAAAA",
]


def parse_timestamp_from_filename(filename: str) -> datetime | None:
    """Extract HHMMSS from screenshot filenames like '103045_action.png'."""
    stem = Path(filename).stem
    parts = stem.split("_", 1)
    if len(parts) >= 1 and len(parts[0]) == 6 and parts[0].isdigit():
        try:
            return datetime.strptime(parts[0], "%H%M%S")
        except ValueError:
            pass
    return None


def parse_event_timestamp(ts_str: str) -> datetime | None:
    """Parse ISO timestamp from session log event, keeping only time-of-day."""
    try:
        dt = datetime.fromisoformat(ts_str)
        return dt.replace(year=1900, month=1, day=1)
    except (ValueError, TypeError):
        return None


def find_closest_screenshot(event_ts: datetime, screenshots: dict[datetime, str],
                            next_event_ts: datetime | None = None) -> str | None:
    """Find the best screenshot for a screen event.

    Prefers a screenshot taken *after* entering the screen but *before* the next
    screen event (i.e., while the screen is still active).  Falls back to the
    closest screenshot within 30s.
    """
    if not screenshots:
        return None

    # Ideal: screenshots between this screen event and the next one
    candidates = []
    for ts, path in screenshots.items():
        delta = (ts - event_ts).total_seconds()
        if delta >= -2:  # allow 2s before event for timing jitter
            if next_event_ts is None or (ts - next_event_ts).total_seconds() < 0:
                candidates.append((abs(delta), ts, path))

    if candidates:
        candidates.sort()
        return candidates[0][2]

    # Fallback: closest within 30s
    best_key = min(screenshots.keys(), key=lambda k: abs((k - event_ts).total_seconds()))
    delta = abs((best_key - event_ts).total_seconds())
    if delta > 30:
        return None
    return screenshots[best_key]


def denormalize_bbox(bbox: dict, img_width: int, img_height: int,
                     screen_width: int, screen_height: int) -> tuple[int, int, int, int]:
    """Convert 0-1000 normalized bbox to pixel coordinates on the screenshot image.

    Accounts for Retina displays where image pixel dimensions may be 2x the
    logical screen dimensions used for normalization.
    """
    scale_x = img_width / screen_width
    scale_y = img_height / screen_height

    x = bbox["bbox_x"] / 1000.0 * screen_width * scale_x
    y = bbox["bbox_y"] / 1000.0 * screen_height * scale_y
    w = bbox["bbox_width"] / 1000.0 * screen_width * scale_x
    h = bbox["bbox_height"] / 1000.0 * screen_height * scale_y
    return int(x), int(y), int(w), int(h)


def draw_bboxes(img: Image.Image, elements: list[dict],
                screen_width: int, screen_height: int) -> Image.Image:
    """Draw labeled bounding boxes on a copy of the image."""
    annotated = img.copy()
    draw = ImageDraw.Draw(annotated)

    try:
        font = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", size=14)
    except (OSError, IOError):
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", size=14)
        except (OSError, IOError):
            font = ImageFont.load_default()

    for i, elem in enumerate(elements):
        if "bbox_x" not in elem:
            continue

        color = COLORS[i % len(COLORS)]
        x, y, w, h = denormalize_bbox(elem, img.width, img.height, screen_width, screen_height)

        draw.rectangle([x, y, x + w, y + h], outline=color, width=3)

        label = elem.get("id", f"elem_{i}")
        norm_info = f"({elem['bbox_x']},{elem['bbox_y']} {elem['bbox_width']}x{elem['bbox_height']})"
        text = f"{label} {norm_info}"

        text_bbox = draw.textbbox((0, 0), text, font=font)
        text_w = text_bbox[2] - text_bbox[0]
        text_h = text_bbox[3] - text_bbox[1]

        label_y = y - text_h - 4 if y - text_h - 4 > 0 else y + h + 2
        draw.rectangle([x, label_y, x + text_w + 4, label_y + text_h + 2], fill=color)
        draw.text((x + 2, label_y), text, fill="white", font=font)

    return annotated


def main():
    parser = argparse.ArgumentParser(description="Visualize session log bounding boxes on screenshots")
    parser.add_argument("session_log", help="Path to session_log JSON file")
    parser.add_argument("--out", "-o", help="Output directory for annotated images (default: <screenshots_dir>/annotated)")
    parser.add_argument("--screenshots", "-s", help="Screenshots directory (default: from session log)")
    args = parser.parse_args()

    with open(args.session_log) as f:
        log = json.load(f)

    display = log.get("display", {})
    screen_width = display.get("screen_width")
    screen_height = display.get("screen_height")
    if not screen_width or not screen_height:
        print("ERROR: session log missing 'display.screen_width/screen_height' metadata.", file=sys.stderr)
        print("Re-run the session with the updated generator to include display metadata.", file=sys.stderr)
        sys.exit(1)

    screenshots_dir = args.screenshots or log.get("screenshots_dir")
    if not screenshots_dir or not os.path.isdir(screenshots_dir):
        print(f"ERROR: screenshots directory not found: {screenshots_dir}", file=sys.stderr)
        sys.exit(1)

    out_dir = args.out or os.path.join(screenshots_dir, "annotated")
    os.makedirs(out_dir, exist_ok=True)

    # Build timestamp->path map for fallback matching (old-style logs)
    png_files = sorted(Path(screenshots_dir).glob("*.png"))
    screenshot_map: dict[datetime, str] = {}
    for p in png_files:
        ts = parse_timestamp_from_filename(p.name)
        if ts:
            screenshot_map[ts] = str(p)

    screen_events = [e for e in log.get("events", []) if e.get("event") == "screen"]
    if not screen_events:
        print("WARNING: no screen events found in session log.", file=sys.stderr)
        sys.exit(0)

    annotated_count = 0
    for idx, event in enumerate(screen_events):
        elements = event.get("elements", [])
        if not elements:
            continue

        # Prefer direct screenshot path embedded in the event
        screenshot_path = None
        if event.get("screenshot"):
            candidate = os.path.join(screenshots_dir, event["screenshot"])
            if os.path.exists(candidate):
                screenshot_path = candidate

        # Fallback: timestamp matching for older session logs
        if screenshot_path is None:
            event_ts = parse_event_timestamp(event.get("timestamp"))
            if event_ts:
                next_event_ts = None
                if idx + 1 < len(screen_events):
                    next_event_ts = parse_event_timestamp(screen_events[idx + 1].get("timestamp"))
                screenshot_path = find_closest_screenshot(event_ts, screenshot_map, next_event_ts)

        if not screenshot_path:
            screen_id = event.get("screen_id", "?")
            print(f"  SKIP: no screenshot for screen '{screen_id}' @ {event.get('timestamp')}")
            continue

        img = Image.open(screenshot_path)
        annotated = draw_bboxes(img, elements, screen_width, screen_height)

        screen_id = event.get("screen_id", "unknown")
        iteration = event.get("iteration", 1)
        out_name = f"{screen_id}_iter{iteration}_{Path(screenshot_path).stem}.png"
        out_path = os.path.join(out_dir, out_name)
        annotated.save(out_path)
        annotated_count += 1
        print(f"  OK: {out_name} ({len(elements)} elements)")

    print(f"\nDone. {annotated_count} annotated images saved to {out_dir}")


if __name__ == "__main__":
    main()
