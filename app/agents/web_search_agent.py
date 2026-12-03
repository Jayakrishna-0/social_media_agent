"""Web Search Agent: retrieves current information and distils it into sourced findings."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel

from app.agents.base import SocialAgent
from app.schemas.post_schema import ResearchFinding, ResearchResult, ResearchSynthesis
from app.tools.web_search_tools import SearchProvider, format_hits_for_prompt
from app.utils.logger import get_logger
from app.utils.retry_handler import retry_async

log = get_logger(__name__)


class ResearchInput(BaseModel):
    original_topic: str
    angle: str
    query: str
    user_context: Optional[str] = None


class WebSearchAgent(SocialAgent):
    name = "Web Search Agent"
    role = "Researches current, relevant facts with sources"
    output_schema = ResearchSynthesis
    temperature = 0.0  # extract facts exactly as the search results state them
    instructions = [
        "You are given web search results. Extract only facts that are explicitly supported by those results.",
        "Every finding must cite the exact URL of the result it came from. Do not invent facts, numbers or URLs.",
        "Ignore results that are irrelevant to the topic and angle.",
        "Return a 2-3 sentence 'summary' and up to 6 'findings'.",
    ]

    def __init__(self, *args, provider: Optional[SearchProvider] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.provider = provider

    async def run(self, data: ResearchInput) -> ResearchResult:
        if self.provider is None:
            return ResearchResult(search_performed=False, query=data.query, error="No web search provider configured")
        try:
            hits = await retry_async(
                lambda: self.provider.search(data.query, self.settings.search_max_results),
                self.policy,
                label="web search",
            )
        except Exception as exc:
            log.warning("Web search failed, continuing without research: %s", exc)
            return ResearchResult(search_performed=True, search_succeeded=False, query=data.query, error=str(exc))
        if not hits:
            return ResearchResult(search_performed=True, search_succeeded=True, query=data.query, summary="")

        valid_urls = {h.url for h in hits}
        prompt = (
            f"Topic: {data.original_topic}\nAngle: {data.angle}\n\nSearch results:\n{format_hits_for_prompt(hits)}"
        )
        try:
            synthesis: ResearchSynthesis = await self.ask(prompt)
            findings = [f for f in synthesis.findings if f.source_url in valid_urls]
            dropped = len(synthesis.findings) - len(findings)
            if dropped:
                log.info("Dropped %d finding(s) whose source URL was not in the search results", dropped)
            summary = synthesis.summary
        except Exception as exc:
            log.warning("Research synthesis failed; using raw snippets: %s", exc)
            findings = [ResearchFinding(fact=h.snippet[:300], source_url=h.url, source_title=h.title) for h in hits if h.snippet]
            summary = ""
        return ResearchResult(
            search_performed=True,
            search_succeeded=True,
            query=data.query,
            summary=summary,
            findings=findings,
        )
