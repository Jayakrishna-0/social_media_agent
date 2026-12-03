"""Topic registry APIs."""
from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.dependencies import AppContainer, get_container
from app.schemas.topic_schema import TopicCreate, TopicRecord, TopicUpdate, TopicView
from app.storage.history_manager import TopicNotFoundError

router = APIRouter(prefix="/api/topics", tags=["topics"])


@router.post("", response_model=TopicRecord, status_code=status.HTTP_201_CREATED)
async def create_topic(body: TopicCreate, container: AppContainer = Depends(get_container)):
    return await container.topics.create(body.name, body.description)


@router.get("", response_model=list[TopicView])
async def list_topics(container: AppContainer = Depends(get_container)):
    views = []
    for topic in await container.topics.list():
        records = await container.history.list(topic_key=topic.topic_key, limit=10_000)
        views.append(
            TopicView(
                **topic.model_dump(),
                used_angles=[r.content_angle for r in records if r.content_angle],
                post_count=len(records),
            )
        )
    return views


@router.put("", response_model=TopicRecord)
async def update_topic(body: TopicUpdate, container: AppContainer = Depends(get_container)):
    return await container.topics.update(body.topic_id, body.name, body.description)


@router.delete("/{topic_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_topic(topic_id: str, container: AppContainer = Depends(get_container)):
    if not await container.topics.delete(topic_id):
        raise TopicNotFoundError(topic_id)
