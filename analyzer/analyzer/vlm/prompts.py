"""
Optimized prompts for VLM-based video analysis.

These prompts are designed to get structured JSON output
from vision language models like Gemini, GPT-4V, etc.
"""

# =============================================================================
# Screen Analysis Prompts (JSON-focused for reliable parsing)
# =============================================================================

SCREEN_ANALYSIS_PROMPT = """Analyze this screenshot. You MUST respond with ONLY a valid JSON object, nothing else.

Required JSON format:
{"app": "application name", "type": "login|form|list|dashboard|detail|modal|menu", "elements": [{"type": "button|input|dropdown|checkbox|link|tab|menu", "label": "element text", "position": "top|middle|bottom left|center|right"}]}

Example valid response:
{"app": "SwipeSimple", "type": "login", "elements": [{"type": "input", "label": "Username", "position": "top center"}, {"type": "input", "label": "Password", "position": "middle center"}, {"type": "button", "label": "Sign In", "position": "bottom center"}]}

CRITICAL: Output ONLY the JSON object. No explanation, no markdown, no code blocks. Start with { and end with }"""

UI_ELEMENTS_PROMPT = """Analyze this screenshot and identify ALL interactive UI elements.

You MUST respond with ONLY a valid JSON object in this exact format:
{"screen_name": "name of the screen", "screen_description": "what this screen shows", "elements": [{"type": "button|input|dropdown|checkbox|link|tab|menu|text", "text": "element label or text", "bounds": {"x": 0, "y": 0, "width": 100, "height": 30}}]}

Element types to identify: button, input, dropdown, checkbox, link, tab, menu, text, icon, image

CRITICAL RULES:
1. Output ONLY valid JSON - no markdown, no code blocks, no explanation
2. Start your response with { and end with }
3. Do NOT include any text before or after the JSON
4. Estimate reasonable x,y coordinates based on position (screen is ~1920x1080)

Example valid response:
{"screen_name": "Login Screen", "screen_description": "User authentication form", "elements": [{"type": "input", "text": "Email", "bounds": {"x": 500, "y": 300, "width": 300, "height": 40}}, {"type": "button", "text": "Sign In", "bounds": {"x": 500, "y": 400, "width": 150, "height": 40}}]}"""

SCREEN_DIFF_PROMPT = """Compare these two screenshots. You MUST respond with ONLY a valid JSON object.

Required JSON format:
{"same_screen": true|false, "changes": "description of what changed", "action": "click|type|scroll|navigate|none", "target": "element that was interacted with"}

CRITICAL: Output ONLY the JSON object. No explanation, no markdown. Start with { and end with }"""

# =============================================================================
# Action Detection Prompts (JSON-focused)
# =============================================================================

ACTION_DETECTION_PROMPT = """Compare these two consecutive screenshots to detect what user action occurred.

You MUST respond with ONLY a valid JSON object in this exact format:
{"action_detected": true|false, "action": {"type": "click|type|select|scroll|navigate|none", "target": "element name or description", "value": "text typed or option selected or null", "target_bounds": {"x": 0, "y": 0, "width": 100, "height": 30}}, "confidence": 0.0-1.0, "screen_changed": true|false}

CRITICAL RULES:
1. Output ONLY valid JSON - no markdown, no code blocks, no explanation
2. Start your response with { and end with }
3. If no action detected, set action_detected to false
4. Estimate target_bounds based on where the action occurred

Example valid response:
{"action_detected": true, "action": {"type": "click", "target": "Sign In button", "value": null, "target_bounds": {"x": 500, "y": 400, "width": 150, "height": 40}}, "confidence": 0.9, "screen_changed": true}"""

TYPING_DETECTION_PROMPT = """Compare these screenshots to detect any text input.

You MUST respond with ONLY a valid JSON object:
{"typing_detected": true|false, "field": "field name or null", "text": "text that was typed or null"}

CRITICAL: Output ONLY the JSON object. Start with { and end with }"""

# =============================================================================
# Workflow Extraction Prompts
# =============================================================================

WORKFLOW_SUMMARY_PROMPT = """Analyze this sequence of screenshots showing a user workflow.

You MUST respond with ONLY a valid JSON object:
{"workflow_name": "descriptive name", "application": "main app name", "steps": [{"action": "what user did", "purpose": "why"}], "data_entered": ["list of values entered"]}

CRITICAL: Output ONLY the JSON object. Start with { and end with }"""

# =============================================================================
# Element Extraction (JSON-focused)
# =============================================================================

JSON_SCREEN_PROMPT = """Analyze this screenshot. Output ONLY valid JSON, no other text.

{
  "app": "application name",
  "screen": "screen name or type",
  "elements": [
    {"type": "button", "label": "text on button", "position": "top/middle/bottom left/center/right"},
    {"type": "input", "label": "field label", "position": "position"},
    {"type": "dropdown", "label": "dropdown label", "position": "position"}
  ]
}

Output JSON only:"""

JSON_ACTION_PROMPT = """Compare these two screenshots. Output ONLY valid JSON.

{
  "action_detected": true or false,
  "action_type": "click/type/select/scroll/navigate",
  "target_element": "what was interacted with",
  "value": "text typed or option selected",
  "screen_changed": true or false
}

Output JSON only:"""

# =============================================================================
# Helper functions
# =============================================================================

def get_ui_detection_prompt() -> str:
    """Get prompt for UI element detection (JSON format)."""
    return UI_ELEMENTS_PROMPT

def get_action_detection_prompt() -> str:
    """Get prompt for action detection between frames (JSON format)."""
    return ACTION_DETECTION_PROMPT

def get_workflow_mapping_prompt() -> str:
    """Get prompt for workflow summary."""
    return WORKFLOW_SUMMARY_PROMPT

def get_screen_similarity_prompt() -> str:
    """Get prompt for comparing two screens."""
    return SCREEN_DIFF_PROMPT

def get_data_extraction_prompt() -> str:
    """Get prompt for extracting data/values."""
    return TYPING_DETECTION_PROMPT

def get_structured_screen_prompt() -> str:
    """Get prompt for structured JSON screen analysis."""
    return JSON_SCREEN_PROMPT

def get_structured_action_prompt() -> str:
    """Get prompt for structured JSON action detection."""
    return JSON_ACTION_PROMPT
