"""Topic registry models."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.post_schema import utcnow


class TopicRecord(BaseModel):
    topic_id: str
    user_id: Optional[str] = None  # owner
    brand_id: Optional[str] = None
    name: str
    topic_key: str
    description: Optional[str] = None
    source_execution_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class TopicCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=300)
    description: Optional[str] = Field(default=None, max_length=1000)


class TopicUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic_id: str
    name: Optional[str] = Field(default=None, min_length=2, max_length=300)
    description: Optional[str] = Field(default=None, max_length=1000)


class TopicView(TopicRecord):
    used_angles: list[str] = Field(default_factory=list)
    post_count: int = 0
