"""Liveness and readiness probes (unauthenticated, no sensitive detail)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.dependencies import AppContainer, get_container
from app.storage.base_storage import Collection

router = APIRouter(tags=["health"])


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(container: AppContainer = Depends(get_container)):
    checks: dict[str, dict] = {}
    try:
        await container.storage.list(Collection.SCHEDULES)
        checks["storage"] = {"ok": True}
    except Exception as exc:
        checks["storage"] = {"ok": False, "error": exc.__class__.__name__}
    checks["llm"] = {"ok": container.orchestrator.llm_available, "provider": container.settings.llm_provider}
    checks["scheduler"] = {
        "ok": True,
        "running_in_this_process": container.scheduler.running,
        "owner": container.scheduler.is_owner,
    }
    checks["connectors"] = {"ok": True, "mode": container.settings.connector_mode}
    checks["web_search"] = {"ok": True, "configured": container.orchestrator.web_search.provider is not None}
    checks["image_generation"] = {"ok": True, "configured": container.orchestrator.image_generator.provider is not None}
    is_ready = all(c["ok"] for c in checks.values())
    return JSONResponse(status_code=200 if is_ready else 503, content={"ready": is_ready, "checks": checks})
