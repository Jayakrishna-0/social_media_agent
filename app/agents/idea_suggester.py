"""Idea Suggester Agent (Step 3): proposes different post ideas before anything is written."""
from __future__ import annotations

import difflib
from typing import Optional

from pydantic import BaseModel, Field

from app.agents.base import SocialAgent
from app.schemas.idea_schema import ContentIdea, IdeaSet
from app.schemas.input_schema import Platform
from app.utils.retry_handler import PermanentError


class IdeaRequest(BaseModel):
    platforms: list[Platform]
    brand: Optional[str] = None  # the saved brand profile, as a brief
    product: Optional[str] = None
    website: Optional[str] = None  # the product's link or name; the orchestrator reads it into `context`
    text: Optional[str] = None  # the user's own notes
    context: Optional[str] = None  # what the product's website or the user's own text says: read first, ideas are based on it
    objective: Optional[str] = None
    audience: Optional[str] = None
    notes: Optional[str] = None
    tone: str = "professional"
    language: str = "English"
    avoid: list[str] = Field(default_factory=list)  # titles already suggested: never repeat them
    own_topic: Optional[str] = None  # the user's own topic, to be developed into one structured idea
    count: int = Field(default=4, ge=3, le=5)


def _same(a: str, b: str) -> bool:
    a, b = a.lower().strip(), b.lower().strip()
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


class IdeaSuggesterAgent(SocialAgent):
    name = "Idea Suggester Agent"
    role = "Suggests clearly different social media post ideas for a brand and campaign"
    output_schema = IdeaSet
    temperature = 1.0
    instructions = [
        "Suggest social media post ideas. Every idea must be meaningfully different: a different angle, audience need or "
        "format, never the same topic reworded.",
        "When source material (a product website or the user's text) is given, first understand what the product or "
        "business really is and who it serves, then base every idea on it.",
        "Use only what the brand and campaign context states about the product. Never invent features, prices, offers, "
        "customers, statistics or awards.",
        "For each idea return: title, a short description (two sentences), the angle or approach, the target audience, "
        "the content format (educational, promotional, storytelling, tips, announcement, how-to, myth-busting, customer story...) "
        "and why this idea could work.",
        "Vary the formats across the set (do not make every idea promotional).",
    ]

    async def run(self, data: IdeaRequest) -> list[ContentIdea]:
        feedback = ""
        for _ in range(2):
            raw: IdeaSet = await self.ask(self._prompt(data, feedback))
            fresh: list[ContentIdea] = []
            for idea in raw.ideas:
                idea.title = idea.title.strip()
                if not idea.title or not idea.description.strip():
                    continue
                if any(_same(idea.title, other) for other in [*data.avoid, *(i.title for i in fresh)]):
                    continue
                fresh.append(idea)
            want = 1 if data.own_topic else data.count
            if fresh:
                return fresh[:want]
            feedback = "Every idea you proposed repeats an earlier one. Propose completely different ideas."
        raise PermanentError("The AI could not find new ideas. Change the campaign details or enter your own topic.")

    @staticmethod
    def _prompt(data: IdeaRequest, feedback: str) -> str:
        parts = [f"Platforms: {', '.join(p.value for p in data.platforms)}",
                 f"Tone: {data.tone}. Language: {data.language}."]
        if data.brand:
            parts.append("Brand profile (who is posting):\n" + data.brand)
        if data.context and data.context.strip():
            parts.append("Source material to understand first (the product's website or the user's text):\n" + data.context.strip())
        for label, value in (("Product or service", data.product), ("Campaign objective", data.objective),
                             ("Target audience", data.audience), ("Notes from the user", data.notes)):
            if value and value.strip():
                parts.append(f"{label}: {value.strip()}")
        if data.own_topic:
            parts.append(
                "The user wrote their own topic. Develop exactly that topic into ONE structured idea (return a single idea; "
                f"keep their meaning, add the angle, audience, format and why it works): {data.own_topic.strip()}"
            )
        else:
            parts.append(f"Suggest exactly {data.count} ideas.")
        if data.avoid:
            parts.append("Ideas already suggested (never repeat or reword these):\n" + "\n".join(f"- {t}" for t in data.avoid[-30:]))
        if feedback:
            parts.append(feedback)
        return "\n\n".join(parts)
