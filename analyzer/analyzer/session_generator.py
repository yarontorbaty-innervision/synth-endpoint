"""
Session Generator - Create extended or prompt-based workflow sessions.

Two modes:
1. EXTEND: Take a base video/workflow and create X hours of variations
2. PROMPT: Generate a complete workflow from just a text description

Supports LLM-powered data generation for realistic, contextual mock data.
"""

from __future__ import annotations
import asyncio
import json
import random
import uuid
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
import logging

from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Annotated, Union

from pydantic_ai import Agent
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

logger = logging.getLogger(__name__)


# =============================================================================
# Pydantic models for LLM structured output (Gemini response_json_schema)
#
# Each element type is its own class with structurally required fields.
# Pydantic-ai sends the JSON schema to the model and retries with validation
# errors, so the LLM is forced to produce correctly shaped output.
# =============================================================================


class _ElementBase(BaseModel):
    """Shared fields for all UI elements."""
    id: str = Field(description="Unique, descriptive element ID like 'customer_name' or 'save_btn'")
    label: str = Field(description="Human-readable label")
    tooltip: Optional[str] = None


class InputElement(_ElementBase):
    """A text-entry field the user types into."""
    type: Literal["text", "password", "email", "number", "date"]
    placeholder: Optional[str] = None
    value: Optional[str] = Field(default=None, description="Pre-filled value, if any")


class SelectElement(_ElementBase):
    """A dropdown the user picks from. Options are required."""
    type: Literal["select"]
    options: List[str] = Field(min_length=1, description="Dropdown choices — at least one required")
    value: Optional[str] = None


class ButtonElement(_ElementBase):
    """A clickable action button."""
    type: Literal["button"]


class CheckboxElement(_ElementBase):
    """A toggleable checkbox."""
    type: Literal["checkbox"]
    value: Optional[bool] = None


class SliderElement(_ElementBase):
    """A draggable range slider. min, max, and value are required."""
    type: Literal["slider"]
    min: int = Field(default=0, description="Minimum slider value")
    max: int = Field(default=100, description="Maximum slider value")
    value: int = Field(default=50, description="Current slider value")

    @field_validator("value")
    @classmethod
    def value_in_range(cls, v: int, info) -> int:
        mn = info.data.get("min", 0)
        mx = info.data.get("max", 100)
        return max(mn, min(v, mx))


class LabelElement(_ElementBase):
    """A read-only display field (e.g. on confirmation/summary screens).
    value is REQUIRED — it is the displayed data."""
    type: Literal["label"]
    value: str = Field(description="The displayed value — required for read-only labels")


class DisplayElement(_ElementBase):
    """Other non-interactive display elements."""
    type: Literal["link", "icon", "image", "status_indicator",
                   "menu", "datagrid", "data_tile", "data_grid"]
    value: Optional[str] = None
    options: Optional[List[str]] = None


LLMElement = Annotated[
    Union[
        InputElement, SelectElement, ButtonElement, CheckboxElement,
        SliderElement, LabelElement, DisplayElement,
    ],
    Field(discriminator="type"),
]


class LLMScreen(BaseModel):
    id: str = Field(description="Unique screen ID like 'login_screen' or 'invoice_list'")
    name: str = Field(description="Human-readable screen name")
    description: Optional[str] = None
    elements: List[LLMElement] = Field(min_length=1)
    is_error_screen: Optional[bool] = None

    @model_validator(mode="after")
    def no_duplicate_element_ids(self) -> "LLMScreen":
        seen: set[str] = set()
        deduped = []
        for elem in self.elements:
            if elem.id not in seen:
                seen.add(elem.id)
                deduped.append(elem)
        self.elements = deduped
        return self


class LLMScreenList(BaseModel):
    screens: List[LLMScreen]


class LLMAction(BaseModel):
    type: Literal["CLICK", "TYPE", "SCROLL", "DRAG", "HOVER", "WAIT", "NAVIGATE"]
    screen_id: str = Field(description="ID of the screen that contains the target element")
    element_id: Optional[str] = Field(default=None, description="ID of the element to interact with")
    target_screen_id: Optional[str] = Field(default=None, description="For NAVIGATE: destination screen ID")
    value: Optional[str] = Field(default=None, description="For TYPE: text to enter. For DRAG: target slider value.")
    duration: Optional[int] = Field(default=None, description="For WAIT: duration in milliseconds")


class LLMActionList(BaseModel):
    actions: List[LLMAction]


class LLMCategory(BaseModel):
    name: str
    screen_count: int
    examples: List[str]


class LLMCategoryList(BaseModel):
    categories: List[LLMCategory]


# =============================================================================
# Action reference validation (used after LLMActionList is returned by the agent)
# =============================================================================

def _check_action_references(actions: list, screens: list[dict]) -> list[str]:
    """Check that action element_ids and screen_ids reference valid targets."""
    screen_elements: dict[str, set[str]] = {}
    valid_screen_ids: set[str] = set()
    for s in screens:
        sid = s.get("id") or s.get("screen_id") or ""
        if sid:
            valid_screen_ids.add(sid)
            screen_elements[sid] = {
                e.get("id") or e.get("element_id") or ""
                for e in s.get("elements", [])
            } - {""}

    errors: list[str] = []
    for i, action in enumerate(actions):
        a_type = action.type if hasattr(action, "type") else action.get("type", "?")
        a_screen = action.screen_id if hasattr(action, "screen_id") else action.get("screen_id")
        a_elem = action.element_id if hasattr(action, "element_id") else action.get("element_id")
        a_target = (
            action.target_screen_id if hasattr(action, "target_screen_id")
            else action.get("target_screen_id")
        )

        if a_screen and a_screen not in valid_screen_ids:
            errors.append(
                f"Action {i} ({a_type}): screen_id '{a_screen}' doesn't exist. "
                f"Valid: {', '.join(sorted(valid_screen_ids))}"
            )
            continue

        if a_elem and a_screen:
            avail = screen_elements.get(a_screen, set())
            if a_elem not in avail:
                errors.append(
                    f"Action {i} ({a_type}): element_id '{a_elem}' not on "
                    f"screen '{a_screen}'. Available: {', '.join(sorted(avail))}"
                )

        if (a_type or "").upper() == "NAVIGATE" and a_target and a_target not in valid_screen_ids:
            errors.append(
                f"Action {i} (navigate): target_screen_id '{a_target}' "
                f"doesn't exist. Valid: {', '.join(sorted(valid_screen_ids))}"
            )

    return errors


# =============================================================================
# LLM-Powered Data Generation
# =============================================================================

