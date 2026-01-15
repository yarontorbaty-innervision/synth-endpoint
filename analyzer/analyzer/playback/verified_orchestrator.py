"""
Verified Orchestrator - Self-healing workflow playback with visual verification.

Uses VLM (Vision Language Model) to verify each action was executed correctly
by analyzing screen captures. Can retry failed actions and handle unexpected states.
"""

import asyncio
import base64
import io
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple

import httpx
import pyautogui
from PIL import Image

from .os_controller import OSController


@dataclass
class VerificationResult:
    """Result of a visual verification check."""
    success: bool
    confidence: float = 0.0
    message: str = ""
    error_detected: bool = False
    error_message: Optional[str] = None
    suggested_action: Optional[str] = None
    screenshot_path: Optional[str] = None
    recovery_action: Optional[str] = None  # What the agent should do to fix


class RecoveryAction:
    """Possible recovery actions the agent can take."""
    FOCUS_WINDOW = "focus_window"
    DISMISS_DIALOG = "dismiss_dialog"
    CLICK_OK = "click_ok"
    CLICK_CANCEL = "click_cancel"
    PRESS_ESCAPE = "press_escape"
    PRESS_ENTER = "press_enter"
    SCROLL_DOWN = "scroll_down"
    SCROLL_UP = "scroll_up"
    NAVIGATE_BACK = "navigate_back"
    NAVIGATE_FORWARD = "navigate_forward"
    WAIT = "wait"
    RETRY = "retry"
    SKIP = "skip"


@dataclass
class ActionResult:
    """Result of executing and verifying an action."""
    action: Dict[str, Any]
    executed: bool = False
    verified: bool = False
    verification: Optional[VerificationResult] = None
    retries: int = 0
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    duration_ms: int = 0


@dataclass
class AuditReport:
    """Complete audit trail of a workflow execution."""
    workflow_name: str
    started_at: str
    completed_at: Optional[str] = None
    total_actions: int = 0
    successful_actions: int = 0
    failed_actions: int = 0
    retried_actions: int = 0
    actions: List[ActionResult] = field(default_factory=list)
    screenshots_dir: Optional[str] = None


