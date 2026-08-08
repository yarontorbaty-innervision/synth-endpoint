# =============================================================================
# VLM Verifier
# =============================================================================
import base64
import io
import json
import math
import os
from datetime import datetime

import httpx

DEFAULT_VLM_SAMPLE_RATE = 0.10
GEMINI_PRICE_CARD = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.5-flash": (1.50, 9.00),
}


def parse_vlm_sample_rate(value: str) -> float:
    """Parse a finite VLM sample rate in the inclusive range [0, 1]."""
    try:
        sample_rate = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "SYNTH_VLM_SAMPLE_RATE must be a finite number between 0.0 and 1.0"
        ) from exc
    if not math.isfinite(sample_rate) or not 0.0 <= sample_rate <= 1.0:
        raise ValueError(
            "SYNTH_VLM_SAMPLE_RATE must be a finite number between 0.0 and 1.0"
        )
    return sample_rate


def gemini_model_rates(model: str) -> tuple[float, float]:
    """Return Gemini rates or reject a model whose cost cannot be accounted."""
    try:
        return GEMINI_PRICE_CARD[model]
    except KeyError as exc:
        raise ValueError(
            f"Gemini model {model!r} is not present in the verification price card"
        ) from exc


class VLMVerifier:
    def __init__(self, provider: str = "local", api_key: str = None):
        self.provider = provider
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        self.ollama_url = "http://localhost:11434"
        self.model = os.environ.get("SYNTH_GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.usage_path = os.environ.get("SYNTH_LLM_USAGE_PATH")
        self.sample_rate = parse_vlm_sample_rate(
            os.environ.get("SYNTH_VLM_SAMPLE_RATE", str(DEFAULT_VLM_SAMPLE_RATE))
        )
        if self.provider == "gemini":
            gemini_model_rates(self.model)
        self.client = httpx.AsyncClient(timeout=30.0)
        self._sample_accumulator = 1.0 - self.sample_rate
        self.verification_count = 0

    def _should_sample(self) -> bool:
        if self.sample_rate <= 0.0:
            return False
        if self.sample_rate >= 1.0:
            return True
        self._sample_accumulator += self.sample_rate
        if self._sample_accumulator + 1e-12 < 1.0:
            return False
        self._sample_accumulator = max(0.0, self._sample_accumulator - 1.0)
        return True

    async def verify(self, screenshot, action_desc: str, expected: str):
        """Verify action via VLM, returns (success, confidence, recovery_action)."""
        self.verification_count += 1
        if not self._should_sample():
            self._record_usage(
                purpose="verify",
                status="sampled_out",
                usage={},
            )
            return True, 1.0, None

        prompt = (
            f"""Analyze this screenshot to verify a UI action.

ACTION: {action_desc}
EXPECTED: {expected}

Respond with JSON only:
"""
            '{"success": true/false, "confidence": 0.0-1.0, "observation": "...", '
            '"error_detected": false, "recovery_action": null}\n\n'
            "If failed, suggest recovery_action: focus_window, dismiss_dialog, press_escape, "
            "scroll_down, wait, retry, skip"
        )

        try:
            if self.provider == "gemini" and self.api_key:
                response = await self._call_gemini(screenshot, prompt, purpose="verify")
            else:
                response = await self._call_ollama(screenshot, prompt)

            return self._parse_response(response)
        except Exception as e:
            print(f"   ⚠️  VLM error: {e}")
            self._record_usage(
                purpose="verify",
                status="error",
                usage={},
                error=str(e),
            )
            return False, 0.0, "retry"

    async def _call_ollama(self, screenshot, prompt: str) -> str:
        buf = io.BytesIO()
        screenshot.save(buf, format="PNG")
        img_b64 = base64.b64encode(buf.getvalue()).decode()

        resp = await self.client.post(
            f"{self.ollama_url}/api/generate",
            json={"model": "moondream", "prompt": prompt, "images": [img_b64], "stream": False},
        )
        return resp.json().get("response", "")

    async def _call_gemini(self, screenshot, prompt: str, purpose: str) -> str:
        parts = [{"text": prompt}]
        if screenshot is not None:
            buf = io.BytesIO()
            screenshot.save(buf, format="PNG")
            img_b64 = base64.b64encode(buf.getvalue()).decode()
            parts.append({"inline_data": {"mime_type": "image/png", "data": img_b64}})

        resp = await self.client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            headers={"X-goog-api-key": self.api_key},
            json={"contents": [{"parts": parts}]},
        )
        resp.raise_for_status()
        data = resp.json()
        self._record_usage(
            purpose=purpose,
            status="success",
            usage=data.get("usageMetadata", {}),
        )
        return data["candidates"][0]["content"]["parts"][0]["text"]

    def _record_usage(self, purpose: str, status: str, usage: dict, error: str = None):
        if not self.usage_path:
            return

        prompt_tokens = int(usage.get("promptTokenCount", 0) or 0)
        output_tokens = int(usage.get("candidatesTokenCount", 0) or 0)
        thought_tokens = int(usage.get("thoughtsTokenCount", 0) or 0)
        if self.provider == "gemini":
            input_rate, output_rate = gemini_model_rates(self.model)
        else:
            input_rate, output_rate = (0.0, 0.0)
        estimated_cost_usd = (
            prompt_tokens * input_rate + (output_tokens + thought_tokens) * output_rate
        ) / 1_000_000
        record = {
            "timestamp": datetime.now().isoformat(),
            "provider": self.provider,
            "model": self.model,
            "purpose": purpose,
            "status": status,
            "sample_rate": self.sample_rate,
            "prompt_tokens": prompt_tokens,
            "output_tokens": output_tokens,
            "total_tokens": int(usage.get("totalTokenCount", 0) or 0),
            "cached_tokens": int(usage.get("cachedContentTokenCount", 0) or 0),
            "thought_tokens": thought_tokens,
            "estimated_cost_usd": estimated_cost_usd,
        }
        if error:
            record["error"] = error[:500]

        usage_path = os.path.abspath(self.usage_path)
        os.makedirs(os.path.dirname(usage_path), exist_ok=True)
        with open(usage_path, "a", encoding="utf-8") as usage_file:
            usage_file.write(json.dumps(record) + "\n")

    def _parse_response(self, response: str):
        try:
            response = response.strip()
            if response.startswith("```"):
                response = "\n".join(response.split("\n")[1:-1])
            data = json.loads(response)
            return (
                data.get("success", True),
                data.get("confidence", 0.5),
                data.get("recovery_action"),
            )
        except Exception:
            return "success" in response.lower(), 0.5, None

    async def generate_distractions(self, workflow_desc: str, count: int = 5) -> list:
        """Use LLM to generate contextual distractions based on workflow."""
        prompt = (
            f"Generate {count} realistic workplace distractions for someone doing: "
            f"""{workflow_desc}

Return JSON array of distractions. Each should have:
- type: browser, pdf, email, calculator, notes, finder
- action: what to do (e.g., "check exchange rate", "look up invoice")
- url: for browser type, a realistic URL
- duration: seconds (5-30)

Example:
[{{"type": "browser", "action": "check exchange rate", "url": "https://xe.com", "duration": 10}}]

Return ONLY the JSON array, no explanation."""
        )

        try:
            if self.provider == "gemini" and self.api_key:
                response = await self._call_gemini(
                    None,
                    prompt,
                    purpose="smart-distractions",
                )
            else:
                resp = await self.client.post(
                    f"{self.ollama_url}/api/generate",
                    json={"model": "moondream", "prompt": prompt, "stream": False},
                )
                response = resp.json().get("response", "[]")

            response = response.strip()
            if response.startswith("```"):
                response = "\n".join(response.split("\n")[1:-1])
            return json.loads(response)
        except Exception as e:
            print(f"   ⚠️  LLM distraction generation failed: {e}")
            return []
