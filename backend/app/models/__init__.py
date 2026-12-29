"""Import all ORM models here so Base.metadata is fully populated for Alembic
autogenerate and for `Base.metadata.create_all()` in tests.
"""

from app.models.app_settings import AppSettings
from app.models.bay import (
    Bay,
    BayEvent,
    BayIssue,
    BayLatestFrame,
    BayOccupancy,
    BaySnapshotRequest,
    CameraStatus,
    GateStay,
)
from app.models.body_car import BodyCar
from app.models.body_car_stage import BodyCarStage
from app.models.bonus_calculation import BonusCalcSettings, BonusCalculation
from app.models.bonus_fund_entry import BonusFundEntry
from app.models.budget_entry import BudgetEntry
from app.models.call_record import CallRecord
from app.models.camera import Camera
from app.models.car_recommendation import CarRecommendation
from app.models.cash_entry import CashEntry
from app.models.cost_expense import CostExpense
from app.models.cost_item import CostItem
from app.models.crm_task import CrmTask, CrmTaskAction, CrmTaskComment
from app.models.department import Department
from app.models.employee import Employee
from app.models.import_batch import ImportBatch
from app.models.leads_settings import LeadsSettings
from app.models.mechanic_comment import MechanicComment
from app.models.mechanic_video import MechanicVideo
from app.models.phone_source import PhoneSource
from app.models.planner_day_master import PlannerDayMaster
from app.models.plate_label import PlateLabelFrame
from app.models.repair_request_attempt import RepairRequestAttempt
from app.models.role_tab_visibility import RoleTabVisibility
from app.models.schedule_audit_log import ScheduleAuditLog
from app.models.slesarka_status import SlesarkaStatus
from app.models.telephony_settings import TelephonySettings
from app.models.user import User
from app.models.video_clip import VideoClip
from app.models.website_lead import WebsiteLead
from app.models.work_order import WorkOrder
from app.models.work_order_executor import WorkOrderExecutor
from app.models.work_order_invoice import WorkOrderInvoice
from app.models.work_order_line import WorkOrderLaborLine, WorkOrderPartLine
from app.models.work_order_payment_event import WorkOrderPaymentEvent
from app.models.work_order_payment_history import WorkOrderPaymentHistory
from app.models.work_order_status_history import WorkOrderStatusHistory
from app.models.workshop import Workshop
from app.models.workshop_job import WorkshopJob
from app.models.workshop_phone_mapping import WorkshopPhoneMapping
from app.models.workshop_source_department import WorkshopSourceDepartment

__all__ = [
    "MechanicComment",
    "MechanicVideo",
    "WorkOrder",
    "ImportBatch",
    "WorkOrderExecutor",
    "WorkOrderLaborLine",
    "WorkOrderPartLine",
    "WorkOrderStatusHistory",
    "WorkOrderPaymentHistory",
    "WorkOrderPaymentEvent",
    "WorkOrderInvoice",
    "AppSettings",
    "Department",
    "Employee",
    "PlannerDayMaster",
    "PlateLabelFrame",
    "Workshop",
    "User",
    "VideoClip",
    "SlesarkaStatus",
    "ScheduleAuditLog",
    "RoleTabVisibility",
    "CashEntry",
    "CostItem",
    "CarRecommendation",
    "CostExpense",
    "WorkshopJob",
    "BodyCar",
    "BodyCarStage",
    "TelephonySettings",
    "PhoneSource",
    "CallRecord",
    "WorkshopSourceDepartment",
    "WorkshopPhoneMapping",
    "LeadsSettings",
    "WebsiteLead",
    "BonusCalcSettings",
    "BonusCalculation",
    "BonusFundEntry",
    "BudgetEntry",
    "Bay",
    "BayEvent",
    "BayIssue",
    "BayLatestFrame",
    "Camera",
    "CameraStatus",
    "BayOccupancy",
    "GateStay",
    "BaySnapshotRequest",
    "RepairRequestAttempt",
    "CrmTask",
    "CrmTaskComment",
    "CrmTaskAction",
]