class VLMVerifier:
    """Verifies actions using Vision Language Models."""
    
    def __init__(
        self,
        provider: str = "local",  # "local" (moondream), "gemini", "openai"
        api_key: Optional[str] = None,
        model: str = "moondream"
    ):
        self.provider = provider
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        self.model = model
        self.client = httpx.AsyncClient(timeout=30.0)
        self.ollama_url = "http://localhost:11434"
    
    async def verify_action(
        self,
        screenshot: Image.Image,
        action_description: str,
        expected_result: str,
        check_for_errors: bool = True
    ) -> VerificationResult:
        """
        Verify an action was executed correctly by analyzing a screenshot.
        
        Args:
            screenshot: PIL Image of the current screen state
            action_description: What action was performed (e.g., "Clicked login button")
            expected_result: What should be visible (e.g., "Dashboard screen should appear")
            check_for_errors: Whether to look for error messages/dialogs
        """
        prompt = self._build_verification_prompt(
            action_description, expected_result, check_for_errors
        )
        
        try:
            if self.provider == "local":
                response = await self._verify_with_ollama(screenshot, prompt)
            elif self.provider == "gemini":
                response = await self._verify_with_gemini(screenshot, prompt)
            else:
                # Default to local
                response = await self._verify_with_ollama(screenshot, prompt)
            
            return self._parse_verification_response(response)
            
        except Exception as e:
            return VerificationResult(
                success=False,
                confidence=0.0,
                message=f"Verification error: {str(e)}"
            )
    
    def _build_verification_prompt(
        self,
        action_description: str,
        expected_result: str,
        check_for_errors: bool
    ) -> str:
        """Build the prompt for VLM verification."""
        prompt = f"""Analyze this screenshot to verify a UI action was executed correctly.

ACTION PERFORMED: {action_description}
EXPECTED RESULT: {expected_result}

Please analyze the screenshot and respond with a JSON object:
{{
    "success": true/false,  // Did the action appear to succeed?
    "confidence": 0.0-1.0,  // How confident are you? (1.0 = very confident)
    "observation": "...",   // What do you see in the screenshot?
    "error_detected": true/false,  // Is there an error message visible?
    "error_message": "..." or null,  // The error message text if any
    "suggested_action": "..." or null,  // Human-readable suggestion
    "recovery_action": "..." or null  // One of: focus_window, dismiss_dialog, click_ok, click_cancel, press_escape, press_enter, scroll_down, scroll_up, navigate_back, wait, retry, skip
}}

RECOVERY ACTIONS to suggest:
- "focus_window" - if the app window appears minimized or not in focus
- "dismiss_dialog" - if there's an unexpected popup/dialog blocking the UI
- "click_ok" - if there's an OK button that needs to be clicked
- "click_cancel" - if there's a Cancel button to dismiss something
- "press_escape" - if pressing Escape might close a dialog
- "press_enter" - if pressing Enter might confirm something
- "scroll_down" / "scroll_up" - if the target element might be out of view
- "navigate_back" - if we're on the wrong screen and need to go back
- "wait" - if the UI appears to be loading
- "retry" - if the action should simply be retried
- "skip" - if this action should be skipped

Focus on:
1. Is the expected UI state visible?
2. Are there any error dialogs, alerts, or warning messages?
3. Does the screen match what should appear after the action?
4. What corrective action would help fix the issue?

Respond ONLY with the JSON object, no other text."""

        return prompt
    
    async def _verify_with_ollama(
        self, 
        screenshot: Image.Image, 
        prompt: str
    ) -> str:
        """Verify using local Ollama with moondream/llava."""
        # Convert image to base64
        buffer = io.BytesIO()
        screenshot.save(buffer, format="PNG")
        image_base64 = base64.b64encode(buffer.getvalue()).decode()
        
        payload = {
            "model": self.model,
            "prompt": prompt,
            "images": [image_base64],
            "stream": False
        }
        
        response = await self.client.post(
            f"{self.ollama_url}/api/generate",
            json=payload
        )
        response.raise_for_status()
        
        return response.json().get("response", "")
    
    async def _verify_with_gemini(
        self,
        screenshot: Image.Image,
        prompt: str
    ) -> str:
        """Verify using Google Gemini."""
        if not self.api_key:
            raise ValueError("Gemini API key required")
        
        # Convert image to base64
        buffer = io.BytesIO()
        screenshot.save(buffer, format="PNG")
        image_base64 = base64.b64encode(buffer.getvalue()).decode()
        
        payload = {
            "contents": [{
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": "image/png",
                            "data": image_base64
                        }
                    }
                ]
            }],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 1024
            }
        }
        
        response = await self.client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
            headers={"X-goog-api-key": self.api_key},
            json=payload
        )
        response.raise_for_status()
        
        data = response.json()
        return data["candidates"][0]["content"]["parts"][0]["text"]
    
    def _parse_verification_response(self, response: str) -> VerificationResult:
        """Parse the VLM response into a VerificationResult."""
        try:
            # Try to extract JSON from response
            response = response.strip()
            if response.startswith("```"):
                # Remove markdown code blocks
                lines = response.split("\n")
                response = "\n".join(lines[1:-1])
            
            data = json.loads(response)
            
            return VerificationResult(
                success=data.get("success", False),
                confidence=float(data.get("confidence", 0.0)),
                message=data.get("observation", ""),
                error_detected=data.get("error_detected", False),
                error_message=data.get("error_message"),
                suggested_action=data.get("suggested_action"),
                recovery_action=data.get("recovery_action")
            )
        except (json.JSONDecodeError, KeyError, TypeError):
            # If parsing fails, try to infer from text
            response_lower = response.lower()
            success = "success" in response_lower or "correct" in response_lower
            error = "error" in response_lower or "failed" in response_lower
            
            # Try to infer recovery action from text
            recovery = None
            if "minimized" in response_lower or "focus" in response_lower:
                recovery = RecoveryAction.FOCUS_WINDOW
            elif "dialog" in response_lower or "popup" in response_lower:
                recovery = RecoveryAction.DISMISS_DIALOG
            elif "loading" in response_lower or "wait" in response_lower:
                recovery = RecoveryAction.WAIT
            elif "scroll" in response_lower:
                recovery = RecoveryAction.SCROLL_DOWN
            
            return VerificationResult(
                success=success and not error,
                confidence=0.5,
                message=response[:200],
                error_detected=error,
                recovery_action=recovery
            )


