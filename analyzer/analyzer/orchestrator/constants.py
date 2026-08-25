import argparse
import asyncio
import base64
import io
import json
import os
import sys
import time
import platform
import re
import urllib.request
from datetime import datetime
from typing import Optional

# Fix Windows console encoding for emoji/unicode output
if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

IS_WIN = platform.system() == 'Windows'
IS_MAC = platform.system() == 'Darwin'
MOD_KEY = 'ctrl' if IS_WIN else 'command'  # Platform modifier key
MAX_SCREENSHOT_BYTES = 20 * 1024 * 1024

import httpx

# Check dependencies
try:
    import pyautogui
    from pynput.keyboard import Key, Controller as KeyboardController
    from PIL import Image
except ImportError as e:
    print(f"ERROR: {e.name} not installed. Run: pip install pyautogui pynput httpx pillow")
    sys.exit(1)
