"""Deployment-wide configuration editable from the product's own Settings
page, not just env vars (see app/core/config.py for the deploy-time-only
settings that still require a redeploy to change).

Single-tenant hosted (see ARCHITECTURE.md) - one instance per client, so
there is only ever one row, fixed at id=1. Not a general key-value store;
add a column per setting as they're introduced, same as every other model
in this codebase.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, String, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AppSettings(Base):
    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)

    # ЗаказНаряд.ВидРемонта value that identifies an insurance-company
    # repair - picked from whatever distinct values are actually present in
    # imported work orders (see work_order_query_service.list_repair_types),
    # never hardcoded here. None = not configured yet.
    insurance_repair_type: Mapped[str | None] = mapped_column(String(150), nullable=True)
    # Whether "internal" insurance work orders should be excluded from
    # insurance reporting - exact meaning is a business rule for whatever
    # report reads this setting, not defined here.
    exclude_internal_insurance: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    # "Специфика PanMotors" group - a separate feature from the two fields
    # above (which drive the older insurance-reporting exclusion): what the
    # dashboard-style figures leave out - "none" / "internal" (WorkOrder.is_internal,
    # see services/internal_order_rules.py) / "external" (the insurance repair
    # type), see services/order_exclusion.py. (The old boolean column
    # exclude_internal_orders still exists in the table, unused - see the migration.)
    order_exclusion_mode: Mapped[str] = mapped_column(
        String(10), nullable=False, default="none", server_default="none"
    )
    # «Аллоцировать внешние» (product ask, 2026-11-26): on the Бюджеты page the revenue of an
    # insurance order is split between the workshops of its internal orders in proportion to
    # their amounts (services/insurance_allocation.py) instead of going to its own workshop.
    allocate_external: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # "Не показывать дебиторку старше" N days (product ask, 2026-10-29): a debt older
    # than this (counted as in the aging table: from its latest invoice, else from the
    # closing date) is hidden everywhere the ДЗ is shown (services/receivables_age.py).
    # NULL = no limit.
    receivables_max_age_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Not wired to any filtering logic yet - deliberately inert (see
    # SettingsForm.tsx's "в разработке" caption). Still persisted like any
    # other setting so its checkbox state survives a reload.
    hide_internal_orders: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # ЗаказНаряд.ВидРемонта values that count as warranty work (product ask,
    # 2026-10-23) - picked from the same distinct-values list as
    # insurance_repair_type above (see work_order_query_service.
    # list_repair_types), but a multi-select here since several distinct
    # repair-type strings can all mean "warranty" for this client. Feeds
    # the Финансы -> Дебиторская задолженность aging table's own
    # Все/Страховые/Текущие filter (see services/receivables_service.py) -
    # not used anywhere else (not cockpit's own ДЗ figure, not the work
    # orders list's only_receivables filter) per that product ask's own
    # scope. None/empty = nothing configured as warranty yet.
    warranty_repair_types: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    # "Виртуальные" (product ask, 2026-10-25): repair types picked from the same
    # list as warranty_repair_types. Like warranty, they never count as revenue
    # on any tab (see settings_service.revenue_excluded_repair_types).
    virtual_repair_types: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)

    # Runtime on/off switch for the Planner's "Получить ЗН" live 5Systems
    # plate lookup (see services/fivesystems_client.py) - distinct from
    # ENABLE_FIVESYSTEMS_LOOKUP in core/config.py, which gates whether the
    # integration is even *configured* on this deployment (credentials,
    # requires a redeploy to change) and must also be on for this to do
    # anything. This one lets staff turn the feature off day-to-day (e.g.
    # 5Systems is flaky, or they just don't want it active) without needing
    # a deploy - see api/v1/endpoints/planner.py's lookup endpoint, which
    # checks both.
    fivesystems_api_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    # "HH:MM" (Moscow time) - every non-Admin session is force-logged-out
    # once it's still active at/after this time (see frontend/middleware.ts
    # and lib/auth.ts's nextDailyBoundary; baked into the session cookie at
    # login, so changing this takes effect for sessions created AFTER the
    # change, same staleness tradeoff as allowedTabs). Kept as a plain
    # string, not SQL TIME - nothing here ever does time arithmetic in SQL,
    # and a string avoids datetime.time (de)serialization across the
    # Pydantic/JSON boundary for no benefit.
    daily_logout_time: Mapped[str] = mapped_column(
        String(5), nullable=False, default="23:30", server_default="23:30"
    )

    # Auto-links an unlinked Planner record (WorkshopJob/BodyCar with no
    # work_order_id yet) to a ЗН imported shortly afterward, matched by
    # phone or VIN (see services/planner_service.auto_match_planner_records
    # and services/planner_match_relay.py) - product ask, 2026-10-05: a
    # record is often created by phone/VIN ahead of the real 1C import,
    # which can lag by days. Off by default, same reasoning as
    # fivesystems_api_enabled above (an automatic write to Planner records
    # shouldn't start happening until an operator opts in).
    planner_auto_match_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    planner_auto_match_interval_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=180, server_default="180"
    )

    # Планировщик: как часто (секунд) страница сама подтягивает записи, чтобы у администратора
    # не висели устаревшие данные (видеоконтроль, другие сотрудники). 0 - не обновлять.
    planner_refresh_sec: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default="60"
    )

    # Доска задач CRM: как часто (секунд) страница сама подтягивает карточки. 0 - не обновлять.
    crm_board_refresh_sec: Mapped[int] = mapped_column(
        Integer, nullable=False, default=120, server_default="120"
    )

    # Планировщик: если открытая запись не тронута столько секунд, она сама сохраняется (когда
    # менялась) и закрывается, чтобы забытое окно не блокировало автообновление. 0 - не закрывать.
    planner_dialog_idle_sec: Mapped[int] = mapped_column(
        Integer, nullable=False, default=120, server_default="120"
    )

    # Hides ЗН already in a terminal status ("Закрыт"/"Выполнен") from the
    # Planner's "Заказ-наряд" search (services/planner_service.
    # search_work_orders) - product ask, 2026-10-05: linking a new Planner
    # record to a work order that's already done makes no sense. These two
    # literal status strings are this deployment's real Alpha-Auto values
    # (see WorkOrder.status's own docstring - plain free text, no enum) -
    # off by default so a client with different status wording isn't
    # silently affected; a work order with no status at all is never
    # hidden by this (nothing to match against).
    planner_search_exclude_closed_orders: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    # Касса: the locked period (product ask, 2026-10-24) - no cash entry can be
    # created, changed or deleted on a day from cash_lock_from to cash_lock_to,
    # both inclusive. Both set or both empty.
    cash_lock_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    cash_lock_to: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Контроль заявок на ремонт (product ask, 2026-11-06; services/request_control_service.py).
    # Master switch: off = no overdue requests anywhere (bell, popup, list, Ошибки).
    request_control_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # Days from the request's creation by which the 1st / the 2nd real conversation with the
    # client must have happened; later -> "просрочен первый / второй звонок".
    request_first_call_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    request_second_call_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=7, server_default="7"
    )
    # An outgoing answered call counts as an attempt only from this many seconds of talk.
    request_min_talk_sec: Mapped[int] = mapped_column(
        Integer, nullable=False, default=20, server_default="20"
    )
    # Yellow popup in the Planner listing the overdue requests of the user's цех.
    request_popup_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    request_popup_interval_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30"
    )
    # A request without a work order older than this is disqualified automatically.
    request_auto_disqualify_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30"
    )

    # Доска задач CRM (product ask, 2026-11-15; services/crm_task_service.py): сколько дней
    # телефон висит в столбце «На контроле», прежде чем карточка краснеет розовым / красным.
    # Оба срока считаются от попадания карточки в столбец; счётчик в планировщике - число
    # карточек, дошедших хотя бы до розового срока.
    crm_task_warn_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    crm_task_overdue_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    # Карточки «Отказ» / «Заказ-наряд» старше стольких дней (в столбце) уходят с доски в архив;
    # вернуть их можно галкой «Показать архивные».
    crm_task_archive_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30"
    )
    # Видеоконтроль боксов («Контролировать посты»). Камера, считав номер, всегда ищет запись
    # планировщика на ВСЕХ постах цеха. Выключено (по умолчанию): найденная запись начинается на
    # том посту, где создана (на посту камеры ничего не начинается). Включено: найденная запись
    # переносится на пост камеры; не нашлась ни на одном посту - создаётся на посту камеры.
    control_posts_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    # Стоимость нормочаса, руб. (product ask, 2026-12-27): стоимость работ ЗН / эта цифра =
    # оплаченные нормочасы; по ним считается «Окупаемость» ЗН (services/shop_time_service.py).
    norm_hour_cost: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("2500"), server_default="2500"
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<AppSettings insurance_repair_type={self.insurance_repair_type!r}>"
