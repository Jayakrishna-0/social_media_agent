"""Brands: several per login. Read a website once (analyze), let the user edit, save. Used by every post."""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field, field_validator

from app.dependencies import HTTP_422, AppContainer, get_container, rate_limit
from app.schemas.brand_schema import AnalyzeRequest, AnalyzeResponse, BrandFields, BrandProfile
from app.storage.brand_store import BrandError
import asyncio

from app.tools.web_search_tools import format_hits_for_prompt
from app.tools.website_tools import WebsiteError, find_url, is_blocked, locate_website, read_from_search, read_site
from app.utils.logger import get_logger
from app.utils.retry_handler import PermanentError

router = APIRouter(prefix="/api/brands", tags=["brands"])
log = get_logger(__name__)


class BrandSaveRequest(BrandFields):
    theme_color: Optional[str] = Field(default=None, max_length=9)
    logo_urls: Optional[list[str]] = None  # from an analysis; None keeps what is saved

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


def _bad(exc: BrandError) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if "not found" in str(exc).lower() else HTTP_422
    return HTTPException(code, str(exc))


async def _save(container: AppContainer, body: BrandSaveRequest, brand_id: Optional[str]) -> BrandProfile:
    fields = BrandFields.model_validate(body.model_dump(exclude={"theme_color", "logo_urls"}))
    analyzed = body.logo_urls is not None  # the form sends the analysis' logos only after an analysis
    try:
        return await container.brands.save(fields, brand_id=brand_id, theme_color=body.theme_color if analyzed else None,
                                           logo_urls=body.logo_urls, analyzed=analyzed)
    except BrandError as exc:
        raise _bad(exc) from exc


@router.get("", response_model=list[BrandProfile])
async def list_brands(container: AppContainer = Depends(get_container)):
    """All of the user's brands (the first is their default brand)."""
    return await container.brands.list()


@router.post("", response_model=BrandProfile, status_code=status.HTTP_201_CREATED)
async def create_brand(body: BrandSaveRequest, container: AppContainer = Depends(get_container)):
    return await _save(container, body, None)


@router.get("/{brand_id}", response_model=BrandProfile)
async def get_brand(brand_id: str, container: AppContainer = Depends(get_container)):
    brand = await container.brands.get(brand_id)
    if brand is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Brand not found")
    return brand


@router.put("/{brand_id}", response_model=BrandProfile)
async def update_brand(brand_id: str, body: BrandSaveRequest, container: AppContainer = Depends(get_container)):
    return await _save(container, body, brand_id)


@router.delete("/{brand_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_brand(brand_id: str, container: AppContainer = Depends(get_container)):
    try:
        await container.brands.delete(brand_id)
    except BrandError as exc:
        raise _bad(exc) from exc


@router.post("/analyze", response_model=AnalyzeResponse, dependencies=[Depends(rate_limit)])
async def analyze_brand(body: AnalyzeRequest, container: AppContainer = Depends(get_container)):
    """Read the website and draft a profile. Nothing is saved: the user reviews it first."""
    if not container.brand_analyzer.llm_available:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The AI is not configured on the server")
    provider = container.orchestrator.web_search.provider
    try:
        url = find_url(body.website) or await locate_website(body.website, provider)
    except (WebsiteError, PermanentError) as exc:
        raise HTTPException(HTTP_422, f"Could not find that website: {exc}") from exc
    if body.use_search:
        try:
            page = await read_from_search(url, provider)
        except (WebsiteError, PermanentError) as exc:
            raise HTTPException(HTTP_422, {"code": "no_search_results", "website": url, "message": (
                f"Nothing useful was found about {url} in web search. Fill in the fields yourself.")}) from exc
    else:
        try:
            page = await read_site(url, max_pages=8)  # the home page and its key pages (about, product, customers...)
        except Exception as exc:
            if is_blocked(exc):  # the browser shows the choice: web search results, or fill in the fields
                log.info("Brand website %s blocked automated reading: %s", url, exc)
                raise HTTPException(HTTP_422, {"code": "website_blocked", "website": url, "message": (
                    f"{url} blocks automated reading. Use web search results about it, or fill in the fields yourself.")}) from exc
            if isinstance(exc, (WebsiteError, PermanentError)):
                raise HTTPException(HTTP_422, f"Could not read that website: {exc}") from exc
            raise
    research = await _research(provider, page.name, page.url) if not body.use_search else None
    analysis = await container.brand_analyzer.run(page, research)
    draft = BrandFields(
        website_url=page.url,
        name=(analysis.name or page.name)[:120],
        product=analysis.product[:600],
        audience=analysis.audience[:400],
        voice=analysis.voice[:300],
        competitors=analysis.competitors,
        content_pillars=analysis.content_pillars,
        key_facts=analysis.key_facts,
    )
    notes = list(analysis.notes[:5])
    if len(page.pages) <= 1 and not body.use_search:
        notes.append("Only the home page could be read, so the facts may be thin: add more yourself.")
    return AnalyzeResponse(draft=draft, theme_color=page.theme_color, logo_urls=page.logo_urls[:6],
                           source="search" if body.use_search else "website", notes=notes, pages_read=page.pages)


async def _research(provider, name: str, url: str) -> str | None:
    """What the web says about the brand beyond its own site (customers, results, reviews): one search, optional."""
    if provider is None:
        return None
    host = (urlparse(url).hostname or "").removeprefix("www.")
    try:
        hits = await asyncio.wait_for(provider.search(f'"{name}" {host} customers results case study review', 6), 20)
    except Exception as exc:  # the profile is still made from the site alone
        log.info("Brand research search for %s failed: %s", host, exc)
        return None
    hits = [h for h in hits if h.snippet]
    return format_hits_for_prompt(hits) if hits else None
