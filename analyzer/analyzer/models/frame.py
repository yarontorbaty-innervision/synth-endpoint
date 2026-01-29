"""
Frame data models for video processing.
"""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple
from PIL import Image


@dataclass
class FrameMetadata:
    """Metadata for an extracted frame."""
    
    frame_number: int
    timestamp: float  # Seconds from video start
    width: int
    height: int
    source_video: str


@dataclass
class Frame:
    """An extracted video frame with metadata."""
    
    image: Image.Image
    metadata: FrameMetadata
    
    @property
    def frame_number(self) -> int:
        return self.metadata.frame_number
    
    @property
    def timestamp(self) -> float:
        return self.metadata.timestamp
    
    @property
    def size(self) -> Tuple[int, int]:
        return (self.metadata.width, self.metadata.height)
    
    def save(self, path: Path, quality: int = 95) -> None:
        """Save frame to file."""
        self.image.save(path, quality=quality)
    
    def resize(self, width: int, height: Optional[int] = None) -> Frame:
        """
        Resize frame while maintaining aspect ratio.
        
        Args:
            width: Target width
            height: Target height (optional, calculated from aspect ratio if not provided)
        """
        if height is None:
            aspect = self.metadata.height / self.metadata.width
            height = int(width * aspect)
        
        resized = self.image.resize((width, height), Image.Resampling.LANCZOS)
        
        new_metadata = FrameMetadata(
            frame_number=self.metadata.frame_number,
            timestamp=self.metadata.timestamp,
            width=width,
            height=height,
            source_video=self.metadata.source_video
        )
        
        return Frame(image=resized, metadata=new_metadata)
