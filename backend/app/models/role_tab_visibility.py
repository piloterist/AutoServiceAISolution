"""Per-role top-nav tab visibility - Settings → Пользователи → "Права
доступа". Replaces what used to be a single hardcoded rule (Мастер приёмщик
sees only Планер - see frontend middleware.ts) with a configurable table:
one row per role, listing which of the app's top-nav tabs that role can
reach. A role with no row here is unrestricted (sees every tab) - this is a
fail-open default, deliberately chosen so a missing/not-yet-configured row
never locks staff out.

/settings itself is NOT one of the configurable tabs - it stays hardcoded to
ROLE_ADMIN only (frontend middleware.ts), specifically so a role's own
visible-tabs list can never be edited into a state that locks every admin
out of the page that edits it.
"""

import uuid
from datetime import datetime

from sqlalchemy import ARRAY, Boolean, DateTime, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# Mirrors frontend/lib/nav-tabs.ts's NAV_TABS keys - kept as plain strings
# (not a hardcoded enum-like closed set at the DB layer) since it's product
# navigation, not client data, but validated against this exact list at the
# schema layer (see schemas/admin.py) the same way User.role is.
NAV_TAB_KEYS = (
    "/cockpit",
    "/dashboard",
    "/work-orders",
    "/planner",
    "/kanban",
    "/employees",
    "/analytics",
    "/telephony",
    "/leads",
    "/budget",
    "/cash",
    "/bays",
    "/errors",
    "/mobile",
)


class RoleTabVisibility(Base):
    __tablename__ = "role_tab_visibility"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    role: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    visible_tabs: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False)
    # "Все подразделения" (product ask, 2026-10-24): users with this role see
    # EVERY cash desk on the Касса page instead of only their own workshop's
    # (see services/cash_service.get_access).
    all_departments: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Корректировка кассы" (product ask, 2026-10-25): only users with this role
    # may create/change/delete cash entries for days other than today.
    cash_correction: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Дисквалификация заявок без попыток" (product ask, 2026-11-06): only users with this
    # role may disqualify a repair request that has fewer than two counted attempts.
    request_disqualify_unchecked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Ручная оплата ЗН" (product ask, 2026-12-03): may add / change / delete a payment by hand on
    # the work order card's «История оплат» tab. Админ may always.
    manual_payments: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Выбор сотрудника на доске задач" (product ask, 2026-12-03): others have «Все» locked.
    task_board_employee_filter: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Записи видеоконтроля" (product ask, 2026-12-18): удалять запись планировщика, созданную
    # видеоконтролем, и менять в ней пост, дату и время могут только роли с этой галкой.
    video_jobs_manage: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Видеть кассу" (product ask, 2026-12-18): без галки роль работает с кассой, но видит в ней
    # только записи, сделанные самим пользователем. По умолчанию включена.
    cash_view: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # "Заказ-наряды в любом статусе" (product ask, 2026-12-20): в планировщике при выборе ЗН поиск
    # показывает и закрытые/выполненные, даже если в настройках включено «не показывать закрытые».
    planner_any_status_orders: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Расчет бонусов" (product ask, 2026-12-25): вкладка «Расчет бонусов» на странице Финансы.
    bonus_calc: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # Закладки «Расчета бонусов» (product ask, 2026-12-29): какие из трёх видны роли, если стоит
    # «Расчет бонусов» (bonus_calc) и открыта страница Финансы.
    bonus_calc_manager: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    bonus_calc_insurance: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    bonus_calc_receptionist: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Видеоархив" (product ask, 2026-12-27): закладка «Видео» бокса - просмотр записи камер за
    # последние дни и сохранение клипов. По умолчанию только Админ и Директор.
    video_archive: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<RoleTabVisibility {self.role!r} {self.visible_tabs!r}>"
