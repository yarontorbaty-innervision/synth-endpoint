# =============================================================================
# Verified Orchestrator
# =============================================================================
class VerifiedOrchestrator:
    def __init__(self, workflow: dict, app_url: str, speed: float = 1.0,
                 provider: str = "local", api_key: str = None, max_retries: int = 3,
                 screenshots_dir: str = None,
                 distractions: bool = False, distraction_freq: float = 0.2,
                 smart_distractions: bool = False, behavior_profile: str = None,
                 behavior_seed=None, no_typos: bool = False):
        self.workflow = workflow
        self.app_url = app_url.rstrip('/')
        self.behavior = HumanBehavior.from_workflow(
            workflow,
            profile=behavior_profile,
            seed=behavior_seed,
            speed=speed,
            no_typos=no_typos,
        )
        self.speed = self.behavior.speed
        self.max_retries = max_retries
        
        # Use temp directory if not specified (avoids read-only filesystem in packaged apps)
        if screenshots_dir is None:
            import tempfile
            screenshots_dir = os.path.join(tempfile.gettempdir(), 'synth-screenshots')
        self.screenshots_dir = screenshots_dir
        
        self.os = OSController(self.speed, self.behavior)
        self.verifier = VLMVerifier(provider, api_key)
        self.client = httpx.AsyncClient(timeout=10.0)
        self.window_offset = (0, 0)
        self.title_bar_height = 28  # Default, will be updated from app
        self.viewport_width = 1200   # Default, will be updated from app
        self.viewport_height = 800   # Default, will be updated from app
        self.control_panel_top = self.viewport_height  # Default: bottom of viewport
        self.content_bounds = None
        self.screen_width, self.screen_height = pyautogui.size()
        
        # Distraction agent
        self.distractor = None
        if distractions:
            self.distractor = DistractionAgent(
                self.os, frequency=distraction_freq,
                smart=smart_distractions, vlm=self.verifier if smart_distractions else None,
                seed=derive_behavior_seed(self.behavior.seed, "distractions"),
            )
        
        os.makedirs(screenshots_dir, exist_ok=True)
        self.stats = {"total": 0, "success": 0, "failed": 0, "retried": 0, "distractions": 0}
        self.session_log = []
        self.session_start = datetime.now().isoformat()
        self._active_workflow_action_id = None
        self._scroll_down_sign = -1  # pyautogui convention; auto-calibrated on first scroll
    
    async def connect(self, max_retries: int = 10, delay: float = 1.0):
        """Connect to the Electron app with retries."""
        for attempt in range(max_retries):
            try:
                resp = await self.client.get(f"{self.app_url}/status")
                data = resp.json()
                if not data.get('ready'):
                    raise Exception("App not ready")
                if data.get('window'):
                    self.window_offset = (data['window'].get('x', 0), data['window'].get('y', 0))
                print(f"   ✓ Connected on attempt {attempt + 1}")
                return
            except Exception as e:
                if attempt < max_retries - 1:
                    print(f"   Retry {attempt + 1}/{max_retries}: {e}")
                    await asyncio.sleep(delay)
                else:
                    raise Exception(f"All connection attempts failed: {e}")
    
    def _normalize_bbox(self, elem: dict) -> dict:
        return _normalize_element_bbox(
            elem, self.window_offset, self.title_bar_height,
            self.screen_width, self.screen_height,
        )

    def _visible_elements_list(self, elements: dict) -> list[dict]:
        return [
            {"id": eid, **self._normalize_bbox(elem)}
            for eid, elem in elements.items()
            if elem.get('visible', True)
        ]

    async def _before_action(self, action: dict, *, retry: bool = False):
        delay = self.behavior.before_action_delay(action, retry=retry)
        if delay:
            await asyncio.sleep(delay)

    async def _move_for_action(
        self,
        x: int,
        y: int,
        action: dict,
        *,
        before_click: bool = False,
        retry: bool = False,
    ):
        self.os.move_to(
            x,
            y,
            0.3,
            mouse_speed=action.get('mouse_speed'),
        )
        if before_click:
            hover_delay = self.behavior.hover_delay(retry=retry)
            if hover_delay:
                await asyncio.sleep(hover_delay)

    async def focus_window(self):
        await self.client.post(f"{self.app_url}/focus-window")
        await asyncio.sleep(0.3)
    
    async def get_elements(self) -> dict:
        resp = await self.client.get(f"{self.app_url}/elements")
        data = resp.json()
        # Update window offset, title bar height, and viewport size
        if data.get('window'):
            self.window_offset = (data['window'].get('x', 0), data['window'].get('y', 0))
            self.title_bar_height = data['window'].get('titleBarHeight', 28)
            self.viewport_width = data['window'].get('innerWidth', self.viewport_width)
            self.viewport_height = data['window'].get('innerHeight', self.viewport_height)
            self.control_panel_top = data['window'].get('controlPanelTop', self.viewport_height)
            self.content_bounds = data['window'].get('contentBounds')
            self.os.set_bounds(
                self.window_offset, self.title_bar_height,
                self.viewport_width, self.viewport_height,
                self.control_panel_top,
                allow_outside=bool(self.distractor),
            )
        return data
    
    async def navigate_to(self, screen_id: str):
        await self.client.post(f"{self.app_url}/navigate/{screen_id}")
        await asyncio.sleep(0.3)
    
    async def _get_scroll_info(self) -> dict:
        """Query the Electron renderer for scroll position diagnostics."""
        try:
            resp = await self.client.get(f"{self.app_url}/scroll-position", timeout=2.0)
            return resp.json()
        except Exception:
            return {}

    async def _defocus(self):
        """Defocus at a renderer-reported point inside the content pane."""
        anchor = _content_scroll_anchor(
            self.window_offset,
            self.title_bar_height,
            self.viewport_width,
            self.control_panel_top,
            self.content_bounds,
        )
        if anchor is None:
            print("   ⚠️  Cannot scroll: live content-pane bounds are unavailable")
            return False
        anchor_x, anchor_y = anchor
        self.os.click(anchor_x, anchor_y)
        await asyncio.sleep(0.1)
        return True

    def _scroll_amount(self, direction: str, magnitude: int = 3) -> int:
        """Return the pyautogui.scroll() argument for the given direction."""
        if direction == 'down':
            return self._scroll_down_sign * magnitude
        return -self._scroll_down_sign * magnitude

    async def _scroll_into_view(self, element_id: str) -> bool:
        """Ask the renderer to scroll ``element_id`` into view via DOM API."""
        try:
            resp = await self.client.post(
                f"{self.app_url}/scroll-into-view/{element_id}",
                timeout=2.0,
            )
            data = resp.json()
            return bool(data.get("ok"))
        except Exception:
            return False

    async def _fill_element(self, element_id: str, value: str) -> bool:
        """Set an input value through the control API (used for date fields)."""
        try:
            resp = await self.client.post(
                f"{self.app_url}/fill/{element_id}",
                json={"value": value},
                timeout=2.0,
            )
            data = resp.json()
            return bool(data.get("ok"))
        except Exception:
            return False

    async def _discovery_scroll(self, direction: str) -> tuple[int, int]:
        """Fractional viewport scroll used when hunting for clipped targets.

        Full PageDown/PageUp can jump past mid-page controls on short pages
        (scrollY 0→max in one step). Prefer a raw wheel burst sized from
        clientHeight, then fall back to page keys if nothing moved.
        """
        scroll_before = await self._get_scroll_info()
        sy_before = int(scroll_before.get('scrollY', 0) or 0)
        client_h = int(scroll_before.get('clientHeight', 800) or 800)
        magnitude = max(4, min(12, max(1, client_h // 100)))
        self.os.scroll_raw(self._scroll_amount(direction, magnitude=magnitude))
        await asyncio.sleep(0.2)
        scroll_after = await self._get_scroll_info()
        sy_after = int(scroll_after.get('scrollY', 0) or 0)
        if sy_after == sy_before:
            self.os.page_scroll(direction)
            await asyncio.sleep(0.2)
            scroll_after = await self._get_scroll_info()
            sy_after = int(scroll_after.get('scrollY', 0) or 0)
        return sy_before, sy_after

    async def ensure_element_visible(self, element_id: str, elements: dict) -> dict:
        """Scroll until the target element is within the visible viewport.
        
        The safe zone excludes the fixed control panel at the bottom (~60px).
        Log panel starts hidden so we only reserve space for the control bar.
        Returns the refreshed elements dict after any scrolling.
        """
        safe_bottom = self.control_panel_top
        max_scrolls = 12
        for scroll_num in range(max_scrolls):
            elem = elements.get(element_id)
            if not elem:
                return elements
            cy = elem['centerY']
            if 0 <= cy <= safe_bottom:
                return elements
            # Anchor inside content padding before page/wheel input; never leave the
            # pointer over sidebar chrome or form controls.
            if not await self._defocus():
                return elements
            direction = 'down' if cy > safe_bottom else 'up'
            sy_before, sy_after = await self._discovery_scroll(direction)
            # Auto-calibrate: if scroll went the wrong way, flip sign and retry
            went_wrong = (direction == 'down' and sy_after < sy_before) or \
                         (direction == 'up' and sy_after > sy_before)
            if went_wrong and sy_before != sy_after:
                self._scroll_down_sign *= -1
                print(f"   🔄 Scroll direction inverted (natural scrolling detected)")
                sy_before, sy_after = await self._discovery_scroll(direction)
            active = (await self._get_scroll_info()).get('activeElement', '?')
            print(f"   📜 Scroll {direction} to reach {element_id} (cy={cy}, safe={safe_bottom}) "
                  f"scrollY: {sy_before}→{sy_after} active={active}")
            self.session_log.append({
                "timestamp": datetime.now().isoformat(),
                "event": "action",
                "action_type": "SCROLL",
                "direction": direction,
                "target": element_id,
                "workflow_action_id": (
                    getattr(self, "_active_workflow_action_id", None)
                    or f"implicit-scroll:{element_id}"
                ),
                "element_cy": cy,
                "safe_bottom": safe_bottom,
                "scroll_iteration": scroll_num + 1,
                "elements": self._visible_elements_list(elements),
            })
            state = await self.get_elements()
            elements = state.get('elements', {})
        return elements
    
    async def get_screen_text(self) -> dict:
        """Fetch current screen text from app (for OCR ground truth). Returns {} on failure."""
        try:
            resp = await self.client.get(f"{self.app_url}/screen-text")
            return resp.json()
        except Exception:
            return {}
    
    async def execute_recovery(self, recovery: str) -> bool:
        print(f"   🔧 Recovery: {recovery}")
        try:
            if recovery == Recovery.FOCUS_WINDOW:
                await self.focus_window()
            elif recovery in (Recovery.DISMISS_DIALOG, Recovery.PRESS_ESCAPE):
                self.os.press_key("escape")
            elif recovery == Recovery.PRESS_ENTER:
                self.os.press_key("enter")
            elif recovery == Recovery.SCROLL_DOWN:
                self.os.scroll(-3)
            elif recovery == Recovery.SCROLL_UP:
                self.os.scroll(3)
            elif recovery == Recovery.WAIT:
                await asyncio.sleep(2.0)
            await asyncio.sleep(0.3)
            return True
        except Exception as e:
            print(f"   ❌ Recovery failed: {e}")
            return False
    
    def capture(self, name: str) -> Optional[Image.Image]:
        """Capture screenshot. Returns None if screen capture fails (permissions)."""
        _, image = _capture_screenshot(self.screenshots_dir, name)
        return image
    
    async def _click_and_capture(self) -> tuple[str, dict]:
        """Click and capture (timestamp, ground_truth) mirroring production timing.

        Production screen-capture-desktop records clickUnixMs ~100ms after the
        physical click (post-AppleScript context lookup), then captures the JPEG
        frame later showing post-click screen state.
        """
        self.os.click()
        await asyncio.sleep(0.1)  # ~AppleScript round-trip
        ts = datetime.now().isoformat()
        gt = await self.get_screen_text()
        return ts, gt

    async def _type_and_capture(
        self,
        text: str,
        action: dict,
        *,
        password: bool = False,
        target: str = "",
        pre_type_ground_truth: dict | None = None,
    ) -> tuple[str, dict, bool]:
        """Clear, type text, and capture (timestamp, ground_truth, success).

        Always clears the focused field first so existing values are replaced
        rather than appended. When ``target`` is set, success requires the
        renderer ground-truth value to equal the typed text exactly.
        Native date inputs are filled via the control API because OS typing
        into Chromium ``input[type=date]`` is unreliable.
        """
        expected = str(text)
        if target and is_date_action(getattr(self, "workflow", {}) or {}, action, target):
            print(f"   📅 Filling date control {target!r} with {expected!r}")
            filled = await self._fill_element(target, expected)
            self.os.press_key('tab')
            await asyncio.sleep(0.15)
            ts = datetime.now().isoformat()
            gt = await self.get_screen_text()
            await asyncio.sleep(0.5 / self.speed)
            ok = filled and _ground_truth_has_value(gt, target, expected)
            return ts, gt, ok
        if target and pre_type_ground_truth is not None and _field_has_existing_value(
            pre_type_ground_truth,
            target,
        ):
            existing = _ground_truth_element_value(pre_type_ground_truth, target)
            print(
                f"   🧹 Clearing existing value {existing!r} before typing "
                f"{'<password>' if password else expected!r}"
            )
        self.os.clear_field()
        await asyncio.sleep(0.05 / max(self.speed, 0.01))
        self.os.type_text(
            expected,
            typing_speed=action.get('typing_speed'),
            password=password,
        )
        self.os.press_key('tab')
        await asyncio.sleep(0.15)
        ts = datetime.now().isoformat()
        gt = await self.get_screen_text()
        await asyncio.sleep(0.5 / self.speed)
        if not target:
            return ts, gt, True
        return ts, gt, _ground_truth_has_value(gt, target, expected)

    async def _select_and_capture(
        self,
        target: str,
        expected_value: str,
        option_index: int,
    ) -> tuple[str, dict, bool]:
        """Select by native option index and confirm the renderer's exact value."""
        self.os.click()
        await asyncio.sleep(0.1)
        self.os.select_option(option_index)
        self.os.press_key('tab')
        await asyncio.sleep(0.15)
        ts = datetime.now().isoformat()
        gt = await self.get_screen_text()
        return ts, gt, _ground_truth_has_value(gt, target, expected_value)

    async def execute_verified(
        self,
        action: dict,
        elements: dict,
        workflow_action_id: str | None = None,
    ) -> tuple[bool, list[dict]]:
        action_type = (action.get('type') or '').lower()
        target = action.get('target_element_id') or action.get('element_id')
        workflow_action_id = str(
            workflow_action_id
            or action.get('id')
            or (
                f"{action.get('screen_id') or action.get('screen') or 'unknown'}:"
                f"{action_type or 'unknown'}:{target or action.get('target_screen_id') or 'none'}"
            )
        )
        self._active_workflow_action_id = workflow_action_id
        self.stats["total"] += 1
        events: list[dict] = []

        def finish(success: bool, action_events: list[dict]) -> tuple[bool, list[dict]]:
            for event in action_events:
                event["workflow_action_id"] = workflow_action_id
            return success, action_events

        for attempt in range(self.max_retries + 1):
            # Ensure target is scrolled into the visible viewport, then resolve coords
            x, y = None, None
            if target and target in elements:
                elements = await self.ensure_element_visible(target, elements)
                if target in elements:
                    elem = elements[target]
                    x = self.window_offset[0] + elem['centerX']
                    y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
            elif target and target not in elements:
                # Element clipped out of viewport entirely — DOM scrollIntoView, then hunt
                scroll_info = await self._get_scroll_info()
                print(f"   🔍 [{target}] not in elements (have {len(elements)}) "
                      f"scrollY={scroll_info.get('scrollY', '?')} scrollable={scroll_info.get('scrollable', '?')} "
                      f"scrollH={scroll_info.get('scrollHeight', '?')} clientH={scroll_info.get('clientHeight', '?')}")
                if await self._scroll_into_view(target):
                    await asyncio.sleep(0.15)
                    state = await self.get_elements()
                    elements = state.get('elements', {})
                    if target in elements:
                        elements = await self.ensure_element_visible(target, elements)
                        if target in elements:
                            elem = elements[target]
                            x = self.window_offset[0] + elem['centerX']
                            y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
                            print(f"   📜 Found {target} via scroll-into-view")
                direction = 'down'
                for scroll_try in range(12):
                    if x is not None:
                        break
                    if not await self._defocus():
                        break
                    sy_before, sy_after = await self._discovery_scroll(direction)
                    if direction == 'down' and sy_after < sy_before and sy_before != sy_after:
                        self._scroll_down_sign *= -1
                        print(f"   🔄 Scroll direction inverted (natural scrolling detected)")
                        sy_before, sy_after = await self._discovery_scroll(direction)
                    if sy_after == sy_before:
                        direction = 'up' if direction == 'down' else 'down'
                    active = (await self._get_scroll_info()).get('activeElement', '?')
                    print(f"   🔍 scroll-to-find [{target}] try {scroll_try+1}/12: "
                          f"scrollY {sy_before}→{sy_after} dir={direction} active={active}")
                    state = await self.get_elements()
                    elements = state.get('elements', {})
                    if target in elements:
                        elements = await self.ensure_element_visible(target, elements)
                        if target in elements:
                            elem = elements[target]
                            x = self.window_offset[0] + elem['centerX']
                            y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
                            print(f"   📜 Found {target} after {scroll_try + 1} scroll(s)")
                        break
            if x is None and y is None and action.get('x') is not None and action.get('y') is not None:
                x = self.window_offset[0] + action['x']
                y = self.window_offset[1] + action['y'] + self.title_bar_height

            await self._before_action(action, retry=attempt > 0)
            
            # Handle wait (auto-success, no coordinates needed)
            if action_type == 'wait':
                duration_ms = action.get('duration') or 1000
                wait_seconds = duration_ms / 1000.0
                if self.behavior.enabled:
                    wait_seconds = self.behavior.bounded_delay(wait_seconds, 5.0)
                await asyncio.sleep(wait_seconds)
                print(f"   ⏳ Waiting {duration_ms}ms")
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["success"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "wait", "target": target or ""}]
                return finish(True, events)
            # Handle navigate (no coordinates needed)
            if action_type == 'navigate':
                target_sid = action.get('target_screen_id')
                if target_sid:
                    print(f"   🔀 Navigating to {target_sid}")
                    await self.navigate_to(target_sid)
                    await asyncio.sleep(0.3 / self.speed)
                    ts = datetime.now().isoformat()
                    gt = await self.get_screen_text()
                    self.stats["success"] += 1
                    events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "navigate", "target": target_sid}]
                    return finish(True, events)
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                print(f"   ⚠️  Navigate with no target_screen_id")
                self.stats["failed"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "navigate", "target": ""}]
                return finish(False, events)

            # Handle explicit wheel actions without requiring coordinates
            if action_type == 'scroll':
                if not await self._defocus():
                    ts = datetime.now().isoformat()
                    gt = await self.get_screen_text()
                    self.stats["failed"] += 1
                    events = [{
                        "timestamp": ts,
                        "ground_truth_text": gt,
                        "action_type": "scroll",
                        "target": target or "",
                    }]
                    return finish(False, events)
                ticks = self.behavior.normalize_scroll_amount(action)
                print(f"   📜 Scrolling {ticks:+d} wheel tick(s)")
                self.os.scroll(ticks)
                await asyncio.sleep(self.behavior.bounded_delay(0.15, 0.3))
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["success"] += 1
                events = [{
                    "timestamp": ts,
                    "ground_truth_text": gt,
                    "action_type": "scroll",
                    "target": target or "",
                }]
                return finish(True, events)
            
            # Pre-flight bounds check — corrective action before any mouse movement
            if x is not None and y is not None:
                zone = self.os.check_bounds(x, y)
                if zone == 'control_panel':
                    # Element is obscured by the control panel — try scrolling it into view
                    if target:
                        elements = await self.ensure_element_visible(target, elements)
                        if target in elements:
                            elem = elements[target]
                            x = self.window_offset[0] + elem['centerX']
                            y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
                    if self.os.check_bounds(x, y) == 'control_panel':
                        print(f"   ⚠️  [{target}] still in control panel zone after scroll")
                elif zone == 'outside_window':
                    # Stale window position — refocus and re-query before acting
                    print(f"   ⚠️  [{target or action_type}] coords ({x},{y}) outside window — refocusing")
                    await self.focus_window()
                    state = await self.get_elements()
                    elements = state.get('elements', {})
                    if target and target in elements:
                        elem = elements[target]
                        x = self.window_offset[0] + elem['centerX']
                        y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
                elif zone == 'off_screen':
                    print(f"   ⚠️  Skipping: coords ({x},{y}) are off-screen")
                    ts = datetime.now().isoformat()
                    gt = await self.get_screen_text()
                    self.stats["failed"] += 1
                    return finish(False, [{
                        "timestamp": ts,
                        "ground_truth_text": gt,
                        "action_type": action_type,
                        "target": target or "",
                    }])

            # Handle type actions — emit click event + type event when focus click present
            if action_type in ('type', 'input', 'text_input'):
                text = action.get('value') or action.get('text', 'test')
                password = is_password_action(self.workflow, action, target)
                events = []
                if x is not None and y is not None:
                    await self._move_for_action(
                        x,
                        y,
                        action,
                        before_click=True,
                        retry=attempt > 0,
                    )
                    click_ts, click_gt = await self._click_and_capture()
                    display_text = "<password>" if password else text
                    print(f"   ⌨️  Typing at ({x},{y}): {display_text}")
                    events.append({"timestamp": click_ts, "ground_truth_text": click_gt, "action_type": "CLICK", "target": target or "input"})
                else:
                    display_text = "<password>" if password else text
                    print(f"   ⚠️  Cannot type '{display_text}': target '{target}' not found")
                    ts = datetime.now().isoformat()
                    gt = await self.get_screen_text()
                    self.stats["failed"] += 1
                    return finish(False, [{
                        "timestamp": ts,
                        "ground_truth_text": gt,
                        "action_type": action.get('type', 'type'),
                        "target": target or "",
                        "value": text,
                    }])
                type_ts, type_gt, type_ok = await self._type_and_capture(
                    text,
                    action,
                    password=password,
                    target=target or "",
                    pre_type_ground_truth=click_gt,
                )
                events.append({"timestamp": type_ts, "ground_truth_text": type_gt, "action_type": action.get('type', 'type'), "target": target or "", "value": text})
                if not type_ok:
                    print(
                        f"   ⚠️  Type ground truth did not equal "
                        f"{'<password>' if password else text!r}"
                    )
                    self.stats["failed"] += 1
                    return finish(False, events)
                # Verify typing (skip if screenshot fails)
                screenshot = self.capture(target or 'type')
                if screenshot is None:
                    print(f"   ✅ Assumed success (no screenshot)")
                    self.stats["success"] += 1
                    return finish(True, events)
                success, confidence, _ = await self.verifier.verify(
                    screenshot,
                    "Entered password text" if password else f"Typed '{text[:20]}...'",
                    "Text should be entered",
                )
                if success:
                    print(f"   ✅ Verified ({confidence:.0%})")
                    self.stats["success"] += 1
                    return finish(True, events)
                self.stats["failed"] += 1
                return finish(False, events)

            if action_type == 'select':
                value, option_index, select_error = _select_action_details(
                    self.workflow,
                    action,
                    target or "",
                )
                if select_error:
                    print(f"   ⚠️  Cannot select: {select_error}")
                    ts = datetime.now().isoformat()
                    gt = await self.get_screen_text()
                    self.stats["failed"] += 1
                    return finish(
                        False,
                        [{
                            "timestamp": ts,
                            "ground_truth_text": gt,
                            "action_type": "select",
                            "target": target or "",
                            "value": action.get("value"),
                        }],
                    )
                if x is None or y is None:
                    print(f"   ⚠️  Cannot select: target '{target}' not found")
                    ts = datetime.now().isoformat()
                    gt = await self.get_screen_text()
                    self.stats["failed"] += 1
                    return finish(
                        False,
                        [{
                            "timestamp": ts,
                            "ground_truth_text": gt,
                            "action_type": "select",
                            "target": target or "",
                            "value": value,
                        }],
                    )

                print(f"   ▾ Selecting {value!r} at ({x}, {y})")
                await self._move_for_action(
                    x,
                    y,
                    action,
                    before_click=True,
                    retry=attempt > 0,
                )
                ts, gt, selected = await self._select_and_capture(
                    target or "",
                    value,
                    option_index,
                )
                events = [{
                    "timestamp": ts,
                    "ground_truth_text": gt,
                    "action_type": "select",
                    "target": target or "",
                    "value": value,
                }]
                if selected:
                    print(f"   ✅ Selected {value!r} (ground truth confirmed)")
                    self.stats["success"] += 1
                    return finish(True, events)
                if attempt < self.max_retries:
                    print(
                        f"   🔄 Select ground truth mismatch; retry "
                        f"{attempt + 1}/{self.max_retries}"
                    )
                    self.stats["retried"] += 1
                    continue
                print(f"   ⚠️  Select ground truth did not equal {value!r}")
                self.stats["failed"] += 1
                return finish(False, events)
            
            # For non-type actions, coordinates are required
            if x is None or y is None:
                print(f"   ⚠️  No coordinates for action (element='{target}', x/y missing)")
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["failed"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": action_type, "target": target or ""}]
                return finish(False, events)

            # Execute action (click / button_click / submit)
            if action_type in ('click', 'button_click', 'submit'):
                print(f"   🖱️  Click at ({x}, {y})")
                await self._move_for_action(
                    x,
                    y,
                    action,
                    before_click=True,
                    retry=attempt > 0,
                )
                ts, gt = await self._click_and_capture()
                expected_screen = _action_navigation_target(action)
                if expected_screen:
                    # Renderer navigates ~160ms after a successful control click.
                    await asyncio.sleep(0.25 / max(self.speed, 0.01))
                    gt = await self.get_screen_text()
                    ts = datetime.now().isoformat()
                    if not _navigation_click_succeeded(gt, expected_screen):
                        current_screen = _ground_truth_screen_id(gt)
                        print(
                            "   ⚠️  Navigation click did not reach "
                            f"{expected_screen!r} (still on {current_screen!r})"
                        )
                        self.stats["failed"] += 1
                        events = [{
                            "timestamp": ts,
                            "ground_truth_text": gt,
                            "action_type": action_type,
                            "target": target or "",
                            "value": expected_screen,
                        }]
                        return finish(False, events)
                    print(f"   ✅ Navigated to {expected_screen!r}")
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": action_type, "target": target or ""}]

            elif action_type == 'hover':
                print(f"   👆 Hover at ({x}, {y})")
                await self._move_for_action(
                    x,
                    y,
                    action,
                    retry=attempt > 0,
                )
                await asyncio.sleep(0.5 / self.speed)
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["success"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "HOVER", "target": target or ""}]
                return finish(True, events)

            elif action_type == 'drag':
                value = action.get('value') or '75'
                print(f"   ↔️  Drag at ({x}, {y}) to value {value}")
                await self._move_for_action(
                    x,
                    y,
                    action,
                    retry=attempt > 0,
                )
                await asyncio.sleep(0.1)
                drag_offset = int(float(value)) - 50
                self.os.mouse_down()
                self.os.move_to(
                    x + drag_offset,
                    y,
                    0.3,
                    mouse_speed=action.get('mouse_speed'),
                )
                self.os.mouse_up()
                await asyncio.sleep(0.2)
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["success"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "DRAG", "target": target or "", "value": value}]
                return finish(True, events)

            await asyncio.sleep(0.3 / self.speed)
            
            # Verify (skip if screenshot fails)
            screenshot = self.capture(target or 'action')
            if screenshot is None:
                print(f"   ✅ Assumed success (no screenshot)")
                self.stats["success"] += 1
                return finish(True, events)

            success, confidence, recovery = await self.verifier.verify(
                screenshot,
                f"Performed {action_type} on {target}",
                f"Action on {target} should succeed"
            )
            
            if success:
                print(f"   ✅ Verified ({confidence:.0%})")
                self.stats["success"] += 1
                return finish(True, events)
            else:
                print(f"   ⚠️  Verification failed")
                if recovery and recovery != Recovery.SKIP:
                    await self.execute_recovery(recovery)
                    self.stats["retried"] += 1
                elif recovery == Recovery.SKIP:
                    print(f"   ⏭️  Skipping")
                    self.stats["failed"] += 1
                    return finish(False, events)

                if attempt < self.max_retries:
                    print(f"   🔄 Retry {attempt + 1}/{self.max_retries}")
        
        self.stats["failed"] += 1
        return finish(False, events)
    
    async def play(self):
        screens = self.workflow.get('screens', [])
        actions = self.workflow.get('actions', [])
        iterations = self.workflow.get('iterations', 1)
        
        # Setup distractions if enabled
        if self.distractor:
            await self.distractor.setup(
                self.workflow.get('name', 'Workflow'),
                self.workflow.get('description', '')
            )
        
        total_screens = len(screens) * iterations
        screen_num = 0
        
        for iteration in range(iterations):
            if iterations > 1:
                print(f"\n🔄 Iteration {iteration + 1}/{iterations}")
            
            for i, screen in enumerate(screens):
                screen_num += 1
                screen_id = _screen_id(screen)
                screen_name = _screen_name(screen)
                print(f"\n📺 Screen {screen_num}/{total_screens}: {screen_name}")
                
                state = await self.get_elements()
                if state.get('screen') != screen_id:
                    await self.navigate_to(screen_id)
                    await asyncio.sleep(0.2)
                    state = await self.get_elements()
                
                ground_truth_text = await self.get_screen_text()
                elements = state.get('elements', {})
                screen_screenshot, _ = _capture_screenshot(
                    self.screenshots_dir,
                    screen_id,
                    getattr(self, "app_url", None),
                )
                self.session_log.append({
                    "timestamp": datetime.now().isoformat(),
                    "event": "screen",
                    "screen_id": screen_id,
                    "screen_name": screen_name,
                    "iteration": iteration + 1,
                    "screen_index": i + 1,
                    "ground_truth_text": ground_truth_text,
                    "screenshot": os.path.basename(screen_screenshot) if screen_screenshot else None,
                    "elements": self._visible_elements_list(elements),
                })
                
                screen_actions = [a for a in actions if (a.get('screen_id') or a.get('screen')) == screen_id]
                
                for action_index, action in enumerate(screen_actions):
                    # Check for pause (cross-platform)
                    await check_pause()
                    workflow_action_id = str(
                        action.get('id') or f"{screen_id}:action:{action_index + 1}"
                    )

                    success, action_events = await self.execute_verified(
                        action,
                        elements,
                        workflow_action_id,
                    )
                    for evt in action_events:
                        entry = {
                            "timestamp": evt["timestamp"],
                            "event": "action",
                            "screen_id": screen_id,
                            "screen_name": screen_name,
                            "action_type": evt["action_type"],
                            "target": evt["target"],
                            "workflow_action_id": evt["workflow_action_id"],
                            "success": success,
                            "iteration": iteration + 1,
                            "screen_index": i + 1,
                            "ground_truth_text": evt["ground_truth_text"],
                        }
                        if "value" in evt:
                            entry["value"] = evt["value"]
                        if evt.get("target") and evt["target"] in elements:
                            entry.update(self._normalize_bbox(elements[evt["target"]]))
                        entry["elements"] = self._visible_elements_list(elements)
                        self.session_log.append(entry)
                    
                    # Maybe do a distraction after action
                    if self.distractor and self.distractor.should_distract():
                        await self.distractor.perform_distraction()
                        self.stats["distractions"] += 1
                        # Re-focus main app
                        await self.focus_window()
                
                # Maybe distract between screens
                if self.distractor and screen_num < total_screens and self.distractor.should_distract():
                    await self.distractor.perform_distraction()
                    self.stats["distractions"] += 1
                    await self.focus_window()
    
    def save_session_log(self) -> Optional[str]:
        """Write session log (screens and actions by timestamp) to JSON. Returns path or None."""
        if not self.session_log:
            return None
        try:
            ended_at = datetime.now().isoformat()
            log_path = os.path.join(
                self.screenshots_dir,
                f"session_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            )
            with open(log_path, "w") as f:
                json.dump({
                    "workflow_name": self.workflow.get("name", "Workflow"),
                    "started_at": self.session_start,
                    "ended_at": ended_at,
                    "screenshots_dir": self.screenshots_dir,
                    "display": {
                        "screen_width": self.screen_width,
                        "screen_height": self.screen_height,
                        "viewport_width": self.viewport_width,
                        "viewport_height": self.viewport_height,
                    },
                    "stats": self.stats,
                    "events": self.session_log,
                }, f, indent=2)
            return log_path
        except Exception as e:
            print(f"   ⚠️  Could not save session log: {e}")
            return None
    
    def print_summary(self):
        print("\n" + "=" * 50)
        print("📊 SESSION SUMMARY")
        print("=" * 50)
        print(f"   Total actions: {self.stats['total']}")
        print(f"   ✅ Successful: {self.stats['success']}")
        print(f"   ❌ Failed: {self.stats['failed']}")
        print(f"   🔄 Retried: {self.stats['retried']}")
        if self.stats.get('distractions', 0) > 0:
            print(f"   💭 Distractions: {self.stats['distractions']}")
        if self.stats['total'] > 0:
            rate = self.stats['success'] / self.stats['total'] * 100
            print(f"   📈 Success rate: {rate:.1f}%")
        print(f"   📁 Screenshots: {self.screenshots_dir}")
        log_path = self.save_session_log()
        if log_path:
            print(f"   📄 Session log: {log_path}")
        print("=" * 50)
        
        if self.distractor:
            self.distractor.print_summary()
            self.distractor.save_log(self.screenshots_dir)
    
    def cleanup_screenshots(self, keep_failures: bool = True):
        """Remove screenshots after session. Optionally keep failure screenshots."""
        import glob
        files = glob.glob(os.path.join(self.screenshots_dir, "*.png"))
        removed = 0
        for f in files:
            if keep_failures and "_fail" in f:
                continue
            try:
                os.remove(f)
                removed += 1
            except:
                pass
        if removed:
            print(f"   🧹 Cleaned up {removed} screenshots")
