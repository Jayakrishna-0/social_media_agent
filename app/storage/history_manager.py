"""Posting history and topic registry built on ``BaseStorage``.

The posting history is shared by Mode A and every schedule, so freshness checks see all
previous executions for a topic regardless of which schedule or slot produced them.
"""
from __future__ import annotations

import uuid
from typing import Callable, Optional

from app.auth.context import current_user_or_none, owner_of, visible
from app.schemas.post_schema import (
    DestinationResult,
    ExecutionRecord,
    ExecutionStatus,
    PublishStatus,
    StepStatus,
    VideoStatus,
    utcnow,
)
from app.schemas.topic_schema import TopicRecord
from app.storage.base_storage import BaseStorage, Collection, Items
from app.storage.json_storage import to_record
from app.utils.duplicate_checker import is_similar_angle, normalize_topic_key
from app.utils.logger import get_logger

log = get_logger(__name__)

_ANGLE_HOLDING_STATUSES = {
    ExecutionStatus.PENDING,
    ExecutionStatus.RUNNING,
    ExecutionStatus.COMPLETED,
    ExecutionStatus.PARTIALLY_COMPLETED,
}


class ExecutionNotFoundError(KeyError):
    pass


def new_execution_id() -> str:
    return f"exe_{uuid.uuid4().hex[:16]}"


class HistoryManager:
    def __init__(self, storage: BaseStorage):
        self.storage = storage

    # -- CRUD ---------------------------------------------------------------
    async def save(self, record: ExecutionRecord) -> ExecutionRecord:
        user = current_user_or_none()
        if record.user_id is None and user is not None:
            record.user_id = user.user_id  # a new post belongs to whoever created it
        record.updated_at = utcnow()

        def op(items: Items) -> None:
            existing = items.get(record.execution_id)
            if existing is not None and not visible(existing):
                raise ExecutionNotFoundError(record.execution_id)
            items[record.execution_id] = to_record(record)

        await self.storage.mutate(Collection.HISTORY, op)
        return record

    async def get(self, execution_id: str) -> Optional[ExecutionRecord]:
        raw = await self.storage.get(Collection.HISTORY, execution_id)
        return ExecutionRecord.model_validate(raw) if raw and visible(raw) else None

    async def require(self, execution_id: str) -> ExecutionRecord:
        record = await self.get(execution_id)
        if record is None:
            raise ExecutionNotFoundError(execution_id)
        return record

    async def update(self, execution_id: str, fn: Callable[[ExecutionRecord], None]) -> ExecutionRecord:
        """Atomically load, modify and persist a single record."""

        def op(items: Items) -> ExecutionRecord:
            raw = items.get(execution_id)
            if raw is None or not visible(raw):
                raise ExecutionNotFoundError(execution_id)
            record = ExecutionRecord.model_validate(raw)
            fn(record)
            record.updated_at = utcnow()
            items[execution_id] = to_record(record)
            return record

        return await self.storage.mutate(Collection.HISTORY, op)

    async def list(
        self,
        *,
        schedule_id: Optional[str] = None,
        topic_key: Optional[str] = None,
        status: Optional[ExecutionStatus] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ExecutionRecord]:
        records = [ExecutionRecord.model_validate(r) for r in await self.storage.list(Collection.HISTORY) if visible(r)]
        if schedule_id:
            records = [r for r in records if r.schedule_id == schedule_id]
        if topic_key:
            records = [r for r in records if r.topic_key == topic_key]
        if status:
            records = [r for r in records if r.status == status]
        records.sort(key=lambda r: r.created_at, reverse=True)
        return records[offset : offset + limit]

    # -- freshness ------------------------------------------------------------
    async def recent_for_topic(self, topic: str, limit: int, exclude_execution_id: Optional[str] = None) -> list[ExecutionRecord]:
        """Recent executions for a topic that hold an angle or published content (shared across schedules)."""
        key = normalize_topic_key(topic)
        records = await self.list(topic_key=key, limit=10_000)
        return [
            r
            for r in records
            if r.execution_id != exclude_execution_id and r.status in _ANGLE_HOLDING_STATUSES
        ][:limit]

    async def reserve_angle(
        self,
        execution_id: str,
        topic: str,
        angle: str,
        *,
        lookback: int,
        threshold: float,
    ) -> Optional[str]:
        """Atomically claim ``angle`` for this execution.

        Returns None on success, or the conflicting angle if a recent/in-flight execution for
        the same topic already holds a similar one. Runs under the storage lock, so two
        schedules firing at the same instant cannot both claim the same angle.
        """
        key = normalize_topic_key(topic)

        def op(items: Items) -> Optional[str]:
            if execution_id not in items or not visible(items[execution_id]):
                raise ExecutionNotFoundError(execution_id)
            owner = owner_of(items[execution_id])  # angles are only compared with the same user's posts
            others = [
                ExecutionRecord.model_validate(raw)
                for eid, raw in items.items()
                if eid != execution_id and raw.get("topic_key") == key and owner_of(raw) == owner
            ]
            others = [o for o in others if o.status in _ANGLE_HOLDING_STATUSES and o.content_angle]
            others.sort(key=lambda r: r.created_at, reverse=True)
            conflict = is_similar_angle(angle, [o.content_angle for o in others[:lookback]], threshold, topic)
            if conflict:
                return conflict
            record = ExecutionRecord.model_validate(items[execution_id])
            record.content_angle = angle
            record.angle_reserved_at = utcnow()
            record.updated_at = utcnow()
            items[execution_id] = to_record(record)
            return None

        return await self.storage.mutate(Collection.HISTORY, op)

    async def record_destination(self, execution_id: str, result: DestinationResult) -> ExecutionRecord:
        def apply(record: ExecutionRecord) -> None:
            record.destination_results = [
                r for r in record.destination_results if r.destination_id != result.destination_id
            ] + [result]

        return await self.update(execution_id, apply)

    async def find_destination(self, idempotency_key: str) -> Optional[DestinationResult]:
        """Find a prior publish for the same idempotency key (used to block duplicate posts)."""
        for raw in await self.storage.list(Collection.HISTORY):
            for dest in raw.get("destination_results", []):
                if dest.get("idempotency_key") == idempotency_key:
                    return DestinationResult.model_validate(dest)
        return None

    # -- recovery -------------------------------------------------------------
    async def mark_interrupted(self) -> int:
        """On startup, fail executions left RUNNING by a crash/restart. Pending publishes become ambiguous."""

        def op(items: Items) -> int:
            count = 0
            for eid, raw in items.items():
                if raw.get("video_status") == "RUNNING":  # a "Generate video" request cut off by the restart
                    record = ExecutionRecord.model_validate(raw)
                    record.video_status = VideoStatus.FAILED
                    record.steps["video"] = StepStatus.FAILED
                    record.warnings.append("Video generation interrupted by application restart; generate it again")
                    raw = items[eid] = to_record(record)
                    count += 1
                if raw.get("status") not in (ExecutionStatus.RUNNING.value, ExecutionStatus.PENDING.value):
                    continue
                record = ExecutionRecord.model_validate(raw)
                record.status = ExecutionStatus.FAILED
                record.errors.append("Execution interrupted by application restart")
                for step, state in record.steps.items():
                    if state == StepStatus.RUNNING:
                        record.steps[step] = StepStatus.FAILED
                for dest in record.destination_results:
                    if dest.status == PublishStatus.PENDING:
                        dest.status = PublishStatus.FAILED
                        dest.needs_verification = True
                        dest.error = "Interrupted during publishing; verify on the platform before retrying"
                record.finished_at = utcnow()
                items[eid] = to_record(record)
                count += 1
            return count

        count = await self.storage.mutate(Collection.HISTORY, op)
        if count:
            log.warning("Marked %d interrupted execution(s) as FAILED", count)
        return count

    async def set_recurring_decision(self, execution_id: str, decision) -> ExecutionRecord:
        def apply(record: ExecutionRecord) -> None:
            record.recurring_decision = decision

        return await self.update(execution_id, apply)


