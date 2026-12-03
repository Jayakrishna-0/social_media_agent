"""Schedule management APIs (Mode B)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies import AppContainer, get_container, rate_limit
from app.schemas.post_schema import ExecutionRecord
from app.schemas.schedule_schema import ScheduleCreateRequest, ScheduleUpdateRequest, ScheduleView

router = APIRouter(prefix="/api/schedules", tags=["schedules"])


@router.post("", response_model=ScheduleView, status_code=status.HTTP_201_CREATED, dependencies=[Depends(rate_limit)])
async def create_schedule(body: ScheduleCreateRequest, container: AppContainer = Depends(get_container)):
    """Create a recurring schedule from a completed Mode A execution (topic is taken from it)."""
    if not body.confirm:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Set confirm=true to create the schedule")
    return await container.schedules.create(body.source_execution_id, body.schedule)


@router.get("", response_model=list[ScheduleView])
async def list_schedules(include_deleted: bool = False, container: AppContainer = Depends(get_container)):
    return await container.schedules.list(include_deleted=include_deleted)


@router.get("/{schedule_id}", response_model=ScheduleView)
async def get_schedule(schedule_id: str, container: AppContainer = Depends(get_container)):
    return await container.schedules.view(schedule_id)


@router.put("/{schedule_id}", response_model=ScheduleView)
async def update_schedule(schedule_id: str, body: ScheduleUpdateRequest, container: AppContainer = Depends(get_container)):
    return await container.schedules.update(schedule_id, body)


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(schedule_id: str, container: AppContainer = Depends(get_container)):
    await container.schedules.delete(schedule_id)


@router.post("/{schedule_id}/pause", response_model=ScheduleView)
async def pause_schedule(schedule_id: str, container: AppContainer = Depends(get_container)):
    return await container.schedules.pause(schedule_id)


@router.post("/{schedule_id}/resume", response_model=ScheduleView)
async def resume_schedule(schedule_id: str, container: AppContainer = Depends(get_container)):
    return await container.schedules.resume(schedule_id)


@router.get("/{schedule_id}/executions", response_model=list[ExecutionRecord])
async def schedule_executions(
    schedule_id: str, limit: int = Query(50, ge=1, le=500), container: AppContainer = Depends(get_container)
):
    return await container.schedules.executions(schedule_id, limit)


@router.get("/{schedule_id}/upcoming")
async def upcoming_runs(schedule_id: str, count: int = Query(10, ge=1, le=100), container: AppContainer = Depends(get_container)):
    schedule = await container.schedules.require(schedule_id)
    return {"schedule_id": schedule_id, "timezone": schedule.timezone, "upcoming_runs": container.schedules.upcoming_runs(schedule, count)}
