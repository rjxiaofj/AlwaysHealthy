from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    assessments,
    auth,
    consents,
    conversations,
    health,
    knowledge,
    plans,
    profiles,
    reminders,
    report_records,
    reports,
    security,
    tracking,
    wearables,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(consents.router)
api_router.include_router(profiles.router)
api_router.include_router(conversations.router)
api_router.include_router(assessments.router)
api_router.include_router(plans.router)
api_router.include_router(tracking.router)
# report_records 必须先注册：它的 /reports/records 是固定路径，
# 晚于 reports 注册会被 /reports/{report_id} 先吃掉，变成 UUID 解析失败
api_router.include_router(report_records.router)
api_router.include_router(reports.router)
api_router.include_router(reminders.router)
api_router.include_router(knowledge.router)
api_router.include_router(wearables.router)
api_router.include_router(security.router)
api_router.include_router(admin.router)

health_router = APIRouter()
health_router.include_router(health.router)