class TopicNotFoundError(KeyError):
    pass


class TopicStore:
    """Registry of original topics (data/topics.json)."""

    def __init__(self, storage: BaseStorage):
        self.storage = storage

    async def list(self) -> list[TopicRecord]:
        topics = [TopicRecord.model_validate(r) for r in await self.storage.list(Collection.TOPICS) if visible(r)]
        return sorted(topics, key=lambda t: t.created_at, reverse=True)

    async def get(self, topic_id: str) -> Optional[TopicRecord]:
        raw = await self.storage.get(Collection.TOPICS, topic_id)
        return TopicRecord.model_validate(raw) if raw and visible(raw) else None

    async def create(self, name: str, description: Optional[str] = None) -> TopicRecord:
        return await self.ensure(name, description=description)

    async def ensure(self, name: str, execution_id: Optional[str] = None, description: Optional[str] = None) -> TopicRecord:
        """Return the topic with this normalized name, creating it if needed."""
        key = normalize_topic_key(name)
        user = current_user_or_none()

        def op(items: Items) -> TopicRecord:
            for raw in items.values():
                if raw.get("topic_key") == key and visible(raw):  # each user has their own topics
                    topic = TopicRecord.model_validate(raw)
                    break
            else:
                topic = TopicRecord(topic_id=f"top_{uuid.uuid4().hex[:12]}", name=name.strip(), topic_key=key,
                                    description=description, user_id=user.user_id if user else None)
            if execution_id and execution_id not in topic.source_execution_ids:
                topic.source_execution_ids.append(execution_id)
            topic.updated_at = utcnow()
            items[topic.topic_id] = to_record(topic)
            return topic

        return await self.storage.mutate(Collection.TOPICS, op)

    async def update(self, topic_id: str, name: Optional[str], description: Optional[str]) -> TopicRecord:
        def op(items: Items) -> TopicRecord:
            raw = items.get(topic_id)
            if raw is None or not visible(raw):
                raise TopicNotFoundError(topic_id)
            topic = TopicRecord.model_validate(raw)
            if name:
                # topic_key stays stable so history and schedules keep matching this topic
                topic.name = name.strip()
            if description is not None:
                topic.description = description
            topic.updated_at = utcnow()
            items[topic_id] = to_record(topic)
            return topic

        return await self.storage.mutate(Collection.TOPICS, op)

    async def delete(self, topic_id: str) -> bool:
        def op(items: Items) -> bool:
            if topic_id not in items or not visible(items[topic_id]):
                return False
            del items[topic_id]
            return True

        return await self.storage.mutate(Collection.TOPICS, op)
