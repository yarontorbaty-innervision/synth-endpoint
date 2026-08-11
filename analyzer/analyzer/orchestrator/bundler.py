"""
Bundle orchestrator modules into a single orchestrator_bundle.py.

Reads each module file in dependency order, deduplicates imports,
and concatenates the code bodies into one standalone Python script.
"""
from __future__ import annotations

import re
from pathlib import Path

MODULE_ORDER = [
    "constants.py",
    "pause.py",
    "helpers.py",
    "recovery.py",
    "human_behavior.py",
    "os_controller.py",
    "vlm_verifier.py",
    "distraction_agent.py",
    "verified_orchestrator.py",
    "simple_player.py",
    "main.py",
]

_IMPORT_RE = re.compile(r"^(?:import |from (?!\.))")
_RELATIVE_IMPORT_RE = re.compile(r"^from \.")


def bundle(output: Path) -> None:
    """Concatenate all orchestrator modules into *output*."""
    src_dir = Path(__file__).parent
    future_imports: list[str] = []
    future_import_set: set[str] = set()
    seen_imports: list[str] = []
    seen_import_set: set[str] = set()
    bodies: list[str] = []

    for mod in MODULE_ORDER:
        lines = (src_dir / mod).read_text(encoding="utf-8").splitlines()
        body_lines: list[str] = []
        for line in lines:
            if line.startswith("#!"):
                continue
            if line.startswith("from __future__ import "):
                if line not in future_import_set:
                    future_import_set.add(line)
                    future_imports.append(line)
            elif _RELATIVE_IMPORT_RE.match(line):
                continue
            elif _IMPORT_RE.match(line):
                if line not in seen_import_set:
                    seen_import_set.add(line)
                    seen_imports.append(line)
            else:
                body_lines.append(line)
        bodies.append("\n".join(body_lines))

    header = (
        '#!/usr/bin/env python3\n"""\n'
        "Synth Endpoint Orchestrator - Self-healing workflow playback\n"
        "Features: VLM verification, intelligent recovery, audit reports\n"
        "Cross-platform: macOS and Windows\n\n"
        "Requirements: pip install pyautogui pynput httpx pillow\n"
        '"""\n\n'
    )
    future_block = "\n".join(future_imports)
    imports_block = "\n".join(seen_imports) + "\n"
    combined = (
        header
        + future_block
        + ("\n\n" if future_block else "")
        + imports_block
        + "\n"
        + "\n\n".join(bodies)
        + "\n"
    )
    output.write_text(combined, encoding="utf-8")


if __name__ == "__main__":
    import sys

    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("orchestrator_bundle.py")
    bundle(dest)
    print(f"Bundled to {dest} ({dest.stat().st_size} bytes)")
