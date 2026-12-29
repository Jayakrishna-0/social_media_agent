"""Facebook Pages and Slack channels: find them from the connected account and choose which receive posts.

Works like /api/whatsapp/groups, one list per platform (and per brand):

* ``GET /api/channels/{platform}?refresh=true`` asks the connected account now; ``refresh=false`` lists the saved ones.
* ``POST /api/channels/{platform}/select`` marks places as receiving posts.
* ``PUT /api/channels/{platform}/{id}`` turns one on/off; ``DELETE`` removes it from the selection.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies import AppContainer, get_container
from app.integrations.destination_manager import UnknownDestinationError
from app.schemas.connector_schema import (
    Destination,
    DestinationDiscoveryResponse,
    DestinationSelectRequest,
    GroupUpdateRequest,
)
from app.schemas.input_schema import CHANNEL_PLATFORMS, Platform

router = APIRouter(prefix="/api/channels", tags=["channels"])


def _platform(platform: Platform) -> Platform:
    if platform not in CHANNEL_PLATFORMS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{platform.value} has no channels or Pages to choose")
    return platform


def _unknown(exc: UnknownDestinationError) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, str(exc).strip("'\""))


@router.get("/{platform}", response_model=DestinationDiscoveryResponse)
async def list_destinations(platform: Platform, refresh: bool = False, container: AppContainer = Depends(get_container)):
    """The saved Pages/channels (refresh=false), or ask the connected account for them now (refresh=true)."""
    platform = _platform(platform)
    if refresh:
        return await container.destinations.discover(platform)
    connector = container.destinations.connector(platform)
    return DestinationDiscoveryResponse(platform=platform, supported=connector is not None,
                                        destinations=await container.destinations.list_known(platform))


@router.post("/{platform}/select", response_model=list[Destination])
async def select_destinations(platform: Platform, body: DestinationSelectRequest,
                              container: AppContainer = Depends(get_container)):
    try:
        return await container.destinations.select(_platform(platform), body.destination_ids, replace=body.replace)
    except UnknownDestinationError as exc:
        raise _unknown(exc) from exc


@router.get("/{platform}/selected", response_model=list[Destination])
async def selected_destinations(platform: Platform, container: AppContainer = Depends(get_container)):
    return await container.destinations.list_selected(_platform(platform))


@router.put("/{platform}/{destination_id}", response_model=Destination)
async def update_destination(platform: Platform, destination_id: str, body: GroupUpdateRequest,
                             container: AppContainer = Depends(get_container)):
    try:
        return await container.destinations.update(_platform(platform), destination_id, body.enabled, body.selected)
    except UnknownDestinationError as exc:
        raise _unknown(exc) from exc


@router.delete("/{platform}/{destination_id}", response_model=Destination)
async def remove_destination(platform: Platform, destination_id: str, container: AppContainer = Depends(get_container)):
    """Take a Page/channel out of the selection; it no longer receives posts (it stays in the list)."""
    try:
        return await container.destinations.update(_platform(platform), destination_id, enabled=None, selected=False)
    except UnknownDestinationError as exc:
        raise _unknown(exc) from exc
