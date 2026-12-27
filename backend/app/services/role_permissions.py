"""Права по роли из «Настройки → Пользователи → Права доступа» (флаги RoleTabVisibility).

Галка действует для всех ролей, и для Админа тоже (настройки доступны только Админу, так что
включить её обратно он может всегда). У роли без строки в таблице права включены по умолчанию
только у Админа и Управляющего. Бэкенд не знает пользователя по сессии - его id приходит
заголовком X-Actor-User-Id от Next.js (см. api/v1/endpoints/planner.py::actor).
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.role_tab_visibility import RoleTabVisibility
from app.models.user import ROLE_ADMIN, ROLE_DIRECTOR, ROLE_MANAGER, User

FLAG_MANUAL_PAYMENTS = "manual_payments"
FLAG_TASK_BOARD_EMPLOYEE_FILTER = "task_board_employee_filter"
FLAG_VIDEO_JOBS_MANAGE = "video_jobs_manage"
FLAG_PLANNER_ANY_STATUS_ORDERS = "planner_any_status_orders"
FLAG_BONUS_CALC = "bonus_calc"
FLAG_VIDEO_ARCHIVE = "video_archive"
# Роль без строки в таблице: право по умолчанию у Админа и Управляющего, кроме этих флагов.
_DEFAULT_ROLES = {FLAG_VIDEO_ARCHIVE: (ROLE_ADMIN, ROLE_DIRECTOR)}


def role_has_flag(db: Session, role: str | None, flag: str) -> bool:
    if not role:
        return False
    row = db.scalar(select(RoleTabVisibility).where(RoleTabVisibility.role == role))
    if row is None:  # роль не настроена: право по умолчанию только у Админа и Управляющего
        return role in _DEFAULT_ROLES.get(flag, (ROLE_ADMIN, ROLE_MANAGER, ROLE_DIRECTOR))
    return bool(getattr(row, flag))


def user_has_flag(db: Session, user_id: uuid.UUID | None, flag: str) -> bool:
    user = db.get(User, user_id) if user_id else None
    return user is not None and role_has_flag(db, user.role, flag)
