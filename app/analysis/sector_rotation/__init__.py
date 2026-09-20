"""Sector benchmark context, never execution authority."""
from .engine import analyze_sector_rotation
from .models import RotationPolicy, RotationResult

__all__ = ["analyze_sector_rotation", "RotationPolicy", "RotationResult"]
