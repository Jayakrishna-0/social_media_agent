"""Brand profiles (data/brands.json): several per user.

Each brand has its own Composio user id, so it connects its own LinkedIn/Instagram/X/WhatsApp. A
user's first brand is their "default" brand: it is stored under the user id and uses the user's own
Composio id, so a profile and connections made before multiple brands existed keep working.
"""
from __future__ import annotations

import uuid
from typing import Optional

from app.auth.context import UserContext, current_user
from app.schemas.brand_schema import BrandFields, BrandProfile
from app.schemas.post_schema import utcnow
from app.storage.base_storage import BaseStorage, Collection, Items
from app.storage.json_storage import to_record

MAX_BRANDS = 3


class BrandError(ValueError):
    pass


def _profile(key: str, raw: dict) -> BrandProfile:
    """A stored brand; records from before multiple brands get their id (= the user id) here."""
    if "brand_id" not in raw:
        raw = {**raw, "brand_id": key, "is_default": True}
    return BrandProfile.model_validate(raw)


class BrandStore:
    def __init__(self, storage: BaseStorage):
        self.storage = storage

    async def list(self, user_id: Optional[str] = None) -> list[BrandProfile]:
        """The user's brands, default first, then by name."""
        user_id = user_id or current_user().user_id
        items = await self.storage.list(Collection.BRANDS)
        brands = [_profile(raw.get("brand_id") or raw["user_id"], raw) for raw in items if raw.get("user_id") == user_id]
        return sorted(brands, key=lambda b: (not b.is_default, b.name.lower()))

    async def get(self, brand_id: Optional[str] = None, user_id: Optional[str] = None) -> Optional[BrandProfile]:
        """One of the user's brands. Without ``brand_id``: the selected brand, else the default one."""
        ctx = current_user() if user_id is None else None
        user_id = user_id or ctx.user_id
        if brand_id is None and ctx is not None and ctx.brand_id:
            brand_id = ctx.brand_id
        if brand_id is None:
            brands = await self.list(user_id)
            return next((b for b in brands if b.is_default), brands[0] if brands else None)
        raw = await self.storage.get(Collection.BRANDS, brand_id)
        if raw is None or raw.get("user_id") != user_id:
            return None
        return _profile(brand_id, raw)

    async def save(self, fields: BrandFields, brand_id: Optional[str] = None, theme_color: Optional[str] = None,
                   logo_urls: Optional[list[str]] = None, analyzed: bool = False) -> BrandProfile:
        """Create a brand (``brand_id`` None) or update one of the user's brands."""
        user_id = current_user().user_id

        def op(items: Items) -> BrandProfile:
            mine = {k: _profile(k, r) for k, r in items.items() if r.get("user_id") == user_id}
            if brand_id is None:
                if len(mine) >= MAX_BRANDS:
                    raise BrandError(f"You can have up to {MAX_BRANDS} brands")
                if any(b.name.strip().lower() == fields.name.strip().lower() for b in mine.values()):
                    raise BrandError(f"You already have a brand called {fields.name}")
                first = not mine
                # the first brand is the default one: stored under the user id, using the user's Composio id
                new_id = user_id if first else f"brd_{uuid.uuid4().hex[:12]}"
                profile = BrandProfile(brand_id=new_id, user_id=user_id, name=fields.name, is_default=first,
                                       composio_user_id=None if first else f"u_{uuid.uuid4().hex}")
                old_site = None
            else:
                if brand_id not in mine:
                    raise BrandError("Brand not found")
                profile = mine[brand_id]
                if any(b.name.strip().lower() == fields.name.strip().lower() and k != brand_id for k, b in mine.items()):
                    raise BrandError(f"You already have a brand called {fields.name}")
                old_site = profile.website_url
            data = profile.model_dump()
            data.update(fields.model_dump())
            if theme_color is not None:
                data["theme_color"] = theme_color
            if logo_urls is not None:
                data["logo_urls"] = logo_urls
            elif brand_id is not None and old_site != fields.website_url:
                data["logo_urls"], data["theme_color"] = [], None  # the old site's logo no longer applies
            if analyzed:
                data["analyzed_at"] = utcnow()
            data["updated_at"] = utcnow()
            saved = BrandProfile.model_validate(data)
            items[saved.brand_id] = to_record(saved)
            return saved

        return await self.storage.mutate(Collection.BRANDS, op)

    async def delete(self, brand_id: str) -> None:
        """Delete one of the user's extra brands (the default brand stays)."""
        user_id = current_user().user_id

        def op(items: Items) -> None:
            raw = items.get(brand_id)
            if raw is None or raw.get("user_id") != user_id:
                raise BrandError("Brand not found")
            if _profile(brand_id, raw).is_default:
                raise BrandError("Your first brand can't be deleted; rename it instead")
            del items[brand_id]

        await self.storage.mutate(Collection.BRANDS, op)

    async def advance_pillars(self, brand_id: str, used: int) -> None:
        def op(items: Items) -> None:
            if brand_id in items:
                items[brand_id]["pillar_cursor"] = int(items[brand_id].get("pillar_cursor", 0)) + used

        await self.storage.mutate(Collection.BRANDS, op)

    @staticmethod
    def context(user: UserContext, brand: Optional[BrandProfile]) -> UserContext:
        """The context for acting as ``brand``: its own Composio id, its own data."""
        if brand is None:
            return UserContext(user_id=user.user_id, composio_user_id=user.composio_user_id, email=user.email)
        return UserContext(
            user_id=user.user_id,
            composio_user_id=brand.composio_user_id or user.composio_user_id,
            email=user.email,
            brand_id=brand.brand_id,
            default_brand=brand.is_default,
        )