class LLMDataGenerator:
    """
    Uses LLM (Gemini) to generate contextual, realistic mock data.
    
    Instead of random data, this generates data that fits the workflow context.
    For example, a restaurant supply workflow gets restaurant-related vendors,
    food items, etc.
    """
    
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "gemini-3.5-flash-lite",
    ):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        self.model = model
        self._cache: Dict[str, List[str]] = {}  # Cache generated data sets
        self._httpx = None
        
    @property
    def available(self) -> bool:
        return bool(self.api_key)
    
    async def _get_client(self):
        if self._httpx is None:
            import httpx
            self._httpx = httpx.AsyncClient(timeout=30.0)
        return self._httpx
    
    async def _call_gemini(self, prompt: str, response_schema: Optional[Dict[str, Any]] = None) -> str:
        """Make a call to Gemini API. If response_schema is provided, use structured JSON output."""
        if not self.api_key:
            raise ValueError("No Gemini API key configured")
        
        client = await self._get_client()
        
        config: Dict[str, Any] = {
            "temperature": 0.9,
            "maxOutputTokens": 4096
        }
        if response_schema:
            config["responseMimeType"] = "application/json"
            config["responseJsonSchema"] = response_schema
        
        response = await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            headers={
                "Content-Type": "application/json",
                "X-goog-api-key": self.api_key
            },
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": config
            }
        )
        
        if response.status_code != 200:
            logger.warning(f"Gemini API error: {response.status_code} - {response.text[:200]}")
            raise Exception(f"Gemini API error: {response.status_code}")
        
        result = response.json()
        return result["candidates"][0]["content"]["parts"][0]["text"]
    
    async def generate_dataset(
        self,
        context: str,
        data_type: str,
        count: int = 20
    ) -> List[str]:
        """
        Generate a dataset of contextual mock values.
        
        Args:
            context: Description of the workflow/business context
            data_type: Type of data needed (vendor_name, person_name, email, amount, etc.)
            count: Number of values to generate
            
        Returns:
            List of generated values
        """
        cache_key = f"{context}:{data_type}"
        
        if cache_key in self._cache and len(self._cache[cache_key]) >= count:
            return self._cache[cache_key][:count]
        
        prompt = self._build_data_prompt(context, data_type, count)
        
        try:
            response = await self._call_gemini(prompt)
            values = self._parse_list_response(response)
            
            if values:
                self._cache[cache_key] = values
                return values[:count]
        except Exception as e:
            logger.warning(f"LLM data generation failed: {e}")
        
        # Fallback to static data
        return self._fallback_data(data_type, count)
    
    def _build_data_prompt(self, context: str, data_type: str, count: int) -> str:
        """Build prompt for data generation."""
        type_instructions = {
            "vendor_name": "company/vendor names that would be suppliers or partners",
            "person_name": "realistic full names (first and last) of people",
            "email": "professional email addresses (format: name@domain.com)",
            "phone": "US phone numbers (format: (XXX) XXX-XXXX)",
            "amount": "dollar amounts typical for business transactions (format: XXXX.XX)",
            "invoice_number": "invoice/reference numbers (format: INV-YYYY-XXXX or similar)",
            "product": "product or item names",
            "description": "brief transaction/payment descriptions",
            "address": "US business addresses (street, city, state, zip)",
            "date": "dates in MM/DD/YYYY format within the last 90 days",
            "password": "realistic but fake passwords (8-12 chars, mixed case, numbers, special)",
            "username": "usernames/login IDs",
        }
        
        instruction = type_instructions.get(data_type, f"values for {data_type}")
        
        return f"""Generate {count} realistic {instruction} for the following business context:

Context: {context}

Requirements:
- Make them sound realistic and professional
- Vary the data (don't repeat similar patterns)
- Match the industry/context provided
- Return ONLY the list, one item per line
- No numbering, bullets, or extra formatting

Generate {count} {data_type} values:"""
    
    def _parse_list_response(self, response: str) -> List[str]:
        """Parse LLM response into a list of values."""
        lines = response.strip().split("\n")
        values = []
        
        for line in lines:
            # Clean up the line
            line = line.strip()
            # Remove common prefixes like "1.", "- ", "* "
            if line and line[0].isdigit():
                line = line.lstrip("0123456789").lstrip(".)- ")
            line = line.lstrip("-*• ").strip()
            
            if line and len(line) > 1:
                values.append(line)
        
        return values
    
    def _fallback_data(self, data_type: str, count: int) -> List[str]:
        """Fallback to static data generation."""
        generators = {
            "vendor_name": lambda: DataGenerator.company(),
            "person_name": lambda: DataGenerator.name(),
            "email": lambda: DataGenerator.email(),
            "phone": lambda: DataGenerator.phone(),
            "amount": lambda: DataGenerator.amount(),
            "invoice_number": lambda: DataGenerator.invoice_number(),
            "password": lambda: DataGenerator.password(),
            "username": lambda: DataGenerator.email().split("@")[0],
            "date": lambda: DataGenerator.date(),
            "description": lambda: f"Payment for {DataGenerator.invoice_number()}",
            "product": lambda: random.choice(["Item A", "Item B", "Item C", "Product X"]),
        }
        
        generator = generators.get(data_type, lambda: f"Value_{random.randint(1000, 9999)}")
        return [generator() for _ in range(count)]
    
    async def generate_workflow_data(
        self,
        workflow_context: str,
        iterations: int = 10
    ) -> Dict[str, List[str]]:
        """
        Generate a complete dataset for a workflow.
        
        Args:
            workflow_context: Description of the workflow
            iterations: How many data sets to generate
            
        Returns:
            Dictionary mapping data types to lists of values
        """
        data_types = [
            "vendor_name", "person_name", "email", "phone",
            "amount", "invoice_number", "description"
        ]
        
        datasets = {}
        
        # Generate all data types in parallel
        tasks = [
            self.generate_dataset(workflow_context, dt, iterations)
            for dt in data_types
        ]
        
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        for dt, result in zip(data_types, results):
            if isinstance(result, Exception):
                logger.warning(f"Failed to generate {dt}: {result}")
                datasets[dt] = self._fallback_data(dt, iterations)
            else:
                datasets[dt] = result
        
        return datasets

    async def close(self):
        """Close the HTTP client."""
        if self._httpx:
            await self._httpx.aclose()
            self._httpx = None


# =============================================================================
# Static Data Generation (Fallback)
# =============================================================================

class DataGenerator:
    """Generates realistic fake data for workflows (static/fallback)."""
    
    FIRST_NAMES = ["James", "Mary", "John", "Patricia", "Robert", "Jennifer", "Michael", 
                   "Linda", "William", "Elizabeth", "David", "Barbara", "Richard", "Susan",
                   "Chen", "Wei", "Maria", "Carlos", "Yuki", "Ahmed", "Fatima", "Raj"]
    
    LAST_NAMES = ["Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller",
                  "Davis", "Rodriguez", "Martinez", "Li", "Wang", "Kim", "Patel", "Singh"]
    
    COMPANY_NAMES = ["Acme Corp", "TechFlow Inc", "Global Solutions", "Fresh Foods LLC",
                    "Metro Services", "Prime Logistics", "DataSoft Systems", "GreenLeaf Co",
                    "Pacific Trading", "Summit Industries", "Valley Produce", "Ocean Imports"]
    
    EMAIL_DOMAINS = ["company.com", "business.net", "corp.io", "enterprise.com", "work.org"]
    
    @classmethod
    def name(cls) -> str:
        return f"{random.choice(cls.FIRST_NAMES)} {random.choice(cls.LAST_NAMES)}"
    
    @classmethod
    def email(cls, name: Optional[str] = None) -> str:
        if name:
            parts = name.lower().split()
            username = f"{parts[0]}.{parts[-1]}" if len(parts) > 1 else parts[0]
        else:
            username = f"{random.choice(cls.FIRST_NAMES).lower()}.{random.choice(cls.LAST_NAMES).lower()}"
        return f"{username}@{random.choice(cls.EMAIL_DOMAINS)}"
    
    @classmethod
    def company(cls) -> str:
        return random.choice(cls.COMPANY_NAMES)
    
    @classmethod
    def phone(cls) -> str:
        return f"({random.randint(200,999)}) {random.randint(200,999)}-{random.randint(1000,9999)}"
    
    @classmethod
    def amount(cls, min_val: float = 100, max_val: float = 50000) -> str:
        return f"{random.uniform(min_val, max_val):.2f}"
    
    @classmethod
    def date(cls, days_offset_range: tuple = (-30, 30)) -> str:
        from datetime import timedelta
        offset = random.randint(*days_offset_range)
        d = datetime.now() + timedelta(days=offset)
        return d.strftime("%m/%d/%Y")
    
    @classmethod
    def invoice_number(cls) -> str:
        return f"INV-{datetime.now().year}-{random.randint(1000, 9999)}"
    
    @classmethod
    def password(cls) -> str:
        words = ["Secure", "Strong", "Safe", "Valid", "Access"]
        return f"{random.choice(words)}P@ss{random.randint(100, 999)}!"
    
    @classmethod  
    def card_number(cls) -> str:
        types = ["VISA", "MC", "AMEX"]
        return f"{random.choice(types)} {random.randint(1000,9999)} - {random.randint(1,12):02d}/{random.randint(25,30)}"


# =============================================================================
# Mode 1: Extend Workflow (with LLM support)
# =============================================================================

