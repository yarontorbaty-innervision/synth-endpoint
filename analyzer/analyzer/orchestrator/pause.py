# =============================================================================
# Cross-Platform Pause Support
# =============================================================================
_pause_flag_path = None

def set_pause_flag_path(path: str):
    """Set the path for the pause flag file (used on Windows)."""
    global _pause_flag_path
    _pause_flag_path = path

async def check_pause():
    """Check if paused via flag file and wait until resumed."""
    if not _pause_flag_path:
        return
    while os.path.exists(_pause_flag_path):
        await asyncio.sleep(0.5)
