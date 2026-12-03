"""Brand profile: read the website once (analyze), let the user edit, save. Used by every post."""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field, field_validator

from app.dependencies import HTTP_422, AppContainer, get_container, rate_limit
from app.schemas.brand_schema import AnalyzeRequest, AnalyzeResponse, BrandFields, BrandProfile
from app.tools.website_tools import WebsiteError, fetch_website, find_url, locate_website
from app.utils.logger import get_logger
from app.utils.retry_handler import PermanentError

router = APIRouter(prefix="/api/brand", tags=["brand"])
log = get_logger(__name__)


class BrandSaveRequest(BrandFields):
    theme_color: Optional[str] = Field(default=None, max_length=9)
    logo_urls: Optional[list[str]] = None  # from the analysis; None keeps what is saved

    @field_validator("logo_urls")
    @classmethod
    def _http_urls(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if v is None:
            return None
        return [u for u in v if urlparse(u).scheme in ("http", "https")][:6]

    @field_validator("theme_color")
    @classmethod
    def _hex(cls, v: Optional[str]) -> Optional[str]:
        if v and not (v.startswith("#") and len(v) in (4, 7) and all(c in "0123456789abcdefABCDEF" for c in v[1:])):
            return None
        return v


@router.get("", response_model=Optional[BrandProfile])
async def get_brand(container: AppContainer = Depends(get_container)):
    """The user's brand profile, or null before the one-time setup."""
    return await container.brands.get()


@router.post("/analyze", response_model=AnalyzeResponse, dependencies=[Depends(rate_limit)])
async def analyze_brand(body: AnalyzeRequest, container: AppContainer = Depends(get_container)):
    """Read the website and draft the profile. Nothing is saved: the user reviews it first."""
    if not container.brand_analyzer.llm_available:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The AI is not configured on the server")
    try:
        url = find_url(body.website) or await locate_website(body.website, container.orchestrator.web_search.provider)
        page = await fetch_website(url)
    except (WebsiteError, PermanentError) as exc:
        raise HTTPException(HTTP_422, f"Could not read that website: {exc}") from exc
    analysis = await container.brand_analyzer.run(page)
    existing = await container.brands.get()
    draft = BrandFields(
        website_url=page.url,
        name=analysis.name[:120] or page.name,
        product=analysis.product[:600],
        audience=analysis.audience[:400],
        voice=analysis.voice[:300],
        competitors=analysis.competitors,
        content_pillars=analysis.content_pillars,
        key_facts=analysis.key_facts,
        avoid=existing.avoid if existing else "",
        use_in_posts=existing.use_in_posts if existing else True,
        agent=existing.agent if existing else BrandFields.model_fields["agent"].default_factory(),
    )
    return AnalyzeResponse(draft=draft, theme_color=page.theme_color, logo_urls=page.logo_urls[:6])


@router.put("", response_model=BrandProfile)
async def save_brand(body: BrandSaveRequest, container: AppContainer = Depends(get_container)):
    fields = BrandFields.model_validate(body.model_dump(exclude={"theme_color", "logo_urls"}))
    analyzed = body.logo_urls is not None  # the form sends the analysis' logos only after an analysis
    return await container.brands.save(fields, theme_color=body.theme_color if analyzed else None,
                                       logo_urls=body.logo_urls, analyzed=analyzed)
