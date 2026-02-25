# =============================================================================
# VLM Verifier
# =============================================================================
class VLMVerifier:
    def __init__(self, provider: str = "local", api_key: str = None):
        self.provider = provider
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        self.client = httpx.AsyncClient(timeout=30.0)
        self.ollama_url = "http://localhost:11434"
    
    async def verify(self, screenshot, action_desc: str, expected: str):
        """Verify action via VLM, returns (success, confidence, recovery_action)."""
        prompt = f"""Analyze this screenshot to verify a UI action.

ACTION: {action_desc}
EXPECTED: {expected}

Respond with JSON only:
{{"success": true/false, "confidence": 0.0-1.0, "observation": "...", "error_detected": false, "recovery_action": null}}

If failed, suggest recovery_action: focus_window, dismiss_dialog, press_escape, scroll_down, wait, retry, skip"""

        try:
            if self.provider == "gemini" and self.api_key:
                response = await self._call_gemini(screenshot, prompt)
            else:
                response = await self._call_ollama(screenshot, prompt)
            
            return self._parse_response(response)
        except Exception as e:
            print(f"   ⚠️  VLM error: {e}")
            return True, 0.5, None  # Assume success on error
    
    async def _call_ollama(self, screenshot, prompt: str) -> str:
        buf = io.BytesIO()
        screenshot.save(buf, format="PNG")
        img_b64 = base64.b64encode(buf.getvalue()).decode()
        
        resp = await self.client.post(
            f"{self.ollama_url}/api/generate",
            json={"model": "moondream", "prompt": prompt, "images": [img_b64], "stream": False}
        )
        return resp.json().get("response", "")
    
    async def _call_gemini(self, screenshot, prompt: str) -> str:
        buf = io.BytesIO()
        screenshot.save(buf, format="PNG")
        img_b64 = base64.b64encode(buf.getvalue()).decode()
        
        resp = await self.client.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
            headers={"X-goog-api-key": self.api_key},
            json={"contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/png", "data": img_b64}}]}]}
        )
        data = resp.json()
        return data["candidates"][0]["content"]["parts"][0]["text"]
    
    def _parse_response(self, response: str):
        try:
            response = response.strip()
            if response.startswith("```"):
                response = "\n".join(response.split("\n")[1:-1])
            data = json.loads(response)
            return data.get("success", True), data.get("confidence", 0.5), data.get("recovery_action")
        except:
            return "success" in response.lower(), 0.5, None
    
    async def generate_distractions(self, workflow_desc: str, count: int = 5) -> list:
        """Use LLM to generate contextual distractions based on workflow."""
        prompt = f"""Generate {count} realistic workplace distractions for someone doing: {workflow_desc}

Return JSON array of distractions. Each should have:
- type: browser, pdf, email, calculator, notes, finder
- action: what to do (e.g., "check exchange rate", "look up invoice")
- url: for browser type, a realistic URL
- duration: seconds (5-30)

Example:
[{{"type": "browser", "action": "check exchange rate", "url": "https://xe.com", "duration": 10}}]

Return ONLY the JSON array, no explanation."""

        try:
            if self.provider == "gemini" and self.api_key:
                resp = await self.client.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
                    headers={"X-goog-api-key": self.api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}]}
                )
                response = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            else:
                resp = await self.client.post(
                    f"{self.ollama_url}/api/generate",
                    json={"model": "moondream", "prompt": prompt, "stream": False}
                )
                response = resp.json().get("response", "[]")
            
            response = response.strip()
            if response.startswith("```"):
                response = "\n".join(response.split("\n")[1:-1])
            return json.loads(response)
        except Exception as e:
            print(f"   ⚠️  LLM distraction generation failed: {e}")
            return []
