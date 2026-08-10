# =============================================================================
# OS Controller
# =============================================================================
import platform
import time


class OSController:
    def __init__(self, speed: float = 1.0, behavior: 'HumanBehavior' = None):
        self.behavior = behavior or HumanBehavior("off", speed=speed)
        self.speed = self.behavior.speed
        self.keyboard = KeyboardController()
        pyautogui.FAILSAFE = False  # Disable fail-safe for headless/RDP environments
        pyautogui.PAUSE = 0.05
        # Cache screen size for coordinate clamping
        self._screen_w, self._screen_h = pyautogui.size()
        # Window bounds — None until set_bounds() is called (unbounded)
        self._bounds = None
    
    def set_bounds(self, window_offset: tuple, title_bar_height: int,
                   viewport_width: int, viewport_height: int,
                   control_panel_top: int, allow_outside: bool = False):
        self._bounds = {
            'win_x': window_offset[0],
            'win_y': window_offset[1],
            'title_bar': title_bar_height,
            'vp_w': viewport_width,
            'vp_h': viewport_height,
            'cp_top': control_panel_top,
            'allow_outside': allow_outside,
        }

    def _clamp(self, x: int, y: int) -> tuple:
        """Clamp coordinates to screen bounds, and optionally to window/control-panel bounds.

        Respects allow_outside so DistractionAgent clicks (which call os.move_to/click directly)
        are not blocked from leaving the window. Logs a warning if coords are actually modified.
        """
        ox, oy = x, y
        x = max(0, min(x, self._screen_w - 1))
        y = max(0, min(y, self._screen_h - 1))
        if self._bounds is not None:
            b = self._bounds
            content_top = b['win_y'] + b['title_bar']
            cp_screen_top = content_top + b['cp_top']
            cp_screen_bottom = content_top + b['vp_h']
            win_left = b['win_x']
            win_right = b['win_x'] + b['vp_w']
            in_win_x = win_left <= x <= win_right
            if in_win_x and cp_screen_top <= y <= cp_screen_bottom:
                y = cp_screen_top - 1
            if not b['allow_outside']:
                x = max(win_left, min(x, win_right - 1))
                y = max(content_top, min(y, cp_screen_top - 1))
        if (x, y) != (ox, oy):
            print(f"   ⚠️  [OSController] clamped ({ox},{oy}) → ({x},{y})")
        return x, y

    def check_bounds(self, x: int, y: int) -> str:
        """Pre-flight bounds check for the main action pipeline. Always strict.

        Returns: 'ok' | 'control_panel' | 'outside_window' | 'off_screen'
        Never scrolls or corrects — callers decide the corrective action.
        Ignores allow_outside: the main pipeline should never intentionally
        land outside the window regardless of distraction mode.
        """
        if self._bounds is None:
            return 'ok'
        if x < 0 or y < 0 or x >= self._screen_w or y >= self._screen_h:
            return 'off_screen'
        b = self._bounds
        content_top = b['win_y'] + b['title_bar']
        cp_screen_top = content_top + b['cp_top']
        win_left = b['win_x']
        win_right = b['win_x'] + b['vp_w']
        if win_left <= x <= win_right and y >= cp_screen_top:
            return 'control_panel'
        if x < win_left or x > win_right or y < content_top or y >= cp_screen_top:
            return 'outside_window'
        return 'ok'
    
    @staticmethod
    def _without_global_pause(callable_obj, *args, **kwargs):
        """Call a pyautogui function without its implicit global pause."""
        try:
            return callable_obj(*args, _pause=False, **kwargs)
        except TypeError:
            return callable_obj(*args, **kwargs)

    def move_to(self, x: int, y: int, duration: float = 0.5, mouse_speed=None):
        x, y = self._clamp(x, y)
        if not self.behavior.enabled:
            pyautogui.moveTo(x, y, duration=duration / self.speed)
            return

        start = pyautogui.position()
        for path_x, path_y, step_duration in self.behavior.mouse_path(
            (int(start[0]), int(start[1])),
            (x, y),
            duration=duration,
            mouse_speed=mouse_speed,
        ):
            path_x, path_y = self._clamp(path_x, path_y)
            self._without_global_pause(
                pyautogui.moveTo,
                path_x,
                path_y,
                duration=step_duration,
            )
    
    def click(self, x: int = None, y: int = None):
        if x is not None and y is not None:
            x, y = self._clamp(x, y)
            pyautogui.click(x, y)
        else:
            pyautogui.click()
    
    def type_text(
        self,
        text: str,
        interval: float = 0.05,
        typing_speed=None,
        password: bool = False,
    ):
        if not self.behavior.enabled:
            pyautogui.typewrite(text, interval=interval / self.speed)
            return

        writer = getattr(pyautogui, "write", pyautogui.typewrite)

        def write(value: str):
            self._without_global_pause(writer, value)

        self.behavior.type_text(
            text,
            typing_speed=typing_speed,
            password=password,
            write=write,
            backspace=lambda: self.press_key("backspace"),
        )

    def clear_field(self):
        """Select-all then delete so typing replaces any existing field contents."""
        modifier = "ctrl" if platform.system() == "Windows" else "command"
        self._without_global_pause(pyautogui.hotkey, modifier, "a")
        pause = 0.05 / max(float(self.speed), 0.01)
        sleep_fn = getattr(self.behavior, "sleep_fn", None)
        if callable(sleep_fn):
            sleep_fn(pause)
        else:
            time.sleep(pause)
        self.press_key("backspace")
    
    def press_key(self, key: str):
        key_map = {
            'tab': Key.tab,
            'enter': Key.enter,
            'escape': Key.esc,
            'backspace': Key.backspace,
            'delete': Key.delete,
            'home': Key.home,
            'end': Key.end,
            'down': Key.down,
            'up': Key.up,
            'pagedown': Key.page_down,
            'pageup': Key.page_up,
            'page_down': Key.page_down,
            'page_up': Key.page_up,
        }
        k = key_map.get(key.lower(), key)
        self.keyboard.press(k)
        self.keyboard.release(k)

    def select_option(self, option_index: int, has_placeholder: bool = True):
        """Choose a native select option by index without typing its label."""
        self.press_key('home')
        steps = max(0, int(option_index)) + (1 if has_placeholder else 0)
        for _ in range(steps):
            self.press_key('down')
        self.press_key('enter')

    def scroll(self, ticks: int):
        for amount, pause in self.behavior.scroll_plan(ticks):
            if self.behavior.enabled:
                self._without_global_pause(pyautogui.scroll, amount)
            else:
                pyautogui.scroll(amount)
            if pause:
                self.behavior.sleep_fn(pause)

    def scroll_raw(self, ticks: int):
        """Apply a single wheel burst without humanized chunking (element discovery)."""
        amount = int(ticks)
        if amount == 0:
            return
        self._without_global_pause(pyautogui.scroll, amount)

    def page_scroll(self, direction: str):
        """Move by roughly one viewport using PageDown/PageUp."""
        key = "pagedown" if direction == "down" else "pageup"
        self.press_key(key)

    def mouse_down(self, x: int = None, y: int = None):
        if x is not None and y is not None:
            x, y = self._clamp(x, y)
            pyautogui.moveTo(x, y)
        pyautogui.mouseDown()

    def mouse_up(self, x: int = None, y: int = None):
        if x is not None and y is not None:
            pyautogui.moveTo(x, y)
        pyautogui.mouseUp()