class VerifiedOrchestrator:
    """
    Orchestrator with visual verification of each action.
    
    Takes screenshots after actions and uses VLM to verify
    they executed correctly. Can retry failed actions.
    """
    
    def __init__(
        self,
        workflow: Dict[str, Any],
        app_url: str = "http://localhost:9876",
        speed: float = 1.0,
        verification_provider: str = "local",
        api_key: Optional[str] = None,
        screenshots_dir: Optional[str] = None,
        max_retries: int = 3,
        verify_every_action: bool = True
    ):
        self.workflow = workflow
        self.app_url = app_url.rstrip("/")
        self.speed = speed
        self.max_retries = max_retries
        self.verify_every_action = verify_every_action
        
        # Components
        self.os = OSController(speed)
        self.verifier = VLMVerifier(
            provider=verification_provider,
            api_key=api_key
        )
        self.client = httpx.AsyncClient(timeout=10.0)
        
        # State
        self.window_offset = (0, 0)
        self.current_screen = None
        
        # Audit
        self.screenshots_dir = Path(screenshots_dir) if screenshots_dir else Path("./verification_screenshots")
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)
        self.audit = AuditReport(
            workflow_name=workflow.get("name", "Unknown"),
            started_at=datetime.now().isoformat(),
            screenshots_dir=str(self.screenshots_dir)
        )
    
    async def connect(self):
        """Connect to the Electron app."""
        resp = await self.client.get(f"{self.app_url}/status")
        data = resp.json()
        if not data.get("ready"):
            raise Exception("App not ready")
        if data.get("window"):
            self.window_offset = (
                data["window"].get("x", 0),
                data["window"].get("y", 0)
            )
        self.current_screen = data.get("screen")
    
    async def focus_window(self):
        """Bring app window to foreground."""
        await self.client.post(f"{self.app_url}/focus-window")
        await asyncio.sleep(0.3)
    
    async def get_elements(self) -> Dict:
        """Get current UI element positions."""
        resp = await self.client.get(f"{self.app_url}/elements")
        return resp.json()
    
    async def navigate_to(self, screen_id: str):
        """Navigate to a specific screen."""
        await self.client.post(f"{self.app_url}/navigate/{screen_id}")
        await asyncio.sleep(0.3)
    
    async def execute_recovery(self, recovery_action: str) -> bool:
        """
        Execute a recovery action suggested by the VLM.
        
        Returns True if recovery was executed successfully.
        """
        print(f"   🔧 Recovery: {recovery_action}")
        
        try:
            if recovery_action == RecoveryAction.FOCUS_WINDOW:
                await self.focus_window()
                await asyncio.sleep(0.5)
                return True
            
            elif recovery_action == RecoveryAction.DISMISS_DIALOG:
                # Try Escape first, then click away
                self.os.press_key("escape")
                await asyncio.sleep(0.3)
                return True
            
            elif recovery_action == RecoveryAction.CLICK_OK:
                # Look for OK button and click it
                screenshot = pyautogui.screenshot()
                ok_location = self._find_button_in_screenshot(screenshot, ["OK", "Ok", "ok", "Okay"])
                if ok_location:
                    self.os.move_to(ok_location[0], ok_location[1], duration=0.2)
                    self.os.click()
                    await asyncio.sleep(0.3)
                    return True
                else:
                    # Try pressing Enter as fallback
                    self.os.press_key("enter")
                    await asyncio.sleep(0.3)
                    return True
            
            elif recovery_action == RecoveryAction.CLICK_CANCEL:
                # Look for Cancel button
                screenshot = pyautogui.screenshot()
                cancel_location = self._find_button_in_screenshot(screenshot, ["Cancel", "CANCEL"])
                if cancel_location:
                    self.os.move_to(cancel_location[0], cancel_location[1], duration=0.2)
                    self.os.click()
                    await asyncio.sleep(0.3)
                    return True
                else:
                    self.os.press_key("escape")
                    await asyncio.sleep(0.3)
                    return True
            
            elif recovery_action == RecoveryAction.PRESS_ESCAPE:
                self.os.press_key("escape")
                await asyncio.sleep(0.3)
                return True
            
            elif recovery_action == RecoveryAction.PRESS_ENTER:
                self.os.press_key("enter")
                await asyncio.sleep(0.3)
                return True
            
            elif recovery_action == RecoveryAction.SCROLL_DOWN:
                pyautogui.scroll(-3)  # Scroll down
                await asyncio.sleep(0.3)
                return True
            
            elif recovery_action == RecoveryAction.SCROLL_UP:
                pyautogui.scroll(3)  # Scroll up
                await asyncio.sleep(0.3)
                return True
            
            elif recovery_action == RecoveryAction.NAVIGATE_BACK:
                # Try to go back in the app
                screens = self.workflow.get("screens", [])
                current_idx = next(
                    (i for i, s in enumerate(screens) if s["id"] == self.current_screen),
                    0
                )
                if current_idx > 0:
                    await self.navigate_to(screens[current_idx - 1]["id"])
                    return True
                return False
            
            elif recovery_action == RecoveryAction.NAVIGATE_FORWARD:
                # Navigate to next screen
                screens = self.workflow.get("screens", [])
                current_idx = next(
                    (i for i, s in enumerate(screens) if s["id"] == self.current_screen),
                    0
                )
                if current_idx < len(screens) - 1:
                    await self.navigate_to(screens[current_idx + 1]["id"])
                    return True
                return False
            
            elif recovery_action == RecoveryAction.WAIT:
                print(f"   ⏳ Waiting 2 seconds...")
                await asyncio.sleep(2.0)
                return True
            
            elif recovery_action == RecoveryAction.RETRY:
                # Just signal to retry - handled by caller
                return True
            
            elif recovery_action == RecoveryAction.SKIP:
                # Signal to skip - handled by caller
                return True
            
            else:
                print(f"   ⚠️  Unknown recovery action: {recovery_action}")
                return False
                
        except Exception as e:
            print(f"   ❌ Recovery failed: {e}")
            return False
    
    def _find_button_in_screenshot(
        self, 
        screenshot: Image.Image, 
        button_texts: List[str]
    ) -> Optional[Tuple[int, int]]:
        """
        Try to find a button with given text in screenshot using OCR.
        Returns (x, y) center coordinates if found.
        """
        try:
            import pytesseract
            
            # Convert to grayscale for better OCR
            gray = screenshot.convert('L')
            
            # Get OCR data with bounding boxes
            data = pytesseract.image_to_data(gray, output_type=pytesseract.Output.DICT)
            
            for i, text in enumerate(data['text']):
                if text.strip() in button_texts:
                    x = data['left'][i] + data['width'][i] // 2
                    y = data['top'][i] + data['height'][i] // 2
                    return (x, y)
            
            return None
        except ImportError:
            # pytesseract not available
            return None
        except Exception:
            return None
    
    async def quick_health_check(self) -> Tuple[bool, Optional[str]]:
        """
        Quick heuristic check for common issues (no VLM needed).
        
        Returns (is_healthy, suggested_recovery_action)
        """
        try:
            # Check if app is responding
            resp = await self.client.get(f"{self.app_url}/status", timeout=2.0)
            if resp.status_code != 200:
                return False, RecoveryAction.WAIT
            
            data = resp.json()
            
            # Check if window is visible
            window_bounds = data.get("window", {})
            if window_bounds:
                x = window_bounds.get("x", 0)
                y = window_bounds.get("y", 0)
                # If window is off-screen, it might be minimized
                if x < -1000 or y < -1000:
                    return False, RecoveryAction.FOCUS_WINDOW
            
            return True, None
            
        except httpx.TimeoutException:
            return False, RecoveryAction.WAIT
        except Exception:
            return False, RecoveryAction.FOCUS_WINDOW
    
    def capture_screenshot(self, name: str = None) -> Image.Image:
        """Capture the current screen."""
        screenshot = pyautogui.screenshot()
        
        if name:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            filename = f"{timestamp}_{name}.png"
            path = self.screenshots_dir / filename
            screenshot.save(path)
            return screenshot, str(path)
        
        return screenshot, None
    
    async def execute_action_verified(
        self,
        action: Dict[str, Any],
        elements: Dict[str, Any]
    ) -> ActionResult:
        """
        Execute an action with visual verification and intelligent recovery.
        
        If verification fails, the agent will:
        1. Analyze what went wrong
        2. Execute a recovery action (focus window, dismiss dialog, etc.)
        3. Retry the original action
        
        Returns ActionResult with verification status.
        """
        start_time = time.time()
        result = ActionResult(action=action)
        
        action_type = action.get("type", "")
        target = action.get("target_element_id") or action.get("element_id")
        
        for attempt in range(self.max_retries + 1):
            result.retries = attempt
            
            # Execute the action
            try:
                if target and target in elements:
                    elem = elements[target]
                    await self._execute_element_action(action_type, elem, action)
                    result.executed = True
                else:
                    print(f"   ⚠️  Element '{target}' not found")
                    # Try recovery: maybe we need to scroll or navigate
                    if attempt < self.max_retries:
                        await self.execute_recovery(RecoveryAction.SCROLL_DOWN)
                        # Refresh elements
                        state = await self.get_elements()
                        elements = state.get("elements", {})
                    result.executed = False
                    continue
            except Exception as e:
                print(f"   ❌ Execution error: {e}")
                result.executed = False
                # Try focusing window as recovery
                if attempt < self.max_retries:
                    await self.execute_recovery(RecoveryAction.FOCUS_WINDOW)
                continue
            
            # Wait for UI to update
            await asyncio.sleep(0.3 / self.speed)
            
            # Verify if enabled
            if self.verify_every_action:
                screenshot, screenshot_path = self.capture_screenshot(
                    f"action_{target}_{attempt}"
                )
                
                verification = await self.verifier.verify_action(
                    screenshot=screenshot,
                    action_description=self._describe_action(action_type, target, action),
                    expected_result=self._expected_result(action_type, target),
                    check_for_errors=True
                )
                verification.screenshot_path = screenshot_path
                result.verification = verification
                
                if verification.success:
                    result.verified = True
                    print(f"   ✅ Verified (confidence: {verification.confidence:.0%})")
                    break
                else:
                    print(f"   ⚠️  Verification failed: {verification.message[:50]}")
                    if verification.error_detected:
                        print(f"   🚨 Error detected: {verification.error_message}")
                    
                    # Check if VLM suggested a recovery action
                    if verification.recovery_action:
                        print(f"   💡 VLM suggests: {verification.recovery_action}")
                        
                        if verification.recovery_action == RecoveryAction.SKIP:
                            print(f"   ⏭️  Skipping this action")
                            result.verified = False
                            break
                        
                        # Execute the recovery action
                        recovery_success = await self.execute_recovery(verification.recovery_action)
                        
                        if recovery_success:
                            # Refresh UI state after recovery
                            await asyncio.sleep(0.3)
                            state = await self.get_elements()
                            elements = state.get("elements", {})
                    
                    if attempt < self.max_retries:
                        print(f"   🔄 Retrying ({attempt + 1}/{self.max_retries})...")
                        await asyncio.sleep(0.5)
            else:
                result.verified = True  # Assume success if not verifying
                break
        
        result.duration_ms = int((time.time() - start_time) * 1000)
        return result
    
    async def _execute_element_action(
        self,
        action_type: str,
        elem: Dict,
        action: Dict
    ):
        """Execute an action on an element."""
        x = self.window_offset[0] + elem["centerX"]
        y = self.window_offset[1] + elem["centerY"] + 28  # Title bar offset
        
        if action_type in ("type", "input", "text_input"):
            print(f"   🖱️  Click: {elem['id']} at ({x}, {y})")
            self.os.move_to(x, y, duration=0.3)
            await asyncio.sleep(0.1)
            self.os.click()
            await asyncio.sleep(0.1)
            
            text = action.get("value") or action.get("text", "test")
            print(f"   ⌨️  Typing: {text}")
            self.os.type_text(str(text))
            self.os.press_key("tab")
        
        elif action_type in ("click", "button_click"):
            print(f"   🖱️  Click: {elem['id']} at ({x}, {y})")
            self.os.move_to(x, y, duration=0.3)
            await asyncio.sleep(0.1)
            self.os.click()
        
        elif action_type == "select":
            print(f"   🖱️  Select: {elem['id']} at ({x}, {y})")
            self.os.move_to(x, y, duration=0.3)
            await asyncio.sleep(0.1)
            self.os.click()
            await asyncio.sleep(0.1)
            self.os.press_key("enter")
    
    def _describe_action(self, action_type: str, target: str, action: Dict) -> str:
        """Generate human-readable action description."""
        if action_type in ("type", "input", "text_input"):
            text = action.get("value") or action.get("text", "")
            return f"Typed '{text}' into field '{target}'"
        elif action_type in ("click", "button_click"):
            return f"Clicked button '{target}'"
        elif action_type == "select":
            return f"Selected option in dropdown '{target}'"
        return f"Performed {action_type} on '{target}'"
    
    def _expected_result(self, action_type: str, target: str) -> str:
        """Generate expected result description."""
        if action_type in ("type", "input", "text_input"):
            return f"Text should be visible in the '{target}' field"
        elif action_type in ("click", "button_click"):
            if "submit" in target.lower() or "login" in target.lower():
                return "Form should be submitted, screen may change"
            return f"Button '{target}' should appear pressed or highlighted"
        elif action_type == "select":
            return f"Dropdown '{target}' should show selected value"
        return "Action should complete without errors"
    
    async def play_workflow_verified(self) -> AuditReport:
        """
        Play the entire workflow with verification and intelligent recovery.
        
        The agent will:
        - Verify each action succeeded via VLM
        - Detect errors and take corrective action
        - Retry failed actions with recovery strategies
        
        Returns an audit report of all actions.
        """
        screens = self.workflow.get("screens", [])
        actions = self.workflow.get("actions", [])
        
        self.audit.total_actions = len(actions)
        
        print(f"\n🔍 VERIFIED PLAYBACK MODE (with Recovery)")
        print(f"   Provider: {self.verifier.provider}")
        print(f"   Max retries: {self.max_retries}")
        print(f"   Screenshots: {self.screenshots_dir}")
        print(f"   Recovery: ENABLED")
        print()
        
        for i, screen in enumerate(screens):
            screen_id = screen["id"]
            self.current_screen = screen_id
            print(f"\n📺 Screen {i+1}/{len(screens)}: {screen.get('name', screen_id)}")
            
            # Quick health check before each screen
            is_healthy, recovery = await self.quick_health_check()
            if not is_healthy and recovery:
                print(f"   ⚠️  Health check failed, attempting recovery...")
                await self.execute_recovery(recovery)
                await asyncio.sleep(0.5)
            
            # Get current state
            state = await self.get_elements()
            if state.get("screen") != screen_id:
                await self.navigate_to(screen_id)
                await asyncio.sleep(0.2)
                state = await self.get_elements()
            
            elements = state.get("elements", {})
            
            # Get actions for this screen
            screen_actions = [a for a in actions if a.get("screen_id") == screen_id]
            
            for action in screen_actions:
                result = await self.execute_action_verified(action, elements)
                self.audit.actions.append(result)
                
                if result.verified:
                    self.audit.successful_actions += 1
                else:
                    self.audit.failed_actions += 1
                
                if result.retries > 0:
                    self.audit.retried_actions += 1
            
            # If no actions defined, click continue button
            if not screen_actions:
                for elem_id, elem in elements.items():
                    if "btn" in elem_id or "button" in elem_id:
                        dummy_action = {"type": "click", "element_id": elem_id}
                        result = await self.execute_action_verified(dummy_action, elements)
                        self.audit.actions.append(result)
                        break
        
        self.audit.completed_at = datetime.now().isoformat()
        return self.audit
    
    def save_audit_report(self, path: str = None) -> str:
        """Save the audit report to a JSON file."""
        if path is None:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = self.screenshots_dir / f"audit_report_{timestamp}.json"
        
        report_dict = {
            "workflow_name": self.audit.workflow_name,
            "started_at": self.audit.started_at,
            "completed_at": self.audit.completed_at,
            "total_actions": self.audit.total_actions,
            "successful_actions": self.audit.successful_actions,
            "failed_actions": self.audit.failed_actions,
            "retried_actions": self.audit.retried_actions,
            "success_rate": (
                self.audit.successful_actions / self.audit.total_actions * 100
                if self.audit.total_actions > 0 else 0
            ),
            "screenshots_dir": self.audit.screenshots_dir,
            "actions": [
                {
                    "action": r.action,
                    "executed": r.executed,
                    "verified": r.verified,
                    "retries": r.retries,
                    "timestamp": r.timestamp,
                    "duration_ms": r.duration_ms,
                    "verification": {
                        "success": r.verification.success,
                        "confidence": r.verification.confidence,
                        "message": r.verification.message,
                        "error_detected": r.verification.error_detected,
                        "error_message": r.verification.error_message,
                        "screenshot": r.verification.screenshot_path
                    } if r.verification else None
                }
                for r in self.audit.actions
            ]
        }
        
        with open(path, "w") as f:
            json.dump(report_dict, f, indent=2)
        
        return str(path)
    
    def print_summary(self):
        """Print a summary of the audit."""
        print("\n" + "=" * 60)
        print("📊 VERIFICATION SUMMARY")
        print("=" * 60)
        print(f"   Workflow: {self.audit.workflow_name}")
        print(f"   Total actions: {self.audit.total_actions}")
        print(f"   ✅ Successful: {self.audit.successful_actions}")
        print(f"   ❌ Failed: {self.audit.failed_actions}")
        print(f"   🔄 Retried: {self.audit.retried_actions}")
        
        if self.audit.total_actions > 0:
            rate = self.audit.successful_actions / self.audit.total_actions * 100
            print(f"   📈 Success rate: {rate:.1f}%")
        
        print(f"   📁 Screenshots: {self.screenshots_dir}")
        print("=" * 60)
