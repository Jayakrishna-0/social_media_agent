"""WhatsApp group discovery and selection APIs."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.dependencies import AppContainer, get_container
from app.schemas.connector_schema import GroupDiscoveryResponse, GroupSelectRequest, GroupUpdateRequest, WhatsAppGroup
from app.schemas.input_schema import Platform

router = APIRouter(prefix="/api/whatsapp", tags=["whatsapp"])


@router.get("/groups", response_model=GroupDiscoveryResponse)
async def list_groups(refresh: bool = True, container: AppContainer = Depends(get_container)):
    """Discover groups from the connected integration (refresh=true) or list stored ones."""
    if refresh:
        return await container.group_manager.discover()
    caps = await container.connectors[Platform.WHATSAPP].get_capabilities()
    return GroupDiscoveryResponse(supported=caps.can_discover_groups, groups=await container.group_manager.list_known())


@router.post("/groups/select", response_model=list[WhatsAppGroup])
async def select_groups(body: GroupSelectRequest, container: AppContainer = Depends(get_container)):
    return await container.group_manager.select(body.group_ids, replace=body.replace)


@router.get("/groups/selected", response_model=list[WhatsAppGroup])
async def selected_groups(container: AppContainer = Depends(get_container)):
    return await container.group_manager.list_selected()


@router.put("/groups/{group_id}", response_model=WhatsAppGroup)
async def update_group(group_id: str, body: GroupUpdateRequest, container: AppContainer = Depends(get_container)):
    return await container.group_manager.update(group_id, enabled=body.enabled, selected=body.selected)


@router.delete("/groups/{group_id}", response_model=WhatsAppGroup)
async def remove_group(group_id: str, container: AppContainer = Depends(get_container)):
    """Remove a group from the selection; it will no longer receive posts."""
    return await container.group_manager.remove(group_id)
