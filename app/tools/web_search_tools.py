"""Web search providers (Tavily, SerpAPI). Results are normalised to ``SearchHit``."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

import httpx
from pydantic import BaseModel

from app.config import Settings
from app.utils.retry_handler import AuthError, PermanentError, TransientError


class SearchHit(BaseModel):
    title: str
    url: str
    snippet: str
    published: Optional[str] = None


class SearchUnavailableError(PermanentError):
    pass


class SearchProvider(ABC):
    name: str

    @abstractmethod
    async def search(self, query: str, max_results: int) -> list[SearchHit]: ...


class TavilySearch(SearchProvider):
    name = "tavily"

    def __init__(self, api_key: str):
        from tavily import AsyncTavilyClient

        self._client = AsyncTavilyClient(api_key=api_key)

    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        try:
            data = await self._client.search(query, max_results=max_results, search_depth="basic", topic="general", timeout=30)
        except Exception as exc:
            name = exc.__class__.__name__
            if "InvalidAPIKey" in name or "Forbidden" in name:
                raise AuthError(f"Tavily: {exc}") from exc
            if "BadRequest" in name:
                raise PermanentError(f"Tavily: {exc}") from exc
            raise TransientError(f"Tavily: {exc}") from exc
        return [
            SearchHit(
                title=r.get("title", ""),
                url=r.get("url", ""),
                snippet=(r.get("content") or "")[:500],  # enough for facts; keeps research tokens down
                published=r.get("published_date"),
            )
            for r in data.get("results", [])
            if r.get("url")
        ]


class SerpApiSearch(SearchProvider):
    name = "serpapi"
    endpoint = "https://serpapi.com/search.json"

    def __init__(self, api_key: str):
        self._api_key = api_key

    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        params = {"engine": "google", "q": query, "num": max_results, "api_key": self._api_key}
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(self.endpoint, params=params)
        except httpx.HTTPError as exc:
            raise TransientError(f"SerpAPI: {exc.__class__.__name__}") from exc
        if resp.status_code in (401, 403):
            raise AuthError("SerpAPI rejected the API key")
        if resp.status_code == 429 or resp.status_code >= 500:
            raise TransientError(f"SerpAPI HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise PermanentError(f"SerpAPI HTTP {resp.status_code}")
        return [
            SearchHit(title=r.get("title", ""), url=r.get("link", ""), snippet=r.get("snippet", ""), published=r.get("date"))
            for r in resp.json().get("organic_results", [])[:max_results]
            if r.get("link")
        ]


def build_search_provider(settings: Settings) -> Optional[SearchProvider]:
    if settings.search_provider == "tavily" and settings.tavily_api_key:
        return TavilySearch(settings.tavily_api_key.get_secret_value())
    if settings.search_provider == "serpapi" and settings.serpapi_api_key:
        return SerpApiSearch(settings.serpapi_api_key.get_secret_value())
    return None


def format_hits_for_prompt(hits: list[SearchHit]) -> str:
    lines = []
    for i, hit in enumerate(hits, 1):
        date = f" ({hit.published})" if hit.published else ""
        lines.append(f"[{i}] {hit.title}{date}\nURL: {hit.url}\n{hit.snippet}")
    return "\n\n".join(lines)
