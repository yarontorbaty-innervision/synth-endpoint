"""
Session Generator - Create extended or prompt-based workflow sessions.

Two modes:
1. EXTEND: Take a base video/workflow and create X hours of variations
2. PROMPT: Generate a complete workflow from just a text description
"""

from __future__ import annotations
import asyncio
import json
import random
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import logging

logger = logging.getLogger(__name__)


# =============================================================================
# Data Generation Helpers
# =============================================================================

class DataGenerator:
    """Generates realistic fake data for workflows."""
    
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
# Mode 1: Extend Workflow
# =============================================================================

class WorkflowExtender:
    """
    Takes a base workflow and generates extended sessions with variations.
    
    Usage:
        extender = WorkflowExtender(base_workflow)
        extended = extender.generate(duration_hours=2, variation_level=0.3)
    """
    
    def __init__(self, base_workflow: dict):
        self.base = base_workflow
        self.screens = base_workflow.get("screens", [])
        self.actions = base_workflow.get("actions", [])
        
    def generate(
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
            "start_screen_id": self.base.get("start_screen_id")
        }
        
        return extended
    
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
                varied_action = self._vary_action(varied_action)
            
            varied_actions.append(varied_action)
        
        return varied_actions
    
    def _vary_action(self, action: dict) -> dict:
        """Apply variation to an action."""
        action = action.copy()
        action_type = action.get("type", "")
        
        if action_type == "type":
            # Vary typed values
            value = action.get("value", "")
            if "@" in str(value):  # Email
                action["value"] = DataGenerator.email()
            elif str(value).replace(".", "").replace(",", "").isdigit():  # Number/amount
                action["value"] = DataGenerator.amount()
            elif "/" in str(value) and len(str(value)) <= 10:  # Date
                action["value"] = DataGenerator.date()
            elif "pass" in str(value).lower() or "P@ss" in str(value):  # Password
                action["value"] = DataGenerator.password()
        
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
# Mode 2: Prompt-based Generation
# =============================================================================

class PromptWorkflowGenerator:
    """
    Generates workflows from natural language prompts.
    
    Usage:
        generator = PromptWorkflowGenerator()
        workflow = await generator.generate(
            "Create a payment processing workflow with login, 
             entering payment details, and confirmation"
        )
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
    
    def __init__(self, vlm_client=None):
        """
        Initialize generator.
        
        Args:
            vlm_client: Optional VLM client for advanced generation
        """
        self.vlm_client = vlm_client
    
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
                    if "value" in action_copy and "{" not in str(action_copy.get("value", "")):
                        if "@" in str(action_copy.get("value", "")):
                            action_copy["value"] = DataGenerator.email()
                        elif str(action_copy.get("value", "")).replace(".", "").isdigit():
                            action_copy["value"] = DataGenerator.amount()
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
            "start_screen_id": screens[0]["id"] if screens else None
        }
        
        return workflow
    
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
        substitutions = {
            "{email}": DataGenerator.email(),
            "{password}": DataGenerator.password(),
            "{name}": DataGenerator.name(),
            "{company}": DataGenerator.company(),
            "{phone}": DataGenerator.phone(),
            "{amount}": DataGenerator.amount(),
            "{date}": DataGenerator.date(),
            "{invoice}": DataGenerator.invoice_number(),
            "{card}": DataGenerator.card_number(),
            "{description}": f"Payment for {DataGenerator.invoice_number()}",
            "{search_term}": DataGenerator.company()[:10],
            "{category}": random.choice(["Option A", "Option B", "Option C"])
        }
        
        for placeholder, replacement in substitutions.items():
            if placeholder in value:
                value = value.replace(placeholder, replacement)
        
        return value


# =============================================================================
# CLI Integration
# =============================================================================

def generate_extended_session(
    base_workflow_path: Path,
    output_path: Path,
    duration_hours: float = 1.0,
    variation: float = 0.3
) -> Path:
    """CLI helper to generate extended session."""
    with open(base_workflow_path) as f:
        base = json.load(f)
    
    extender = WorkflowExtender(base)
    extended = extender.generate(
        duration_hours=duration_hours,
        variation_level=variation
    )
    
    with open(output_path, "w") as f:
        json.dump(extended, f, indent=2)
    
    return output_path


async def generate_from_prompt(
    prompt: str,
    output_path: Path,
    app_name: str = "Generated App",
    duration_minutes: float = 5.0
) -> Path:
    """CLI helper to generate workflow from prompt."""
    generator = PromptWorkflowGenerator()
    workflow = await generator.generate(
        prompt=prompt,
        app_name=app_name,
        duration_minutes=duration_minutes
    )
    
    with open(output_path, "w") as f:
        json.dump(workflow, f, indent=2)
    
    return output_path
