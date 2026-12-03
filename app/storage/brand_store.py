"""Brand profiles (data/brands.json): one per user, keyed by user id."""
from __future__ import annotations

from datetime import date
from typing import Optional

from app.auth.context import current_user, current_user_or_none
from app.schemas.brand_schema import BrandFields, BrandProfile
from app.schemas.post_schema import utcnow
from app.storage.base_storage import BaseStorage, Collection, Items
from app.storage.json_storage import to_record


class BrandStore:
    def __init__(self, storage: BaseStorage):
        self.storage = storage

    async def get(self, user_id: Optional[str] = None) -> Optional[BrandProfile]:
        """The current user's profile (or ``user_id``'s, for system tasks)."""
        if user_id is None:
            user = current_user_or_none()
            if user is None:
                return None
            user_id = user.user_id
        raw = await self.storage.get(Collection.BRANDS, user_id)
        return BrandProfile.model_validate(raw) if raw else None

    async def save(self, fields: BrandFields, theme_color: Optional[str] = None,
                   logo_urls: Optional[list[str]] = None, analyzed: bool = False) -> BrandProfile:
        user_id = current_user().user_id

        def op(items: Items) -> BrandProfile:
            raw = items.get(user_id)
            profile = BrandProfile.model_validate(raw) if raw else BrandProfile(user_id=user_id, name=fields.name)
            data = profile.model_dump()
            data.update(fields.model_dump())
            if theme_color is not None:
                data["theme_color"] = theme_color
            if logo_urls is not None:
                data["logo_urls"] = logo_urls
            if analyzed:
                data["analyzed_at"] = utcnow()
            if raw and raw.get("website_url") != fields.website_url and logo_urls is None:
                data["logo_urls"], data["theme_color"] = [], None  # the old site's logo no longer applies
            data["updated_at"] = utcnow()
            profile = BrandProfile.model_validate(data)
            items[user_id] = to_record(profile)
            return profile

        return await self.storage.mutate(Collection.BRANDS, op)

    async def mark_planned(self, user_id: str, day: date, pillars_used: int) -> None:
        def op(items: Items) -> None:
            raw = items.get(user_id)
            if raw is not None:
                raw["last_planned_for"] = day.isoformat()
                raw["pillar_cursor"] = int(raw.get("pillar_cursor", 0)) + pillars_used

        await self.storage.mutate(Collection.BRANDS, op)

    async def with_agent_enabled(self) -> list[BrandProfile]:
        """Every user whose daily agent is on (system task: the scheduler)."""
        return [BrandProfile.model_validate(r) for r in await self.storage.list(Collection.BRANDS)
                if (r.get("agent") or {}).get("enabled")]
