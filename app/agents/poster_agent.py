"""Poster Agent: publishes validated payloads to every configured destination.

The publishing path is deliberately deterministic: the LLM never decides whether something was
published. The Agno agent is equipped with read-only status tools for conversational use
(e.g. "which destinations are ready?"), while ``run`` executes the publishing service directly.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.agents.base import SocialAgent
from app.schemas.input_schema import Platform
from app.schemas.post_schema import DestinationResult, FormattedPayloads
from app.tools.poster_tools import PublishingService


class PosterInput(BaseModel):
    execution_id: str
    payloads: FormattedPayloads
    platforms: list[Platform]
    whatsapp_group_ids: list[str] = Field(default_factory=list)
    channel_ids: list[str] = Field(default_factory=list)  # Facebook Pages / Slack channels, "<platform>:<id>"


class ConnectorReadiness(BaseModel):
    summary: str


class PosterAgent(SocialAgent):
    name = "Poster Agent"
    role = "Publishes posts to every chosen platform, WhatsApp group, Facebook Page and Slack channel and reports exact results"
    output_schema = ConnectorReadiness
    instructions = [
        "You report on publishing readiness using the provided tools.",
        "Never claim a post was published unless a tool result confirms it.",
    ]

    def __init__(self, *args, publishing: PublishingService, **kwargs):
        self.publishing = publishing

        async def connector_capabilities(platform: str) -> dict:
            """Return the verified capabilities of one platform's connector, e.g. 'linkedin', 'whatsapp' or 'slack'."""
            connector = publishing.connectors.get(Platform(platform))
            if connector is None:
                return {"platform": platform, "available": False}
            return (await connector.get_capabilities()).model_dump(mode="json")

        async def selected_whatsapp_groups() -> list[dict]:
            """List WhatsApp groups that are selected and enabled for publishing."""
            groups = await publishing.group_manager.list_selected()
            return [g.model_dump(mode="json") for g in groups if g.enabled]

        super().__init__(*args, tools=[connector_capabilities, selected_whatsapp_groups], **kwargs)

    async def run(self, data: PosterInput) -> list[DestinationResult]:
        return await self.publishing.publish(
            data.execution_id, data.payloads, data.platforms, data.whatsapp_group_ids, data.channel_ids
        )
