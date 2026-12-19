"""Mirror status for the banner of the local mirror site (production answers: not a mirror)."""

from fastapi import APIRouter, Depends

from app.api.deps import verify_api_token
from app.core.config import get_settings
from app.core.mirror import read_status

router = APIRouter(prefix="/mirror", tags=["mirror"], dependencies=[Depends(verify_api_token)])


@router.get("/status")
def mirror_status() -> dict:
    settings = get_settings()
    if settings.shadow_mode:
        return {"mirror": False, "shadow": True}
    if not settings.mirror_mode:
        return {"mirror": False}
    return {"mirror": True, **read_status(settings.mirror_status_file)}
