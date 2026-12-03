"""Read-side helpers that turn posting history into agent context."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.schemas.post_schema import ExecutionRecord
from app.storage.history_manager import HistoryManager


@dataclass
class HistoryContext:
    topic: str
    records: list[ExecutionRecord] = field(default_factory=list)

    @property
    def used_angles(self) -> list[str]:
        return [r.content_angle for r in self.records if r.content_angle]

    @property
    def comparison_texts(self) -> list[tuple[str, str]]:
        """(execution_id, content) pairs used for duplicate detection."""
        return [(r.execution_id, r.generated_content) for r in self.records if r.generated_content]


async def load_history_context(
    history: HistoryManager,
    topic: str,
    lookback: int,
    exclude_execution_id: str | None = None,
) -> HistoryContext:
    records = await history.recent_for_topic(topic, lookback, exclude_execution_id=exclude_execution_id)
    return HistoryContext(topic=topic, records=records)