class WorkflowExtender:
    """
    Takes a base workflow and generates extended sessions with variations.
    
    Usage:
        extender = WorkflowExtender(base_workflow)
        extended = await extender.generate(duration_hours=2, variation_level=0.3)
    """
    
    def __init__(self, base_workflow: dict, llm_generator: Optional[LLMDataGenerator] = None):
        self.base = base_workflow
        self.screens = base_workflow.get("screens", [])
        self.actions = base_workflow.get("actions", [])
        self.llm = llm_generator
        self._llm_data: Optional[Dict[str, List[str]]] = None
        self._data_indices: Dict[str, int] = {}
    
    async def generate(
        self,
        duration_hours: float = 1.0,
        variation_level: float = 0.3,
        include_breaks: bool = True
    ) -> dict:
        """
        Generate an extended workflow session.
        
        Args:
            duration_hours: Target duration in hours
            variation_level: 0-1, how much to vary the workflow (0=exact, 1=very different)
            include_breaks: Add realistic breaks/pauses
            
        Returns:
            Extended workflow definition
        """
        logger.info(f"Generating {duration_hours}h session from base workflow...")
        
        # Calculate how many iterations we need
        base_duration_sec = self._estimate_base_duration()
        target_duration_sec = duration_hours * 3600
        iterations = max(1, int(target_duration_sec / base_duration_sec))
        
        logger.info(f"Base duration: {base_duration_sec:.0f}s, iterations needed: {iterations}")
        
        # Pre-generate LLM data if available
        if self.llm and self.llm.available:
            context = self._extract_workflow_context()
            logger.info(f"Generating contextual data with LLM for: {context[:50]}...")
            try:
                self._llm_data = await self.llm.generate_workflow_data(context, iterations + 10)
                logger.info("LLM data generation complete")
            except Exception as e:
                logger.warning(f"LLM data generation failed, using fallback: {e}")
                self._llm_data = None
        
        extended_actions = []
        current_time = 0
        
        for i in range(iterations):
            # Add a break between iterations
            if include_breaks and i > 0:
                break_duration = random.uniform(30, 180)  # 30s to 3min
                extended_actions.append({
                    "id": f"break_{i}",
                    "type": "WAIT",
                    "duration": break_duration * 1000,
                    "screen_id": self.screens[0]["id"] if self.screens else None,
                    "timestamp": current_time
                })
                current_time += break_duration
            
            # Generate varied iteration
            iteration_actions = self._generate_iteration(i, variation_level)
            
            for action in iteration_actions:
                action = action.copy()
                action["id"] = f"{action.get('id', 'action')}_{i}_{uuid.uuid4().hex[:4]}"
                action["timestamp"] = current_time
                extended_actions.append(action)
                current_time += self._action_duration(action)
        
        # Build extended workflow
        extended = {
            "id": f"extended_{self.base.get('id', 'workflow')}",
            "name": f"{self.base.get('name', 'Workflow')} - {duration_hours}h Session",
            "description": f"Extended session generated from base workflow. {iterations} iterations.",
            "created_at": datetime.now().isoformat(),
            "duration_hours": duration_hours,
            "iterations": iterations,
            "screens": self.screens,  # Keep same screens
            "actions": extended_actions,
            "start_screen_id": self.base.get("start_screen_id"),
            "data_source": "llm" if self._llm_data else "static"
        }
        
        return extended
    
    def _extract_workflow_context(self) -> str:
        """Extract context from workflow for LLM data generation."""
        parts = []
        
        name = self.base.get("name", "")
        if name:
            parts.append(name)
        
        desc = self.base.get("description", "")
        if desc:
            parts.append(desc)
        
        # Get screen names
        screen_names = [s.get("name", "") for s in self.screens if s.get("name")]
        if screen_names:
            parts.append(f"Screens: {', '.join(screen_names)}")
        
        return " | ".join(parts) if parts else "Business workflow"
    
    def _estimate_base_duration(self) -> float:
        """Estimate duration of base workflow in seconds."""
        total = 0
        for action in self.actions:
            total += self._action_duration(action)
        return max(total, 60)  # Minimum 60 seconds
    
    def _action_duration(self, action: dict) -> float:
        """Estimate duration of a single action in seconds."""
        action_type = (action.get("type") or "click").upper()
        
        if action_type == "WAIT":
            return (action.get("duration") or 1000) / 1000
        elif action_type == "TYPE":
            text = str(action.get("value", ""))
            return len(text) * 0.1  # ~100ms per character
        elif action_type == "NAVIGATE":
            return 1.5
        else:
            return 0.5  # clicks, scrolls, hovers, etc.
    
    def _generate_iteration(self, iteration: int, variation: float) -> List[dict]:
        """Generate one iteration with variations."""
        varied_actions = []
        
        for action in self.actions:
            varied_action = action.copy()
            
            # Apply variations based on action type
            if random.random() < variation:
                varied_action = self._vary_action(varied_action, iteration)
            
            varied_actions.append(varied_action)
        
        return varied_actions
    
    def _get_llm_value(self, data_type: str) -> Optional[str]:
        """Get a value from LLM-generated data."""
        if not self._llm_data or data_type not in self._llm_data:
            return None
        
        values = self._llm_data[data_type]
        if not values:
            return None
        
        # Round-robin through values
        idx = self._data_indices.get(data_type, 0)
        value = values[idx % len(values)]
        self._data_indices[data_type] = idx + 1
        
        return value
    
    def _vary_action(self, action: dict, iteration: int) -> dict:
        """Apply variation to an action."""
        action = action.copy()
        action_type = (action.get("type") or "").upper()
        
        if action_type == "TYPE":
            value = action.get("value", "")
            
            # Try LLM data first, then fallback
            if "@" in str(value):  # Email
                new_val = self._get_llm_value("email")
                action["value"] = new_val or DataGenerator.email()
            elif str(value).replace(".", "").replace(",", "").isdigit():  # Amount
                new_val = self._get_llm_value("amount")
                action["value"] = new_val or DataGenerator.amount()
            elif "/" in str(value) and len(str(value)) <= 10:  # Date
                new_val = self._get_llm_value("date")
                action["value"] = new_val or DataGenerator.date()
            elif "pass" in str(value).lower() or "P@ss" in str(value):  # Password
                new_val = self._get_llm_value("password")
                action["value"] = new_val or DataGenerator.password()
            elif len(str(value)) > 10:  # Longer text - could be description/name
                # Try to match by pattern
                if any(c.isupper() for c in str(value)) and " " in str(value):
                    new_val = self._get_llm_value("person_name") or self._get_llm_value("vendor_name")
                    action["value"] = new_val or DataGenerator.name()
                else:
                    new_val = self._get_llm_value("description")
                    action["value"] = new_val or f"Transaction {iteration+1}"
        
        elif action_type == "WAIT":
            # Vary wait times slightly
            base_duration = action.get("duration", 1000)
            action["duration"] = int(base_duration * random.uniform(0.8, 1.2))
        
        # Add slight timing variation
        if "delay_before" in action:
            action["delay_before"] = action["delay_before"] * random.uniform(0.9, 1.1)
        
        return action


# =============================================================================
# Mode 2: Prompt-based Generation (with LLM support)
# =============================================================================

