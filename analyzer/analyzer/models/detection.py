"""
Detection result models.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Optional

from analyzer.models.workflow import UIElement, BoundingBox, ActionType


@dataclass
class UIDetection:
    """Result of UI element detection on a frame."""
    
    frame_number: int
    elements: List[UIElement] = field(default_factory=list)
    
    # Raw detection data
    raw_boxes: List[BoundingBox] = field(default_factory=list)
    raw_labels: List[str] = field(default_factory=list)
    raw_scores: List[float] = field(default_factory=list)
    
    # OCR results
    ocr_texts: List[str] = field(default_factory=list)
    ocr_boxes: List[BoundingBox] = field(default_factory=list)
    
    @property
    def element_count(self) -> int:
        return len(self.elements)
    
    def get_element_at(self, x: int, y: int) -> Optional[UIElement]:
        """Find element at given coordinates."""
        for element in self.elements:
            bounds = element.bounds
            if (bounds.x <= x <= bounds.x + bounds.width and
                bounds.y <= y <= bounds.y + bounds.height):
                return element
        return None


@dataclass
class ActionDetection:
    """A detected user action."""
    
    type: ActionType
    timestamp: float
    frame_number: int
    
    # Position
    x: Optional[int] = None
    y: Optional[int] = None
    
    # For typing actions
    text: Optional[str] = None
    
    # For scroll actions
    scroll_delta_x: int = 0
    scroll_delta_y: int = 0
    
    # For drag actions
    end_x: Optional[int] = None
    end_y: Optional[int] = None
    
    # Confidence
    confidence: float = 1.0
    
    # Linked element (if detected)
    target_element_id: Optional[str] = None
