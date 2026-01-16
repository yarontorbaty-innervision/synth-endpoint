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
from typing import Any, Dict, List, Optional
import logging

logger = logging.getLogger(__name__)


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
    
    def __init__(self, api_key: Optional[str] = None, model: str = "gemini-2.0-flash"):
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
    
    async def _call_gemini(self, prompt: str) -> str:
        """Make a call to Gemini API."""
        if not self.api_key:
            raise ValueError("No Gemini API key configured")
        
        client = await self._get_client()
        
        response = await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            headers={
                "Content-Type": "application/json",
                "X-goog-api-key": self.api_key
            },
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.9,
                    "maxOutputTokens": 2048
                }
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
                    "type": "wait",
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
        action_type = action.get("type", "click")
        
        if action_type == "wait":
            return (action.get("duration") or 1000) / 1000
        elif action_type == "type":
            text = str(action.get("value", ""))
            return len(text) * 0.1  # ~100ms per character
        elif action_type == "navigate":
            return 1.5
        else:
            return 0.5  # clicks, selects, etc.
    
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
        action_type = action.get("type", "")
        
        if action_type == "type":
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
        
        elif action_type == "select":
            # Could vary select options if we knew the options
            pass
        
        elif action_type == "wait":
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
                {"type": "click", "element_id": "username"},
                {"type": "type", "value": "{email}"},
                {"type": "click", "element_id": "password"},
                {"type": "type", "value": "{password}"},
                {"type": "click", "element_id": "login_btn"}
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
                {"type": "click", "element_id": "amount"},
                {"type": "type", "value": "{amount}"},
                {"type": "select", "element_id": "card", "value": "{card}"},
                {"type": "click", "element_id": "description"},
                {"type": "type", "value": "{description}"},
                {"type": "click", "element_id": "pay_btn"}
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
                {"type": "click", "element_id": "field1"},
                {"type": "type", "value": "{name}"},
                {"type": "click", "element_id": "field2"},
                {"type": "type", "value": "{email}"},
                {"type": "click", "element_id": "field3"},
                {"type": "type", "value": "{phone}"},
                {"type": "select", "element_id": "field4", "value": "{category}"},
                {"type": "click", "element_id": "submit_btn"}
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
                {"type": "click", "element_id": "search"},
                {"type": "type", "value": "{search_term}"},
                {"type": "click", "element_id": "item_1"},
                {"type": "wait", "duration": 1000},
                {"type": "click", "element_id": "back_btn"}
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
                {"type": "wait", "duration": 500},
                {"type": "click", "element_id": "confirm_btn"}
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
        Use LLM to generate the entire workflow structure (not just data).
        
        This is more powerful but slower - the LLM designs the screens and actions.
        """
        if not self.llm or not self.llm.available:
            return await self.generate(prompt, app_name, num_iterations=num_iterations)
        
        llm_prompt = f"""Design a complete workflow for this use case:

{prompt}

Return a JSON object with this structure:
{{
  "name": "Workflow Name",
  "screens": [
    {{
      "id": "screen_id",
      "name": "Screen Name",
      "elements": [
        {{"id": "elem_id", "type": "text|password|select|button", "label": "Label"}}
      ]
    }}
  ],
  "actions": [
    {{"type": "click|type|select|wait", "element_id": "target", "value": "for type/select"}}
  ]
}}

Design realistic screens with appropriate form fields for the business context.
Include 3-6 screens and realistic actions between them.
Return ONLY valid JSON, no explanation."""

        try:
            response = await self.llm._call_gemini(llm_prompt)
            
            # Extract JSON from response
            json_start = response.find("{")
            json_end = response.rfind("}") + 1
            if json_start >= 0 and json_end > json_start:
                workflow = json.loads(response[json_start:json_end])
                workflow["id"] = f"llm_workflow_{uuid.uuid4().hex[:8]}"
                workflow["created_at"] = datetime.now().isoformat()
                workflow["source"] = "llm_generated"
                workflow["prompt"] = prompt
                workflow["iterations"] = num_iterations  # For orchestrator looping
                
                # Post-process: assign screen_id to actions based on element_id
                workflow = self._assign_screen_ids(workflow)
                
                return workflow
        except Exception as e:
            logger.warning(f"LLM workflow generation failed: {e}")
        
        # Fallback to template-based
        return await self.generate(prompt, app_name, num_iterations=num_iterations)
    
    def _assign_screen_ids(self, workflow: dict) -> dict:
        """
        Post-process LLM workflow to assign screen_id to actions.
        
        LLM-generated workflows often don't include screen_id in actions.
        This infers screen_id from element_id by matching to screen elements.
        """
        screens = workflow.get("screens", [])
        actions = workflow.get("actions", [])
        
        if not screens or not actions:
            return workflow
        
        # Build element_id -> screen_id mapping
        element_to_screen = {}
        for screen in screens:
            screen_id = screen.get("id")
            for elem in screen.get("elements", []):
                elem_id = elem.get("id")
                if elem_id:
                    element_to_screen[elem_id] = screen_id
        
        # Assign screen_id to each action
        current_screen_id = screens[0].get("id") if screens else None
        
        for action in actions:
            if action.get("screen_id"):
                # Already has screen_id, update current
                current_screen_id = action["screen_id"]
                continue
            
            element_id = action.get("element_id") or action.get("target_element_id")
            
            if element_id:
                # Check if element_id matches a screen (navigation action)
                if any(s.get("id") == element_id for s in screens):
                    current_screen_id = element_id
                    action["screen_id"] = current_screen_id
                # Check if element belongs to a specific screen
                elif element_id in element_to_screen:
                    current_screen_id = element_to_screen[element_id]
                    action["screen_id"] = current_screen_id
                else:
                    # Unknown element, use current screen
                    action["screen_id"] = current_screen_id
            else:
                # No element_id, use current screen
                action["screen_id"] = current_screen_id
        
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
        # Try LLM data first
        llm_map = {
            "{email}": "email",
            "{password}": "password",
            "{name}": "person_name",
            "{company}": "vendor_name",
            "{phone}": "phone",
            "{amount}": "amount",
            "{date}": "date",
            "{invoice}": "invoice_number",
            "{description}": "description",
            "{search_term}": "vendor_name",
        }
        
        for placeholder, data_type in llm_map.items():
            if placeholder in value:
                llm_val = self._get_llm_value(data_type)
                if llm_val:
                    value = value.replace(placeholder, llm_val)
                    continue
                
                # Fallback to static
                fallback_map = {
                    "{email}": DataGenerator.email(),
                    "{password}": DataGenerator.password(),
                    "{name}": DataGenerator.name(),
                    "{company}": DataGenerator.company(),
                    "{phone}": DataGenerator.phone(),
                    "{amount}": DataGenerator.amount(),
                    "{date}": DataGenerator.date(),
                    "{invoice}": DataGenerator.invoice_number(),
                    "{description}": f"Payment for {DataGenerator.invoice_number()}",
                    "{search_term}": DataGenerator.company()[:10],
                }
                value = value.replace(placeholder, fallback_map.get(placeholder, ""))
        
        # Handle remaining placeholders
        if "{card}" in value:
            value = value.replace("{card}", DataGenerator.card_number())
        if "{category}" in value:
            value = value.replace("{category}", random.choice(["Option A", "Option B", "Option C"]))
        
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
