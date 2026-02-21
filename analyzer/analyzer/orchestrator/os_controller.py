# =============================================================================
# OS Controller
# =============================================================================
class OSController:
    def __init__(self, speed: float = 1.0):
        self.speed = speed
        self.keyboard = KeyboardController()
        pyautogui.FAILSAFE = False  # Disable fail-safe for headless/RDP environments
        pyautogui.PAUSE = 0.05
        # Cache screen size for coordinate clamping
        self._screen_w, self._screen_h = pyautogui.size()
    
    def _clamp(self, x: int, y: int) -> tuple:
        """Clamp coordinates to valid screen bounds (handles RDP negative coords)."""
        x = max(0, min(x, self._screen_w - 1))
        y = max(0, min(y, self._screen_h - 1))
        return x, y
    
    def move_to(self, x: int, y: int, duration: float = 0.5):
        x, y = self._clamp(x, y)
        pyautogui.moveTo(x, y, duration=duration / self.speed)
    
    def click(self, x: int = None, y: int = None):
        if x and y:
            x, y = self._clamp(x, y)
            pyautogui.click(x, y)
        else:
            pyautogui.click()
    
    def type_text(self, text: str, interval: float = 0.05):
        pyautogui.typewrite(text, interval=interval / self.speed)
    
    def press_key(self, key: str):
        key_map = {'tab': Key.tab, 'enter': Key.enter, 'escape': Key.esc}
        k = key_map.get(key.lower(), key)
        self.keyboard.press(k)
        self.keyboard.release(k)

    def mouse_down(self, x: int = None, y: int = None):
        if x is not None and y is not None:
            pyautogui.moveTo(x, y)
        pyautogui.mouseDown()

    def mouse_up(self, x: int = None, y: int = None):
        if x is not None and y is not None:
            pyautogui.moveTo(x, y)
        pyautogui.mouseUp()
