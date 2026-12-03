"""Topic Selector Agent: chooses a fresh, relevant content angle within the original topic."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from app.agents.base import SocialAgent
from app.schemas.post_schema import TopicSelection
from app.tools.history_tools import HistoryContext
from app.tools.topic_tools import format_used_angles, pick_fresh_angle
from app.utils.retry_handler import PermanentError


class AngleExhaustedError(PermanentError):
    pass


class TopicSelectionInput(BaseModel):
    original_topic: str
    is_recurring: bool
    user_material: Optional[str] = None
    blocked_angles: list[str] = Field(default_factory=list)
    promotional: bool = False


class TopicSelectorAgent(SocialAgent):
    name = "Topic Selector Agent"
    role = "Selects a fresh content angle that stays within the original topic"
    output_schema = TopicSelection
    instructions = [
        "You plan social media content around a FIXED original topic.",
        "Every angle you propose must be a specific sub-topic or perspective of the original topic. Never drift to unrelated subjects.",
        "Never choose an angle that repeats or closely paraphrases a previously used or blocked angle.",
        "Prefer concrete angles (a use case, a challenge, a trend, a how-to, a myth, a future outlook) over generic overviews.",
        "Return 'angle' (5-12 words), a short 'rationale', 3-6 alternative 'candidate_angles', and a focused 'search_query'.",
    ]

    async def run(self, data: TopicSelectionInput, history: HistoryContext) -> TopicSelection:
        used = history.used_angles + data.blocked_angles
        threshold = self.settings.angle_similarity_threshold
        feedback = ""
        for _ in range(2):
            prompt = self._prompt(data, history, feedback)
            selection: TopicSelection = await self.ask(prompt)
            chosen = pick_fresh_angle([selection.angle, *selection.candidate_angles], used, threshold, data.original_topic)
            if chosen:
                if chosen != selection.angle:
                    selection.rationale = f"Primary suggestion overlapped history; using alternative. {selection.rationale}".strip()
                    selection.angle = chosen
                    selection.search_query = ""
                if not selection.search_query:
                    selection.search_query = f"{data.original_topic} {selection.angle}"
                return selection
            feedback = (
                "Your previous suggestions all overlapped with used angles: "
                f"{[selection.angle, *selection.candidate_angles]}. Propose genuinely different angles."
            )
        raise AngleExhaustedError(f"Could not find a fresh angle for '{data.original_topic}' that differs from recent posts")

    @staticmethod
    def _prompt(data: TopicSelectionInput, history: HistoryContext, feedback: str) -> str:
        parts = [
            f"Original topic (must remain the main subject): {data.original_topic}",
            f"Execution: {'recurring scheduled post' if data.is_recurring else 'one-time post'}",
            f"Previously used angles for this topic (most recent first):\n{format_used_angles(history.used_angles)}",
        ]
        if data.blocked_angles:
            parts.append(f"Angles already reserved by concurrent runs (also forbidden):\n{format_used_angles(data.blocked_angles)}")
        if data.promotional:
            parts.append(
                "This is a PROMOTIONAL post that should win customers: pick a selling angle, such as one key benefit, "
                "a customer pain point it solves, a use case, a standout feature, or why to choose it now."
            )
        if data.user_material:
            parts.append(f"User-provided material to stay consistent with:\n{data.user_material[:1500]}")
        if not history.used_angles and not data.is_recurring:
            parts.append("This is the first post on the topic; an introductory but specific angle is appropriate.")
        if feedback:
            parts.append(feedback)
        return "\n\n".join(parts)
