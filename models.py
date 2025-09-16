from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
# Pydantic models
class RawPost(BaseModel):
    """Accepts any JSON structure and preserves original format"""
    provider: str
    data: Dict[str, Any]  # Original JSON structure preserved

class SearchResponse(BaseModel):
    total: int
    posts: List[Dict[str, Any]]
    took: int
    profiles: Optional[List[str]] = None

class AnalyticsResponse(BaseModel):
    total_posts: int
    posts_by_provider: Dict[str, int]
    top_users: List[Dict[str, Any]]
    posts_by_date: Dict[str, int]
    note: str
