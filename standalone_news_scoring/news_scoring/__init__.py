"""Standalone crypto news importance scoring (no Streamlit, no network)."""
from .classification import Classification, classify
from .config import DEFAULT_SETTINGS, MAX_POINTS, Settings
from .models import ComponentResult, ScoredStory, ScoringReport
from .scorer import run_scoring, score_stories
from .sources import SourceRegistry

__all__ = ["Classification", "classify", "DEFAULT_SETTINGS", "MAX_POINTS", "Settings", "ComponentResult",
           "ScoredStory", "ScoringReport", "run_scoring", "score_stories", "SourceRegistry"]
__version__ = "1.0.0"