class PromptWorkflowGenerator:
    """
    Generates workflows from natural language prompts.
    Can use LLM for both workflow structure and data generation.
    """
    
    # Workflow templates for common scenarios
    TEMPLATES = {
        "login": {
            "screens": [
                {
                    "id": "login_screen",
                    "name": "Login",
                    "elements": [
                        {"id": "username", "type": "text", "label": "Username/Email"},
                        {"id": "password", "type": "password", "label": "Password"},
                        {"id": "login_btn", "type": "button", "label": "Sign In"}
                    ]
                }
            ],
            "actions": [
                {"type": "CLICK", "element_id": "username"},
                {"type": "TYPE", "value": "{email}"},
                {"type": "CLICK", "element_id": "password"},
                {"type": "TYPE", "value": "{password}"},
                {"type": "CLICK", "element_id": "login_btn"}
            ]
        },
        "payment": {
            "screens": [
                {
                    "id": "payment_screen",
                    "name": "Payment Entry",
                    "elements": [
                        {"id": "amount", "type": "text", "label": "Amount"},
                        {"id": "card", "type": "select", "label": "Payment Card", 
                         "options": ["VISA 4521", "MC 8832", "AMEX 1001"]},
                        {"id": "description", "type": "text", "label": "Description"},
                        {"id": "pay_btn", "type": "button", "label": "Process Payment"}
                    ]
                }
            ],
            "actions": [
                {"type": "CLICK", "element_id": "amount"},
                {"type": "TYPE", "value": "{amount}"},
                {"type": "CLICK", "element_id": "card"},
                {"type": "TYPE", "element_id": "card", "value": "{card}"},
                {"type": "CLICK", "element_id": "description"},
                {"type": "TYPE", "value": "{description}"},
                {"type": "CLICK", "element_id": "pay_btn"}
            ]
        },
        "form": {
            "screens": [
                {
                    "id": "form_screen",
                    "name": "Data Entry Form",
                    "elements": [
                        {"id": "field1", "type": "text", "label": "Name"},
                        {"id": "field2", "type": "text", "label": "Email"},
                        {"id": "field3", "type": "text", "label": "Phone"},
                        {"id": "field4", "type": "select", "label": "Category",
                         "options": ["Option A", "Option B", "Option C"]},
                        {"id": "submit_btn", "type": "button", "label": "Submit"}
                    ]
                }
            ],
            "actions": [
                {"type": "CLICK", "element_id": "field1"},
                {"type": "TYPE", "value": "{name}"},
                {"type": "CLICK", "element_id": "field2"},
                {"type": "TYPE", "value": "{email}"},
                {"type": "CLICK", "element_id": "field3"},
                {"type": "TYPE", "value": "{phone}"},
                {"type": "CLICK", "element_id": "field4"},
                {"type": "TYPE", "element_id": "field4", "value": "{category}"},
                {"type": "CLICK", "element_id": "submit_btn"}
            ]
        },
        "list_detail": {
            "screens": [
                {
                    "id": "list_screen",
                    "name": "List View",
                    "elements": [
                        {"id": "search", "type": "text", "label": "Search"},
                        {"id": "filter", "type": "select", "label": "Filter",
                         "options": ["All", "Active", "Pending", "Completed"]},
                        {"id": "new_btn", "type": "button", "label": "New Item"},
                        {"id": "item_1", "type": "button", "label": "Item 1"},
                    ]
                },
                {
                    "id": "detail_screen", 
                    "name": "Detail View",
                    "elements": [
                        {"id": "edit_btn", "type": "button", "label": "Edit"},
                        {"id": "delete_btn", "type": "button", "label": "Delete"},
                        {"id": "back_btn", "type": "button", "label": "Back"}
                    ]
                }
            ],
            "actions": [
                {"type": "CLICK", "element_id": "search"},
                {"type": "TYPE", "value": "{search_term}"},
                {"type": "CLICK", "element_id": "item_1"},
                {"type": "WAIT", "duration": 1000},
                {"type": "CLICK", "element_id": "back_btn"}
            ]
        },
        "confirmation": {
            "screens": [
                {
                    "id": "confirm_screen",
                    "name": "Confirmation",
                    "elements": [
                        {"id": "confirm_btn", "type": "button", "label": "Confirm"},
                        {"id": "cancel_btn", "type": "button", "label": "Cancel"}
                    ]
                }
            ],
            "actions": [
                {"type": "WAIT", "duration": 500},
                {"type": "CLICK", "element_id": "confirm_btn"}
            ]
        },
        "dashboard": {
            "screens": [
                {
                    "id": "dashboard_screen",
                    "name": "Dashboard",
                    "elements": [
                        {"id": "chart_widget", "type": "button", "label": "Revenue Chart", "tooltip": "View detailed revenue breakdown"},
                        {"id": "threshold_slider", "type": "slider", "label": "Alert Threshold", "min": 0, "max": 100, "value": 50, "tooltip": "Drag to set alert threshold"},
                        {"id": "export_btn", "type": "button", "label": "Export", "tooltip": "Export data as CSV"},
                        {"id": "settings_btn", "type": "button", "label": "Settings", "tooltip": "Open dashboard settings"},
                    ]
                }
            ],
            "actions": [
                {"type": "HOVER", "element_id": "chart_widget"},
                {"type": "DRAG", "element_id": "threshold_slider", "value": "75"},
                {"type": "HOVER", "element_id": "export_btn"},
                {"type": "CLICK", "element_id": "export_btn"},
            ]
        }
    }
    
    def __init__(self, llm_generator: Optional[LLMDataGenerator] = None):
        """
        Initialize generator.
        
        Args:
            llm_generator: Optional LLM client for advanced generation
        """
        self.llm = llm_generator
        self._llm_data: Optional[Dict[str, List[str]]] = None
        self._data_indices: Dict[str, int] = {}

        # pydantic-ai agents for validated LLM structured output
        self._categories_agent: Optional[Agent] = None
        self._screens_agent: Optional[Agent] = None
        self._actions_agent: Optional[Agent] = None

        if llm_generator and llm_generator.api_key:
            self._init_agents(llm_generator.api_key, llm_generator.model)
    
    def _init_agents(self, api_key: str, model_name: str):
        """Create pydantic-ai agents for structured LLM output with validation."""
        provider = GoogleProvider(api_key=api_key)
        model = GoogleModel(model_name, provider=provider)

        try:
            self._categories_agent = Agent(
                model,
                output_type=LLMCategoryList,
                retries=2,
            )
        except Exception as e:
            logger.warning(f"Failed to initialise categories agent: {e}")
            self._categories_agent = None

        try:
            self._screens_agent = Agent(
                model,
                output_type=LLMScreenList,
                retries=2,
            )
        except Exception as e:
            logger.warning(f"Failed to initialise screens agent: {e}")
            self._screens_agent = None

        try:
            self._actions_agent = Agent(
                model,
                output_type=LLMActionList,
                retries=3,
            )
        except Exception as e:
            logger.warning(f"Failed to initialise actions agent: {e}")
            self._actions_agent = None

        if self._categories_agent or self._screens_agent or self._actions_agent:
            logger.info("pydantic-ai agents initialised for structured LLM output")
        else:
            logger.warning("All pydantic-ai agents failed to initialise; structured validation disabled")
    
    async def generate(
        self,
        prompt: str,
        app_name: str = "Generated App",
        duration_minutes: float = 5.0,
        num_iterations: int = 3
    ) -> dict:
        """
        Generate a workflow from a natural language prompt.
        
        Args:
            prompt: Description of desired workflow
            app_name: Name for the generated app
            duration_minutes: Target duration
            num_iterations: How many times to repeat the workflow
            
        Returns:
            Complete workflow definition
        """
        logger.info(f"Generating workflow from prompt: {prompt[:50]}...")
        
        # Pre-generate LLM data if available
        if self.llm and self.llm.available:
            logger.info("Generating contextual data with LLM...")
            try:
                self._llm_data = await self.llm.generate_workflow_data(prompt, num_iterations * 5 + 10)
                logger.info("LLM data generation complete")
            except Exception as e:
                logger.warning(f"LLM data generation failed, using fallback: {e}")
                self._llm_data = None
        
        # Parse prompt to identify workflow components
        components = self._parse_prompt(prompt)
        
        # Build workflow from components
        screens = []
        actions = []
        screen_idx = 0
        action_idx = 0
        
        for component in components:
            template = self.TEMPLATES.get(component, self.TEMPLATES["form"])
            
            # Add screens
            for screen in template["screens"]:
                screen_copy = screen.copy()
                screen_copy["id"] = f"{screen['id']}_{screen_idx}"
                screen_copy["elements"] = [
                    {**e, "id": f"{e['id']}_{screen_idx}"} 
                    for e in screen.get("elements", [])
                ]
                screens.append(screen_copy)
                screen_idx += 1
            
            # Add actions with data substitution
            for action in template["actions"]:
                action_copy = action.copy()
                action_copy["id"] = f"action_{action_idx}"
                action_copy["screen_id"] = screens[-1]["id"] if screens else None
                
                # Substitute placeholders
                if "element_id" in action_copy:
                    action_copy["element_id"] = f"{action['element_id']}_{screen_idx-1}"
                
                if "value" in action_copy and isinstance(action_copy["value"], str):
                    action_copy["value"] = self._substitute_value(action_copy["value"])
                
                actions.append(action_copy)
                action_idx += 1
        
        # Generate iterations
        if num_iterations > 1:
            base_actions = actions.copy()
            for i in range(1, num_iterations):
                for action in base_actions:
                    action_copy = action.copy()
                    action_copy["id"] = f"{action['id']}_iter{i}"
                    # Re-substitute values for variation
                    if "value" in action_copy:
                        val = action_copy.get("value", "")
                        if "@" in str(val):
                            action_copy["value"] = self._get_llm_value("email") or DataGenerator.email()
                        elif str(val).replace(".", "").replace(",", "").isdigit():
                            action_copy["value"] = self._get_llm_value("amount") or DataGenerator.amount()
                        elif "P@ss" in str(val) or "pass" in str(val).lower():
                            action_copy["value"] = self._get_llm_value("password") or DataGenerator.password()
                    actions.append(action_copy)
        
        workflow = {
            "id": f"prompt_workflow_{uuid.uuid4().hex[:8]}",
            "name": app_name,
            "description": f"Generated from prompt: {prompt}",
            "created_at": datetime.now().isoformat(),
            "source": "prompt",
            "prompt": prompt,
            "screens": screens,
            "actions": actions,
            "iterations": num_iterations,  # For orchestrator to loop through workflow
            "start_screen_id": screens[0]["id"] if screens else None,
            "data_source": "llm" if self._llm_data else "static"
        }
        
        return workflow
    
    async def generate_full_workflow_with_llm(self, prompt: str, app_name: str = "Generated App", num_iterations: int = 1) -> dict:
        """
        Use LLM as an AGENT to iteratively build comprehensive workflow.
        
        Makes multiple API calls to:
        1. Plan the workflow structure
        2. Generate screens in batches by category
        3. Generate actions for the screens
        
        This agent approach creates much richer, realistic workflows.
        """
        if not self.llm or not self.llm.available:
            return await self.generate(prompt, app_name, num_iterations=num_iterations)
        
        logger.info(f"🤖 Starting workflow agent for: {prompt[:50]}...")
        all_screens = []
        
        # STEP 1: Plan the workflow - what categories of screens do we need?
        logger.info("📋 Step 1: Planning workflow structure...")
        categories = await self._plan_workflow_categories(prompt, app_name)
        logger.info(f"   Planned {len(categories)} screen categories")
        
        # STEP 2: Generate screens for each category (parallel where possible)
        logger.info("🏗️  Step 2: Generating screens by category...")
        for i, category in enumerate(categories):
            logger.info(f"   [{i+1}/{len(categories)}] Generating: {category['name']}...")
            screens = await self._generate_screens_for_category(
                prompt, app_name, category, all_screens
            )
            all_screens.extend(screens)
            logger.info(f"   Added {len(screens)} screens (total: {len(all_screens)})")
        
        # STEP 3: Check if we have enough screens, expand if needed
        if len(all_screens) < 15:
            logger.info("📈 Step 3: Expanding with additional screens...")
            additional = await self._generate_additional_screens(prompt, all_screens)
            all_screens.extend(additional)
            logger.info(f"   Added {len(additional)} more screens (total: {len(all_screens)})")
        
        # STEP 4: Add error/exception screens (realistic workflow interruptions)
        logger.info("⚠️  Step 4: Adding error/exception screens...")
        error_screens = await self._generate_error_screens(prompt, all_screens)
        all_screens.extend(error_screens)
        logger.info(f"   Added {len(error_screens)} error screens (total: {len(all_screens)})")
        
        # STEP 5: Generate actions in batches
        logger.info("🎬 Step 5: Generating user actions...")
        actions = await self._generate_actions_in_batches(prompt, all_screens)
        logger.info(f"   Generated {len(actions)} actions")
        
        # STEP 6: Inject error scenarios if not enough in actions
        error_screens = [s for s in all_screens if s.get("is_error_screen")]
        actions = self._inject_error_scenarios(actions, error_screens, all_screens)
        logger.info(f"   Final action count after error injection: {len(actions)}")

        # STEP 7: Ensure HOVER and DRAG coverage
        actions = self._inject_hover_and_drag(actions, all_screens)
        logger.info(f"   Final action count after hover/drag injection: {len(actions)}")
        
        # Build final workflow
        workflow = {
            "id": f"llm_workflow_{uuid.uuid4().hex[:8]}",
            "name": app_name,
            "description": f"Comprehensive workflow generated from: {prompt}",
            "created_at": datetime.now().isoformat(),
            "source": "llm_generated",
            "prompt": prompt,
            "iterations": num_iterations,
            "screens": all_screens,
            "actions": actions,
            "start_screen_id": all_screens[0]["id"] if all_screens else None,
            "data_source": "llm"
        }
        
        # Post-process
        workflow = self._assign_screen_ids(workflow)
        
        logger.info(f"✅ Workflow complete: {len(all_screens)} screens, {len(actions)} actions")
        return workflow
    
    async def _plan_workflow_categories(self, prompt: str, app_name: str) -> list:
        """Agent Step 1: Plan what categories of screens we need."""
        plan_prompt = f"""You are planning a comprehensive enterprise software application.

APPLICATION: {app_name}
CONTEXT: {prompt}

List the CATEGORIES of screens this application needs. Think like a real enterprise software architect.
Consider ALL aspects of a real business application:

Return a JSON array with 6-10 categories:
[
  {{"name": "Authentication & Security", "screen_count": 3, "examples": ["Login", "2FA", "Password Reset"]}},
  {{"name": "Dashboard & Navigation", "screen_count": 2, "examples": ["Main Dashboard", "Quick Actions"]}},
  {{"name": "Core Business Operations", "screen_count": 6, "examples": ["List View", "Detail View", "Entry Form"]}},
  ...
]

Include categories for:
- Authentication (login, security, password)
- Dashboards and home screens
- Main business operations (lists, forms, details)
- Search and filtering
- Reports and analytics
- Settings and configuration
- User management
- Help and support
- Confirmations and modals

Return your answer as a list of category objects."""

        try:
            result = await self._categories_agent.run(
                plan_prompt,
                model_settings={'temperature': 0.9, 'max_tokens': 4096},
            )
            return [c.model_dump() for c in result.output.categories]
        except Exception as e:
            logger.warning(f"Failed to plan categories: {e}")
        
        # Fallback categories
        return [
            {"name": "Authentication", "screen_count": 2, "examples": ["Login", "Dashboard"]},
            {"name": "Main Operations", "screen_count": 5, "examples": ["List", "Detail", "Form"]},
            {"name": "Reports", "screen_count": 3, "examples": ["Summary", "Detailed", "Export"]},
            {"name": "Settings", "screen_count": 2, "examples": ["Preferences", "Profile"]},
        ]
    
    async def _generate_screens_for_category(
        self, prompt: str, app_name: str, category: dict, existing_screens: list
    ) -> list:
        """Agent Step 2: Generate screens for a specific category."""
        existing_names = [s.get("name", "") for s in existing_screens]
        
        category_prompt = f"""Generate screens for the "{category['name']}" section of this application:

APPLICATION: {app_name}
CONTEXT: {prompt}
CATEGORY: {category['name']}
SUGGESTED SCREENS: {', '.join(category.get('examples', []))}
TARGET COUNT: {category.get('screen_count', 4)} screens

EXISTING SCREENS (don't duplicate): {', '.join(existing_names) if existing_names else 'None yet'}

For each screen, include 8-15 realistic UI elements. Think about what a real enterprise app would have:
- Form fields with proper types (text, email, phone, date, number, password)
- Dropdowns with realistic options (not just "Option A, B, C")
- Action buttons (Save, Cancel, Submit, Back, Next, Delete, Edit)
- Sliders for adjustable thresholds, percentages, or ranges (type "slider" with min/max/value)

Include at least 1 slider element across your screens (e.g. a threshold, priority level, discount percentage, volume control, or similar adjustable setting). Use type "slider" with min, max, and value fields.

ELEMENT TYPE RULES — these are strictly enforced:
- Use "text", "email", "password", "number", "date" for fields the user types into
- Use "select" for dropdowns
- Use "button" for clickable actions
- Use "slider" for adjustable ranges (MUST include min, max, value)
- Use "label" ONLY for read-only display values (e.g. on confirmation/summary screens). ALWAYS set the "value" field when using type "label".
- NEVER use "label" for form field headings — the label property on inputs already handles that

CRITICAL: Every element MUST have a REAL, DESCRIPTIVE label that describes its purpose.
NEVER use generic names like "field_1", "field_12", "input_3", "text_5", etc.
ALWAYS use meaningful labels like "Customer Name", "Invoice Number", "Ship Date", "Total Amount", etc.

Return ONLY a JSON array of screens. Here is a form screen example and a read-only confirmation screen example:
[
  {{
    "id": "customer_entry_screen",
    "name": "Customer Entry",
    "description": "Enter customer information",
    "elements": [
      {{"id": "customer_name", "type": "text", "label": "Customer Name"}},
      {{"id": "customer_email", "type": "email", "label": "Email Address"}},
      {{"id": "account_status", "type": "select", "label": "Account Status", "options": ["Active", "Suspended", "Closed"]}},
      {{"id": "priority_slider", "type": "slider", "label": "Priority Level", "min": 0, "max": 100, "value": 50, "tooltip": "Set priority level"}},
      {{"id": "save_customer_btn", "type": "button", "label": "Save Customer"}}
    ]
  }},
  {{
    "id": "order_confirmation_screen",
    "name": "Order Confirmation",
    "description": "Displays order summary after submission",
    "elements": [
      {{"id": "order_id_display", "type": "label", "label": "Order ID", "value": "#ORD-2026-1234"}},
      {{"id": "total_display", "type": "label", "label": "Total Amount", "value": "$1,250.00"}},
      {{"id": "status_display", "type": "label", "label": "Status", "value": "Confirmed"}},
      {{"id": "print_btn", "type": "button", "label": "Print Confirmation"}}
    ]
  }}
]

Generate {category.get('screen_count', 4)} detailed screens."""

        try:
            result = await self._screens_agent.run(
                category_prompt,
                model_settings={'temperature': 0.9, 'max_tokens': 4096},
            )
            screens = [s.model_dump() for s in result.output.screens]
            for screen in screens:
                if not screen.get("id"):
                    screen["id"] = f"screen_{uuid.uuid4().hex[:6]}"
            return screens
        except Exception as e:
            logger.warning(f"Failed to generate screens for {category['name']}: {e}")
        
        return []
    
    async def _generate_additional_screens(self, prompt: str, existing_screens: list) -> list:
        """Agent Step 3: Generate more screens if we don't have enough."""
        existing_names = [s.get("name", "") for s in existing_screens]
        
        expand_prompt = f"""This enterprise application needs MORE screens to be realistic.

CONTEXT: {prompt}
CURRENT SCREENS ({len(existing_screens)}): {', '.join(existing_names)}

Real enterprise software has many more screens. Add screens for things like:
- Advanced search with multiple filters
- Bulk import/export wizards
- Print preview and print settings
- Email/notification templates
- Audit logs and activity history
- Batch operations
- Data validation screens
- Loading/progress screens
- Empty states
- Onboarding/tutorial screens
- Keyboard shortcuts help
- About/version info

CRITICAL: Every element MUST have a REAL, DESCRIPTIVE label.
NEVER use generic names like "field_1", "field_12", "input_3", etc.
ALWAYS use meaningful labels like "Search Query", "Export Format", "Date Range", etc.

Generate 8-12 MORE unique screens that would realistically exist."""

        try:
            result = await self._screens_agent.run(
                expand_prompt,
                model_settings={'temperature': 0.9, 'max_tokens': 4096},
            )
            return [s.model_dump() for s in result.output.screens]
        except Exception as e:
            logger.warning(f"Failed to generate additional screens: {e}")
        
        return []
    
    async def _generate_error_screens(self, prompt: str, existing_screens: list) -> list:
        """Agent Step 4: Generate realistic error/exception screens."""
        
        error_prompt = f"""Generate ERROR and EXCEPTION screens for this enterprise application.

CONTEXT: {prompt}

Real enterprise applications encounter errors. Generate 3-5 realistic error/modal screens that users might see:

TYPES OF ERRORS TO INCLUDE (pick 3-5 relevant ones):
- Duplicate record: "A record with this ID/name already exists"
- Validation error: "Please fill in all required fields" or "Invalid format"
- Database connection: "Unable to connect to database. Please try again."
- Permission denied: "You don't have permission to perform this action"
- Session timeout: "Your session has expired. Please log in again."
- Network error: "Network connection lost. Check your internet connection."
- Conflict: "This record was modified by another user. Please refresh."
- Not found: "The requested record could not be found"
- Server error: "An unexpected error occurred. Error code: 500"
- Insufficient funds/inventory: "Insufficient inventory to complete this order"
- Business rule violation: "Cannot delete a customer with open orders"
- Rate limit: "Too many requests. Please wait before trying again."
- Data integrity: "Cannot modify record - related records exist"

Return ONLY a JSON array:
[
  {{
    "id": "error_duplicate_record",
    "name": "Duplicate Record Error",
    "description": "Error shown when user tries to create a record that already exists",
    "is_error_screen": true,
    "elements": [
      {{"id": "error_icon", "type": "icon", "label": "⚠️"}},
      {{"id": "error_title", "type": "label", "label": "Duplicate Entry"}},
      {{"id": "error_message", "type": "label", "label": "A customer with this email address already exists in the system."}},
      {{"id": "error_details", "type": "label", "label": "Please use a different email or search for the existing record."}},
      {{"id": "view_existing_btn", "type": "button", "label": "View Existing Record"}},
      {{"id": "try_again_btn", "type": "button", "label": "Try Again"}},
      {{"id": "cancel_btn", "type": "button", "label": "Cancel"}}
    ]
  }}
]

Make error messages SPECIFIC to the application context ({prompt}).
Generate 3-5 error screens."""

        try:
            result = await self._screens_agent.run(
                error_prompt,
                model_settings={'temperature': 0.9, 'max_tokens': 4096},
            )
            screens = [s.model_dump() for s in result.output.screens]
            for screen in screens:
                screen["is_error_screen"] = True
                if not screen.get("id"):
                    screen["id"] = f"error_{uuid.uuid4().hex[:6]}"
            return screens
        except Exception as e:
            logger.warning(f"Failed to generate error screens: {e}")
        
        # Fallback error screens
        return self._get_fallback_error_screens(prompt)
    
    def _get_fallback_error_screens(self, prompt: str) -> list:
        """Generate fallback error screens when LLM fails."""
        return [
            {
                "id": "error_duplicate",
                "name": "Duplicate Record Error",
                "description": "Record already exists",
                "is_error_screen": True,
                "elements": [
                    {"id": "error_icon", "type": "icon", "label": "⚠️"},
                    {"id": "error_title", "type": "label", "label": "Duplicate Entry"},
                    {"id": "error_message", "type": "label", "label": "A record with this ID already exists. Please use a different identifier."},
                    {"id": "ok_btn", "type": "button", "label": "OK"},
                    {"id": "cancel_btn", "type": "button", "label": "Cancel"}
                ]
            },
            {
                "id": "error_validation",
                "name": "Validation Error",
                "description": "Required fields missing",
                "is_error_screen": True,
                "elements": [
                    {"id": "error_icon", "type": "icon", "label": "❌"},
                    {"id": "error_title", "type": "label", "label": "Required Fields Missing"},
                    {"id": "error_message", "type": "label", "label": "Please fill in all required fields before submitting."},
                    {"id": "error_field_list", "type": "label", "label": "• Name\n• Email\n• Phone"},
                    {"id": "go_back_btn", "type": "button", "label": "Go Back"}
                ]
            },
            {
                "id": "error_connection",
                "name": "Connection Error",
                "description": "Database connection failed",
                "is_error_screen": True,
                "elements": [
                    {"id": "error_icon", "type": "icon", "label": "🔌"},
                    {"id": "error_title", "type": "label", "label": "Connection Failed"},
                    {"id": "error_message", "type": "label", "label": "Unable to connect to the database. Please check your network connection and try again."},
                    {"id": "retry_btn", "type": "button", "label": "Retry"},
                    {"id": "work_offline_btn", "type": "button", "label": "Work Offline"}
                ]
            },
            {
                "id": "error_permission",
                "name": "Permission Denied",
                "description": "User lacks permission",
                "is_error_screen": True,
                "elements": [
                    {"id": "error_icon", "type": "icon", "label": "🔒"},
                    {"id": "error_title", "type": "label", "label": "Access Denied"},
                    {"id": "error_message", "type": "label", "label": "You don't have permission to perform this action. Contact your administrator."},
                    {"id": "request_access_btn", "type": "button", "label": "Request Access"},
                    {"id": "go_back_btn", "type": "button", "label": "Go Back"}
                ]
            }
        ]
    
    async def _generate_actions_in_batches(self, prompt: str, screens: list) -> list:
        """Agent Step 4: Generate actions in batches to avoid token limits."""
        all_actions = []
        
        # Process screens in batches of 8
        batch_size = 8
        for i in range(0, len(screens), batch_size):
            batch = screens[i:i + batch_size]
            batch_num = (i // batch_size) + 1
            total_batches = (len(screens) + batch_size - 1) // batch_size
            
            logger.info(f"   Generating actions batch {batch_num}/{total_batches}...")
            
            actions = await self._generate_actions_for_screen_batch(prompt, batch, i == 0)
            all_actions.extend(actions)
        
        return all_actions
    
    async def _generate_actions_for_screen_batch(
        self, prompt: str, screens: list, is_first_batch: bool
    ) -> list:
        """Generate actions for a batch of screens."""
        # Separate error screens from normal screens
        normal_screens = [s for s in screens if not s.get("is_error_screen")]
        error_screens = [s for s in screens if s.get("is_error_screen")]
        
        screen_summary = []
        for s in normal_screens:
            sid = s.get("id") or s.get("screen_id")
            sname = s.get("name") or s.get("screen_name")
            elems = [
                f"{e.get('id') or e.get('element_id') or '?'}({e.get('type') or e.get('element_type') or '?'})"
                for e in s.get("elements", [])[:12]
            ]
            screen_summary.append(f"- {sid}: {sname}\n  Elements: {', '.join(elems)}")
        
        error_summary = []
        for s in error_screens:
            sid = s.get("id") or s.get("screen_id")
            sname = s.get("name") or s.get("screen_name")
            error_summary.append(f"- {sid}: {sname}")
        
        actions_prompt = f"""Generate user actions for these screens in an enterprise application:

CONTEXT: {prompt}

SCREENS:
{chr(10).join(screen_summary)}

{f'''ERROR SCREENS (use these occasionally after form submissions - about 20% of the time):
{chr(10).join(error_summary)}
When showing an error, navigate to the error screen, click OK/Retry, then continue workflow.''' if error_screens else ''}

Generate 15-25 realistic user actions for these screens. {'Start with login/authentication.' if is_first_batch else 'Continue the workflow from previous screens.'}

{'IMPORTANT: Include 2-3 error scenarios where after clicking Submit/Save, navigate to an error screen, handle the error (click OK, fix the issue), then retry successfully.' if error_screens else ''}

For TYPE actions, use placeholders: {{email}}, {{password}}, {{name}}, {{company}}, {{phone}}, {{amount}}, {{date}}, {{invoice}}, {{description}}, {{search_term}}

IMPORTANT: Every action must be an ATOMIC, single OS-level operation. Use ONLY these types (UPPERCASE):
- CLICK: a single mouse click on an element
- TYPE: keyboard text entry into the currently focused element
- SCROLL: mouse wheel scroll
- HOVER: mouse hover over an element
- DRAG: mouse drag from one position to another
- WAIT: pause/delay (no OS interaction)
- NAVIGATE: transition to a different screen

For dropdowns/selects: use CLICK to open the dropdown, then TYPE to filter/enter the value.
For text fields: use CLICK to focus the field, then TYPE to enter text.
NEVER combine a click-to-focus and typing into a single action.

Include 2-3 HOVER actions (before important button clicks) and 2 DRAG actions (on slider elements, if any exist). Don't overuse HOVER — only before key buttons like Submit, Save, or Authorize.

Return ONLY a JSON array:
[
  {{"type": "CLICK", "element_id": "element_id", "screen_id": "screen_id"}},
  {{"type": "TYPE", "element_id": "input_field", "value": "{{email}}", "screen_id": "screen_id"}},
  {{"type": "HOVER", "element_id": "submit_btn", "screen_id": "screen_id"}},
  {{"type": "CLICK", "element_id": "submit_btn", "screen_id": "screen_id"}},
  {{"type": "DRAG", "element_id": "threshold_slider", "value": "75", "screen_id": "screen_id"}},
  {{"type": "NAVIGATE", "target_screen_id": "next_screen", "screen_id": "current_screen"}},
  {{"type": "WAIT", "duration": 1000, "screen_id": "screen_id"}}
]

ALWAYS include screen_id for each action.
CRITICAL: screen_id MUST be the id of the screen that contains element_id. Only use element IDs and screen IDs from the SCREENS list above."""

        screens_deps = normal_screens + error_screens
        max_validation_retries = 2  # initial run + one retry with error feedback

        for attempt in range(max_validation_retries):
            try:
                if not self._actions_agent:
                    break
                result = await self._actions_agent.run(
                    actions_prompt,
                    deps={"screens": screens_deps},
                    model_settings={'temperature': 0.9, 'max_tokens': 4096},
                )
                action_list = result.output  # LLMActionList
                actions_pydantic = action_list.actions
                errors = _check_action_references(actions_pydantic, screens_deps)
                if errors:
                    if attempt < max_validation_retries - 1:
                        actions_prompt += (
                            "\n\nPREVIOUS RESPONSE HAD ERRORS - fix and try again:\n"
                            + "\n".join(errors)
                        )
                        continue
                    logger.warning(
                        "Action reference validation failed after retry; using fallback. Errors: %s",
                        errors[:5],
                    )
                    break
                actions = [a.model_dump() for a in actions_pydantic]
                for action in actions:
                    action["id"] = f"action_{uuid.uuid4().hex[:6]}"
                    if action.get("value") and isinstance(action["value"], str):
                        action["value"] = self._substitute_value(action["value"])
                return actions
            except Exception as e:
                logger.warning(f"Failed to generate actions for batch: {e}")
                break

        # Fallback
        return self._generate_basic_actions(screens)
    
    def _generate_basic_actions(self, screens: list) -> list:
        """Generate basic actions as fallback when LLM fails."""
        actions = []
        action_idx = 0
        
        for screen in screens:
            screen_id = screen.get("id")
            elements = screen.get("elements", [])
            
            for elem in elements:
                elem_id = elem.get("id")
                elem_type = elem.get("type", "button")
                
                if elem_type in ["text", "password", "email", "number", "date"]:
                    # CLICK to focus, then TYPE to enter value
                    actions.append({
                        "id": f"action_{action_idx}",
                        "type": "CLICK",
                        "element_id": elem_id,
                        "screen_id": screen_id
                    })
                    action_idx += 1
                    
                    # Determine value based on type
                    if elem_type == "email" or "email" in elem_id.lower():
                        value = DataGenerator.email()
                    elif elem_type == "password" or "password" in elem_id.lower():
                        value = DataGenerator.password()
                    elif elem_type == "number" or "amount" in elem_id.lower():
                        value = DataGenerator.amount()
                    elif elem_type == "date":
                        value = DataGenerator.date()
                    else:
                        value = DataGenerator.name()
                    
                    actions.append({
                        "id": f"action_{action_idx}",
                        "type": "TYPE",
                        "element_id": elem_id,
                        "value": value,
                        "screen_id": screen_id
                    })
                    action_idx += 1
                    
                elif elem_type == "select":
                    # Decompose select into CLICK (open dropdown) + TYPE (filter/choose)
                    options = elem.get("options", ["Option A", "Option B"])
                    selected = random.choice(options) if options else "Option A"
                    actions.append({
                        "id": f"action_{action_idx}",
                        "type": "CLICK",
                        "element_id": elem_id,
                        "screen_id": screen_id
                    })
                    action_idx += 1
                    actions.append({
                        "id": f"action_{action_idx}",
                        "type": "TYPE",
                        "element_id": elem_id,
                        "value": selected,
                        "screen_id": screen_id
                    })
                    action_idx += 1
                    
                elif elem_type in ("slider", "range"):
                    actions.append({
                        "id": f"action_{action_idx}",
                        "type": "DRAG",
                        "element_id": elem_id,
                        "value": str(random.randint(20, 90)),
                        "screen_id": screen_id
                    })
                    action_idx += 1

                elif elem_type == "button":
                    if random.random() < 0.2:
                        actions.append({
                            "id": f"action_{action_idx}",
                            "type": "HOVER",
                            "element_id": elem_id,
                            "screen_id": screen_id
                        })
                        action_idx += 1
                    actions.append({
                        "id": f"action_{action_idx}",
                        "type": "CLICK",
                        "element_id": elem_id,
                        "screen_id": screen_id
                    })
                    action_idx += 1
        
        return actions
    
    def _inject_error_scenarios(self, actions: list, error_screens: list, all_screens: list) -> list:
        """
        Inject error scenarios into the action flow.
        
        Looks for submit/save button clicks and randomly inserts error scenarios
        after ~15-20% of them.
        """
        if not error_screens or not actions:
            return actions
        
        # Find actions that could trigger errors (submit, save, create, etc.)
        trigger_keywords = ["submit", "save", "create", "add", "process", "confirm", "send", "post"]
        trigger_indices = []
        
        for i, action in enumerate(actions):
            if action.get("type") == "click":
                element_id = (action.get("element_id") or "").lower()
                if any(kw in element_id for kw in trigger_keywords):
                    trigger_indices.append(i)
        
        # Randomly select ~15-20% of triggers to show errors
        num_errors = max(1, len(trigger_indices) // 5)  # At least 1 error
        if len(trigger_indices) > 0:
            error_triggers = random.sample(trigger_indices, min(num_errors, len(trigger_indices)))
            error_triggers.sort(reverse=True)  # Process in reverse to maintain indices
            
            for trigger_idx in error_triggers:
                error_screen = random.choice(error_screens)
                current_screen_id = actions[trigger_idx].get("screen_id")
                
                # Find a dismiss button in the error screen
                dismiss_btn = None
                for elem in error_screen.get("elements", []):
                    if elem.get("type") == "button":
                        dismiss_btn = elem.get("id")
                        break
                
                # Create error scenario actions
                error_actions = [
                    {
                        "id": f"error_nav_{uuid.uuid4().hex[:6]}",
                        "type": "NAVIGATE",
                        "target_screen_id": error_screen.get("id"),
                        "screen_id": current_screen_id,
                        "_comment": "Error triggered - navigating to error screen"
                    },
                    {
                        "id": f"error_wait_{uuid.uuid4().hex[:6]}",
                        "type": "WAIT",
                        "duration": 2000,
                        "screen_id": error_screen.get("id"),
                        "_comment": "User reads error message"
                    }
                ]
                
                if dismiss_btn:
                    error_actions.append({
                        "id": f"error_dismiss_{uuid.uuid4().hex[:6]}",
                        "type": "CLICK",
                        "element_id": dismiss_btn,
                        "screen_id": error_screen.get("id"),
                        "_comment": "User dismisses error"
                    })
                
                # Navigate back to original screen to retry
                error_actions.append({
                    "id": f"error_return_{uuid.uuid4().hex[:6]}",
                    "type": "NAVIGATE",
                    "target_screen_id": current_screen_id,
                    "screen_id": error_screen.get("id"),
                    "_comment": "Return to fix and retry"
                })
                
                # Insert error actions after the trigger
                for j, err_action in enumerate(error_actions):
                    actions.insert(trigger_idx + 1 + j, err_action)
        
        return actions

    def _inject_hover_and_drag(self, actions: list, screens: list) -> list:
        """Guarantee HOVER and DRAG coverage in every generated workflow.

        HOVER: Insert a HOVER action before ~20% of CLICK actions on buttons.
        DRAG:  Find or inject a slider element on a suitable screen, then add
               a DRAG action targeting it.
        """
        if not actions or not screens:
            return actions

        # --- HOVER injection (skip if LLM already generated enough) ---
        existing_hovers = sum(1 for a in actions if a.get("type") == "HOVER")
        if existing_hovers < 2:
            click_indices = [
                i for i, a in enumerate(actions)
                if a.get("type") == "CLICK"
            ]
            hovers_to_add = 2 - existing_hovers
            if click_indices:
                chosen = random.sample(click_indices, min(hovers_to_add, len(click_indices)))
                chosen.sort(reverse=True)
                for idx in chosen:
                    action = actions[idx]
                    hover = {
                        "id": f"hover_{uuid.uuid4().hex[:6]}",
                        "type": "HOVER",
                        "element_id": action.get("element_id"),
                        "screen_id": action.get("screen_id"),
                    }
                    actions.insert(idx, hover)

        # --- DRAG injection (skip if LLM already generated enough) ---
        existing_drags = sum(1 for a in actions if a.get("type") == "DRAG")
        if existing_drags >= 2:
            return actions

        # Look for an existing slider element across all screens
        slider_screen_id = None
        slider_element_id = None
        for screen in screens:
            if screen.get("is_error_screen"):
                continue
            for elem in screen.get("elements", []):
                if elem.get("type") in ("slider", "range"):
                    slider_screen_id = screen.get("id")
                    slider_element_id = elem.get("id")
                    break
            if slider_element_id:
                break

        # If no slider element exists, inject one into a settings/config-like
        # screen, or the last non-error screen as a fallback.
        if not slider_element_id:
            target_screen = None
            settings_keywords = ("setting", "config", "preference", "dashboard", "option", "admin")
            for screen in screens:
                if screen.get("is_error_screen"):
                    continue
                sid = (screen.get("id") or "").lower()
                sname = (screen.get("name") or "").lower()
                if any(kw in sid or kw in sname for kw in settings_keywords):
                    target_screen = screen
                    break
            if not target_screen:
                non_error = [s for s in screens if not s.get("is_error_screen")]
                if non_error:
                    target_screen = non_error[-1]

            if target_screen:
                slider_element_id = f"threshold_slider_{uuid.uuid4().hex[:4]}"
                slider_screen_id = target_screen.get("id")
                target_screen.setdefault("elements", []).append({
                    "id": slider_element_id,
                    "type": "slider",
                    "label": "Threshold",
                    "min": 0,
                    "max": 100,
                    "value": 50,
                    "tooltip": "Drag to adjust threshold",
                })

        if slider_element_id and slider_screen_id:
            # Find a good spot: right before a CLICK on the same screen, or at the end
            insert_idx = len(actions)
            for i, a in enumerate(actions):
                if a.get("screen_id") == slider_screen_id and a.get("type") == "CLICK":
                    insert_idx = i
                    break
            drag_action = {
                "id": f"drag_{uuid.uuid4().hex[:6]}",
                "type": "DRAG",
                "element_id": slider_element_id,
                "value": str(random.randint(25, 90)),
                "screen_id": slider_screen_id,
            }
            actions.insert(insert_idx, drag_action)

        return actions
    
    def _assign_screen_ids(self, workflow: dict) -> dict:
        """
        Post-process LLM workflow: use canonical screen/element keys and overwrite
        action screen_id from element_to_screen when element_id is known.
        """
        screens = workflow.get("screens", [])
        actions = workflow.get("actions", [])
        
        if not screens or not actions:
            return workflow
        
        # Canonical screen id per screen
        def screen_id(s: dict) -> str:
            return s.get("id") or s.get("screen_id") or ""
        
        def elem_id(e: dict) -> str:
            return e.get("id") or e.get("element_id") or ""
        
        valid_screen_ids = {screen_id(s) for s in screens if screen_id(s)}
        element_to_screen: Dict[str, str] = {}
        for screen in screens:
            sid = screen_id(screen)
            if not sid:
                continue
            for elem in screen.get("elements", []):
                eid = elem_id(elem)
                if eid:
                    element_to_screen[eid] = sid
        
        current_screen_id = screen_id(screens[0]) if screens else None
        
        for action in actions:
            eid = action.get("element_id") or action.get("target_element_id")
            # Overwrite screen_id from element map when we know which screen has this element
            if eid and eid in element_to_screen:
                action["screen_id"] = element_to_screen[eid]
                current_screen_id = action["screen_id"]
                continue
            # No element or unknown element: keep or set from current
            if action.get("screen_id") and action["screen_id"] in valid_screen_ids:
                current_screen_id = action["screen_id"]
            else:
                action["screen_id"] = current_screen_id or (screen_id(screens[0]) if screens else "")
        
        workflow["actions"] = actions
        return workflow
    
    def _get_llm_value(self, data_type: str) -> Optional[str]:
        """Get a value from LLM-generated data."""
        if not self._llm_data or data_type not in self._llm_data:
            return None
        
        values = self._llm_data[data_type]
        if not values:
            return None
        
        idx = self._data_indices.get(data_type, 0)
        value = values[idx % len(values)]
        self._data_indices[data_type] = idx + 1
        
        return value
    
    def _parse_prompt(self, prompt: str) -> List[str]:
        """Parse prompt to identify workflow components."""
        prompt_lower = prompt.lower()
        components = []
        
        # Detect components from keywords
        if any(w in prompt_lower for w in ["login", "sign in", "authenticate", "credentials"]):
            components.append("login")
        
        if any(w in prompt_lower for w in ["payment", "pay", "transaction", "charge", "invoice"]):
            components.append("payment")
        
        if any(w in prompt_lower for w in ["form", "entry", "input", "fill", "record"]):
            components.append("form")
        
        if any(w in prompt_lower for w in ["list", "table", "browse", "search", "view"]):
            components.append("list_detail")
        
        if any(w in prompt_lower for w in ["confirm", "submit", "complete", "finish"]):
            components.append("confirmation")
        
        # Default to form if nothing detected
        if not components:
            components = ["login", "form", "confirmation"]
        
        return components
    
    def _substitute_value(self, value: str) -> str:
        """Substitute placeholder values with generated data."""
        import re
        
        # Known placeholder mappings
        known_placeholders = {
            "email": lambda: self._get_llm_value("email") or DataGenerator.email(),
            "password": lambda: self._get_llm_value("password") or DataGenerator.password(),
            "name": lambda: self._get_llm_value("person_name") or DataGenerator.name(),
            "username": lambda: self._get_llm_value("email") or DataGenerator.email().split("@")[0],
            "company": lambda: self._get_llm_value("vendor_name") or DataGenerator.company(),
            "vendor": lambda: self._get_llm_value("vendor_name") or DataGenerator.company(),
            "phone": lambda: self._get_llm_value("phone") or DataGenerator.phone(),
            "amount": lambda: self._get_llm_value("amount") or DataGenerator.amount(),
            "price": lambda: self._get_llm_value("amount") or DataGenerator.amount(),
            "cost": lambda: self._get_llm_value("amount") or DataGenerator.amount(),
            "total": lambda: self._get_llm_value("amount") or DataGenerator.amount(),
            "date": lambda: self._get_llm_value("date") or DataGenerator.date(),
            "invoice": lambda: self._get_llm_value("invoice_number") or DataGenerator.invoice_number(),
            "description": lambda: self._get_llm_value("description") or f"Item {random.randint(1000, 9999)}",
            "search": lambda: self._get_llm_value("vendor_name") or DataGenerator.company()[:10],
            "search_term": lambda: self._get_llm_value("vendor_name") or DataGenerator.company()[:10],
            "card": lambda: DataGenerator.card_number(),
            "category": lambda: random.choice(["Category A", "Category B", "Category C"]),
            "status": lambda: random.choice(["Active", "Pending", "Completed", "In Progress"]),
            "type": lambda: random.choice(["Type A", "Type B", "Standard", "Premium"]),
            "id": lambda: f"ID-{random.randint(10000, 99999)}",
            "number": lambda: str(random.randint(1, 1000)),
            "quantity": lambda: str(random.randint(1, 100)),
            "qty": lambda: str(random.randint(1, 100)),
            "item": lambda: f"Item {random.randint(1000, 9999)}",
            "product": lambda: random.choice(["Widget A", "Product B", "Component C", "Part D"]),
            "sku": lambda: f"SKU-{random.randint(10000, 99999)}",
            "code": lambda: f"CODE-{random.randint(1000, 9999)}",
            "reference": lambda: f"REF-{random.randint(10000, 99999)}",
            "address": lambda: f"{random.randint(100, 9999)} Main St",
            "city": lambda: random.choice(["New York", "Los Angeles", "Chicago", "Houston", "Phoenix"]),
            "state": lambda: random.choice(["NY", "CA", "IL", "TX", "AZ", "FL"]),
            "zip": lambda: f"{random.randint(10000, 99999)}",
            "country": lambda: random.choice(["USA", "United States", "Canada", "UK"]),
            "notes": lambda: random.choice(["See attached", "Priority order", "Rush delivery", "Standard terms"]),
            "comment": lambda: random.choice(["Approved", "Reviewed", "Updated", "Verified"]),
            "user": lambda: self._get_llm_value("person_name") or DataGenerator.name(),
            "customer": lambda: self._get_llm_value("person_name") or DataGenerator.name(),
            "employee": lambda: self._get_llm_value("person_name") or DataGenerator.name(),
            "manager": lambda: self._get_llm_value("person_name") or DataGenerator.name(),
            "department": lambda: random.choice(["Sales", "Finance", "Operations", "HR", "IT"]),
            "location": lambda: random.choice(["Warehouse A", "Building B", "Site C", "Main Office"]),
            "warehouse": lambda: random.choice(["Warehouse A", "Warehouse B", "Main Storage"]),
            "bin": lambda: f"BIN-{random.choice('ABCD')}{random.randint(1, 99):02d}",
            "lot": lambda: f"LOT-{random.randint(1000, 9999)}",
            "serial": lambda: f"SN-{random.randint(100000, 999999)}",
            "batch": lambda: f"BATCH-{random.randint(1000, 9999)}",
            "po": lambda: f"PO-{random.randint(10000, 99999)}",
            "order": lambda: f"ORD-{random.randint(10000, 99999)}",
            "tracking": lambda: f"TRK{random.randint(100000000, 999999999)}",
            "weight": lambda: f"{random.uniform(0.5, 100):.1f}",
            "dimension": lambda: f"{random.randint(1, 100)}x{random.randint(1, 100)}x{random.randint(1, 100)}",
            "percent": lambda: f"{random.randint(0, 100)}",
            "rate": lambda: f"{random.uniform(0, 25):.2f}",
            "tax": lambda: f"{random.uniform(5, 15):.2f}",
            "discount": lambda: f"{random.randint(0, 30)}",
        }
        
        # Find all {placeholder} patterns in the value
        placeholders = re.findall(r'\{(\w+)\}', value)
        
        for placeholder in placeholders:
            placeholder_lower = placeholder.lower()
            full_placeholder = "{" + placeholder + "}"
            
            # Try exact match first
            if placeholder_lower in known_placeholders:
                replacement = known_placeholders[placeholder_lower]()
                value = value.replace(full_placeholder, str(replacement))
            else:
                # Try partial match (e.g., "itemNumber" matches "number", "customerName" matches "name")
                matched = False
                for key, generator in known_placeholders.items():
                    if key in placeholder_lower:
                        value = value.replace(full_placeholder, str(generator()))
                        matched = True
                        break
                
                # If no match, generate a generic value based on the placeholder name
                if not matched:
                    if any(x in placeholder_lower for x in ["num", "id", "code", "ref"]):
                        value = value.replace(full_placeholder, str(random.randint(1000, 99999)))
                    elif any(x in placeholder_lower for x in ["name", "title", "label"]):
                        value = value.replace(full_placeholder, DataGenerator.name() if "name" in placeholder_lower else f"Item {random.randint(100, 999)}")
                    elif any(x in placeholder_lower for x in ["date", "time"]):
                        value = value.replace(full_placeholder, DataGenerator.date())
                    elif any(x in placeholder_lower for x in ["amount", "price", "cost", "value", "total"]):
                        value = value.replace(full_placeholder, DataGenerator.amount())
                    else:
                        # Generic fallback
                        value = value.replace(full_placeholder, f"Value{random.randint(100, 999)}")
        
        return value


# =============================================================================
# CLI Integration
# =============================================================================

def generate_extended_session(
    base_workflow_path: Path,
    output_path: Path,
    duration_hours: float = 1.0,
    variation: float = 0.3,
    gemini_key: Optional[str] = None
) -> Path:
    """CLI helper to generate extended session."""
    with open(base_workflow_path) as f:
        base = json.load(f)
    
    llm = LLMDataGenerator(api_key=gemini_key) if gemini_key else None
    extender = WorkflowExtender(base, llm_generator=llm)
    
    # Run async
    extended = asyncio.run(extender.generate(
        duration_hours=duration_hours,
        variation_level=variation
    ))
    
    with open(output_path, "w") as f:
        json.dump(extended, f, indent=2)
    
    return output_path


async def generate_from_prompt(
    prompt: str,
    output_path: Path,
    app_name: str = "Generated App",
    num_iterations: int = 3,
    gemini_key: Optional[str] = None,
    use_llm_structure: bool = False
) -> Path:
    """CLI helper to generate workflow from prompt."""
    llm = LLMDataGenerator(api_key=gemini_key) if gemini_key else None
    generator = PromptWorkflowGenerator(llm_generator=llm)
    
    if use_llm_structure and llm and llm.available:
        workflow = await generator.generate_full_workflow_with_llm(prompt, app_name, num_iterations=num_iterations)
    else:
        workflow = await generator.generate(
            prompt=prompt,
            app_name=app_name,
            num_iterations=num_iterations
        )
    
    with open(output_path, "w") as f:
        json.dump(workflow, f, indent=2)
    
    if llm:
        await llm.close()
    
    return output_path
