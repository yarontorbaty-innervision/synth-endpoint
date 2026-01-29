"""
Workflow definition models.
"""

from __future__ import annotations
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import json
import yaml

from pydantic import BaseModel, Field


class UIElementType(str, Enum):
    """Types of UI elements that can be detected and generated."""
    
    TEXT_INPUT = "text_input"
    PASSWORD_INPUT = "password_input"
    TEXTAREA = "textarea"
    DROPDOWN = "dropdown"
    COMBOBOX = "combobox"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    TOGGLE = "toggle"
    BUTTON = "button"
    LINK = "link"
    TAB = "tab"
    MENU_ITEM = "menu_item"
    TABLE = "table"
    TABLE_ROW = "table_row"
    TABLE_CELL = "table_cell"
    DATE_PICKER = "date_picker"
    TIME_PICKER = "time_picker"
    SLIDER = "slider"
    PROGRESS_BAR = "progress_bar"
    LABEL = "label"
    HEADING = "heading"
    ICON = "icon"
    IMAGE = "image"
    MODAL = "modal"
    TOOLTIP = "tooltip"
    PANEL = "panel"
    SIDEBAR = "sidebar"
    TOOLBAR = "toolbar"
    NAVIGATION = "navigation"


class ActionType(str, Enum):
    """Types of user actions."""
    
    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    RIGHT_CLICK = "right_click"
    TYPE = "type"
    SELECT = "select"
    CHECK = "check"
    UNCHECK = "uncheck"
    TOGGLE = "toggle"
    SCROLL = "scroll"
    DRAG = "drag"
    DROP = "drop"
    HOVER = "hover"
    FOCUS = "focus"
    BLUR = "blur"
    SUBMIT = "submit"
    NAVIGATE = "navigate"
    WAIT = "wait"


class BoundingBox(BaseModel):
    """Bounding box for UI element positioning."""
    
    x: int = Field(description="X coordinate (left)")
    y: int = Field(description="Y coordinate (top)")
    width: int = Field(description="Width in pixels")
    height: int = Field(description="Height in pixels")
    
    @property
    def center(self) -> Tuple[int, int]:
        """Get center point of bounding box."""
        return (self.x + self.width // 2, self.y + self.height // 2)


class UIElement(BaseModel):
    """A detected UI element."""
    
    id: str = Field(description="Unique identifier for this element")
    type: UIElementType = Field(description="Type of UI element")
    bounds: BoundingBox = Field(description="Position and size")
    text: Optional[str] = Field(default=None, description="Text content")
    placeholder: Optional[str] = Field(default=None, description="Placeholder text")
    value: Optional[Any] = Field(default=None, description="Current value")
    options: Optional[List[str]] = Field(default=None, description="Options for dropdowns/selects")
    label: Optional[str] = Field(default=None, description="Associated label text")
    enabled: bool = Field(default=True, description="Whether element is enabled")
    visible: bool = Field(default=True, description="Whether element is visible")
    required: bool = Field(default=False, description="Whether element is required")
    confidence: float = Field(default=1.0, description="Detection confidence score")
    
    # Styling
    style: Dict[str, Any] = Field(default_factory=dict, description="Extracted style properties")


class Screen(BaseModel):
    """A screen or view in the workflow."""
    
    id: str = Field(description="Unique identifier for this screen")
    name: str = Field(description="Human-readable name")
    description: Optional[str] = Field(default=None, description="Description of the screen")
    
    # Layout
    width: int = Field(description="Screen width in pixels")
    height: int = Field(description="Screen height in pixels")
    
    # Elements
    elements: List[UIElement] = Field(default_factory=list, description="UI elements on this screen")
    
    # Visual
    background_color: Optional[str] = Field(default=None, description="Background color")
    screenshot_path: Optional[str] = Field(default=None, description="Path to reference screenshot")
    
    # Metadata
    source_frame: Optional[int] = Field(default=None, description="Source frame number")
    timestamp: Optional[float] = Field(default=None, description="Timestamp in source video")


class Action(BaseModel):
    """A user action in the workflow."""
    
    id: str = Field(description="Unique identifier for this action")
    type: ActionType = Field(description="Type of action")
    
    # Target
    screen_id: str = Field(description="ID of the screen where action occurs")
    element_id: Optional[str] = Field(default=None, description="ID of target element")
    
    # Position (for click/hover actions)
    x: Optional[int] = Field(default=None, description="X coordinate")
    y: Optional[int] = Field(default=None, description="Y coordinate")
    
    # Value (for type/select actions)
    value: Optional[Any] = Field(default=None, description="Value to input or select")
    
    # Timing
    delay_before: float = Field(default=0.0, description="Delay before action in seconds")
    duration: float = Field(default=0.0, description="Duration of action in seconds")
    
    # Behavior simulation
    typing_speed: Optional[float] = Field(default=None, description="Characters per second for typing")
    mouse_speed: Optional[float] = Field(default=None, description="Mouse movement speed")
    
    # Navigation
    next_screen_id: Optional[str] = Field(default=None, description="Screen to navigate to after action")
    
    # Metadata
    timestamp: Optional[float] = Field(default=None, description="Timestamp in source video")
    confidence: float = Field(default=1.0, description="Detection confidence score")


class WorkflowDefinition(BaseModel):
    """Complete workflow definition."""
    
    # Metadata
    id: str = Field(description="Unique identifier for this workflow")
    name: str = Field(description="Human-readable name")
    description: Optional[str] = Field(default=None, description="Description of the workflow")
    version: str = Field(default="1.0.0", description="Workflow definition version")
    
    # Source
    source_video: Optional[str] = Field(default=None, description="Source video filename")
    source_application: Optional[str] = Field(default=None, description="Source application name")
    
    # Content
    screens: List[Screen] = Field(default_factory=list, description="Screens in the workflow")
    actions: List[Action] = Field(default_factory=list, description="Actions in sequence")
    
    # Flow
    start_screen_id: Optional[str] = Field(default=None, description="ID of starting screen")
    
    # Generation settings
    settings: Dict[str, Any] = Field(default_factory=dict, description="Generation settings")
    
    # Timestamps
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
    
    def export(self, path: Path, format: str = "json") -> None:
        """Export workflow definition to file."""
        data = self.model_dump(mode="json")
        
        with open(path, "w") as f:
            if format == "json":
                json.dump(data, f, indent=2, default=str)
            elif format == "yaml":
                yaml.dump(data, f, default_flow_style=False)
            else:
                raise ValueError(f"Unsupported format: {format}")
    
    @classmethod
    def from_file(cls, path: Path) -> WorkflowDefinition:
        """Load workflow definition from file."""
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                data = yaml.safe_load(f)
            else:
                data = json.load(f)
        return cls(**data)
