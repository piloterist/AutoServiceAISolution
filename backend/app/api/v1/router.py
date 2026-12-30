"""Aggregates all v1 routers under a single prefix."""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    archive,
    auth,
    bays,
    bonus_calc,
    bonus_fund,
    budget,
    cameras,
    cash,
    cockpit,
    crm_tasks,
    finance,
    import_work_orders,
    insurance,
    leads,
    mechanic_comments,
    mechanic_videos,
    mirror,
    mobile,
    planner,
    plate_labeling,
    receivables,
    repair_requests,
    settings,
    shared_video,
    telephony,
    work_orders,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(import_work_orders.router)
api_router.include_router(work_orders.router)
api_router.include_router(settings.router)
api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(planner.router)
api_router.include_router(telephony.router)
api_router.include_router(cockpit.router)
api_router.include_router(leads.router)
api_router.include_router(budget.router)
api_router.include_router(bonus_fund.router)
api_router.include_router(receivables.router)
api_router.include_router(cash.router)
api_router.include_router(finance.router)
api_router.include_router(insurance.router)
api_router.include_router(bonus_calc.router)
api_router.include_router(archive.router)
api_router.include_router(bays.router)
api_router.include_router(cameras.router)
api_router.include_router(repair_requests.router)
api_router.include_router(crm_tasks.router)
api_router.include_router(plate_labeling.router)
api_router.include_router(mirror.router)
api_router.include_router(mobile.router)
api_router.include_router(mechanic_comments.router)
api_router.include_router(mechanic_videos.router)
api_router.include_router(shared_video.router)
