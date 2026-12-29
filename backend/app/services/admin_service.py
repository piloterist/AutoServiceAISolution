"""CRUD for the Settings page's admin-only tables (Пользователи,
Подразделения, Цеха, Статусы слесарки) and audit log listing.

Thin by design - each function does one query/mutation and commits; the
uniqueness/role/workshop_type validation lives in the Pydantic schemas
(schemas/admin.py) and is called explicitly here before writing, same
pattern as the rest of this codebase's services.
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.department import Department
from app.models.employee import Employee
from app.models.role_tab_visibility import NAV_TAB_KEYS, RoleTabVisibility
from app.models.schedule_audit_log import ScheduleAuditLog
from app.models.slesarka_status import SlesarkaStatus
from app.models.user import User
from app.models.work_order import WorkOrder
from app.models.workshop import Workshop
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services import auth_service

# ---- Подразделения ----------------------------------------------------


def list_departments(db: Session) -> list[Department]:
    return list(db.scalars(select(Department).order_by(Department.name)))


def create_department(db: Session, *, name: str) -> Department:
    department = Department(name=name.strip())
    db.add(department)
    db.commit()
    db.refresh(department)
    return department


def update_department(db: Session, department_id: uuid.UUID, *, name: str) -> Department | None:
    department = db.get(Department, department_id)
    if department is None:
        return None
    department.name = name.strip()
    db.commit()
    db.refresh(department)
    return department


def delete_department(db: Session, department_id: uuid.UUID) -> bool:
    department = db.get(Department, department_id)
    if department is None:
        return False
    db.delete(department)
    db.commit()
    return True


# ---- Цеха ---------------------------------------------------------------


def _workshop_with_department_name(db: Session, workshop: Workshop) -> tuple[Workshop, str]:
    department = db.get(Department, workshop.department_id)
    return workshop, department.name if department else ""


def list_workshops(db: Session) -> list[tuple[Workshop, str]]:
    workshops = db.scalars(select(Workshop).order_by(Workshop.workshop_type)).all()
    return [_workshop_with_department_name(db, w) for w in workshops]


def create_workshop(db: Session, *, data: dict) -> tuple[Workshop, str]:
    workshop = Workshop(**data)
    db.add(workshop)
    db.commit()
    db.refresh(workshop)
    return _workshop_with_department_name(db, workshop)


def update_workshop(
    db: Session, workshop_id: uuid.UUID, *, data: dict
) -> tuple[Workshop, str] | None:
    workshop = db.get(Workshop, workshop_id)
    if workshop is None:
        return None
    for key, value in data.items():
        setattr(workshop, key, value)
    db.commit()
    db.refresh(workshop)
    return _workshop_with_department_name(db, workshop)


def delete_workshop(db: Session, workshop_id: uuid.UUID) -> bool:
    workshop = db.get(Workshop, workshop_id)
    if workshop is None:
        return False
    db.delete(workshop)
    db.commit()
    return True


# ---- Соответствие "строка 1С" -> цех (см. models/workshop_source_department.py,
# services/cockpit_service.py) ----------------------------------------------


def _source_department_with_labels(
    db: Session, row: WorkshopSourceDepartment
) -> tuple[WorkshopSourceDepartment, str]:
    workshop = db.get(Workshop, row.workshop_id)
    if workshop is None:
        return row, ""
    department = db.get(Department, workshop.department_id)
    department_name = department.name if department else ""
    return row, f"{department_name} — {workshop.workshop_type}"


def list_workshop_source_departments(db: Session) -> list[tuple[WorkshopSourceDepartment, str]]:
    rows = db.scalars(
        select(WorkshopSourceDepartment).order_by(WorkshopSourceDepartment.source_department)
    ).all()
    return [_source_department_with_labels(db, r) for r in rows]


def list_unmapped_source_departments(db: Session) -> list[str]:
    """Distinct WorkOrder.department values with no Workshop mapping yet -
    what an operator still needs to assign (see Settings -> Цеха ->
    "Соответствие 1С")."""
    mapped = select(WorkshopSourceDepartment.source_department)
    return list(
        db.scalars(
            select(WorkOrder.department)
            .where(WorkOrder.department.is_not(None), WorkOrder.department.not_in(mapped))
            .distinct()
            .order_by(WorkOrder.department)
        )
    )


def create_workshop_source_department(
    db: Session, *, workshop_id: uuid.UUID, source_department: str
) -> tuple[WorkshopSourceDepartment, str]:
    row = WorkshopSourceDepartment(
        workshop_id=workshop_id, source_department=source_department.strip()
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _source_department_with_labels(db, row)


def update_workshop_source_department(
    db: Session, row_id: uuid.UUID, *, workshop_id: uuid.UUID, source_department: str
) -> tuple[WorkshopSourceDepartment, str] | None:
    row = db.get(WorkshopSourceDepartment, row_id)
    if row is None:
        return None
    row.workshop_id = workshop_id
    row.source_department = source_department.strip()
    db.commit()
    db.refresh(row)
    return _source_department_with_labels(db, row)


def delete_workshop_source_department(db: Session, row_id: uuid.UUID) -> bool:
    row = db.get(WorkshopSourceDepartment, row_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


# ---- Пользователи ---------------------------------------------------------


def _user_with_department_name(db: Session, user: User) -> tuple[User, str | None]:
    if user.department_id is None:
        return user, None
    department = db.get(Department, user.department_id)
    return user, department.name if department else None


def list_users(db: Session) -> list[tuple[User, str | None]]:
    users = db.scalars(select(User).order_by(User.full_name)).all()
    return [_user_with_department_name(db, u) for u in users]


class EmployeeLinkError(Exception):
    """The chosen employee does not exist or is already linked to another user."""


def _check_employee_link(
    db: Session, employee_id: uuid.UUID | None, user_id: uuid.UUID | None
) -> None:
    """An employee may be linked to one user only - refuse a second one with a message
    naming who has it (the DB unique constraint is the last line of defence)."""
    if employee_id is None:
        return
    employee = db.get(Employee, employee_id)
    if employee is None:
        raise EmployeeLinkError("Сотрудник не найден")
    other = db.scalar(
        select(User).where(User.employee_id == employee_id, User.id != user_id)
        if user_id is not None
        else select(User).where(User.employee_id == employee_id)
    )
    if other is not None:
        raise EmployeeLinkError(
            f"Сотрудник «{employee.full_name}» уже привязан к пользователю «{other.full_name}»"
        )


def _clean_lines(lines: list[str] | None) -> list[str]:
    """Коды линий KPI: без пустых и повторов, порядок сохраняется."""
    return list(dict.fromkeys(line.strip() for line in (lines or []) if line and line.strip()))


def create_user(
    db: Session,
    *,
    full_name: str,
    login: str,
    password: str,
    role: str,
    theme: str,
    department_id: uuid.UUID | None,
    workshop_id: uuid.UUID | None,
    default_repair_type: str | None = None,
    employee_id: uuid.UUID | None = None,
    kpi_source_lines: list[str] | None = None,
    kpi_callback_minutes: int = 120,
    kpi_control_calls: bool = False,
) -> tuple[User, str | None]:
    _check_employee_link(db, employee_id, None)
    user = User(
        full_name=full_name.strip(),
        login=login.strip(),
        password_hash=auth_service.hash_password(password),
        role=role,
        theme=theme,
        department_id=department_id,
        workshop_id=workshop_id,
        default_repair_type=default_repair_type,
        employee_id=employee_id,
        kpi_source_lines=_clean_lines(kpi_source_lines),
        kpi_callback_minutes=kpi_callback_minutes,
        kpi_control_calls=kpi_control_calls,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return _user_with_department_name(db, user)


def update_user(
    db: Session,
    user_id: uuid.UUID,
    *,
    full_name: str,
    login: str,
    password: str | None,
    role: str,
    theme: str,
    department_id: uuid.UUID | None,
    workshop_id: uuid.UUID | None,
    default_repair_type: str | None = None,
    employee_id: uuid.UUID | None = None,
    kpi_source_lines: list[str] | None = None,
    kpi_callback_minutes: int = 120,
    kpi_control_calls: bool = False,
) -> tuple[User, str | None] | None:
    user = db.get(User, user_id)
    if user is None:
        return None
    _check_employee_link(db, employee_id, user_id)
    user.full_name = full_name.strip()
    user.login = login.strip()
    if password:
        user.password_hash = auth_service.hash_password(password)
    user.role = role
    user.theme = theme
    user.department_id = department_id
    user.workshop_id = workshop_id
    user.default_repair_type = default_repair_type
    user.employee_id = employee_id
    user.kpi_source_lines = _clean_lines(kpi_source_lines)
    user.kpi_callback_minutes = kpi_callback_minutes
    user.kpi_control_calls = kpi_control_calls
    db.commit()
    db.refresh(user)
    return _user_with_department_name(db, user)


def delete_user(db: Session, user_id: uuid.UUID) -> bool:
    user = db.get(User, user_id)
    if user is None:
        return False
    db.delete(user)
    db.commit()
    return True


# ---- Сотрудники ---------------------------------------------------------


def _employee_with_names(
    db: Session, employee: Employee
) -> tuple[Employee, str | None, str | None]:
    department_name = None
    if employee.department_id is not None:
        department = db.get(Department, employee.department_id)
        department_name = department.name if department else None

    workshop_label = None
    if employee.workshop_id is not None:
        workshop = db.get(Workshop, employee.workshop_id)
        if workshop is not None:
            w_department = db.get(Department, workshop.department_id)
            w_department_name = w_department.name if w_department else ""
            workshop_label = f"{w_department_name} / {workshop.workshop_type}"

    return employee, department_name, workshop_label


def list_employees(db: Session) -> list[tuple[Employee, str | None, str | None]]:
    employees = db.scalars(select(Employee).order_by(Employee.full_name)).all()
    return [_employee_with_names(db, e) for e in employees]


def create_employee(
    db: Session,
    *,
    full_name: str,
    specialty: str,
    phone: str | None = None,
    birth_date: date | None = None,
    car_plates: str | None = None,
    department_id: uuid.UUID | None,
    workshop_id: uuid.UUID | None,
) -> tuple[Employee, str | None, str | None]:
    employee = Employee(
        full_name=full_name.strip(),
        specialty=specialty,
        phone=phone.strip() if phone else None,
        birth_date=birth_date,
        car_plates=car_plates.strip() if car_plates and car_plates.strip() else None,
        department_id=department_id,
        workshop_id=workshop_id,
    )
    db.add(employee)
    db.commit()
    db.refresh(employee)
    return _employee_with_names(db, employee)


def update_employee(
    db: Session,
    employee_id: uuid.UUID,
    *,
    full_name: str,
    specialty: str,
    phone: str | None = None,
    birth_date: date | None = None,
    car_plates: str | None = None,
    department_id: uuid.UUID | None,
    workshop_id: uuid.UUID | None,
) -> tuple[Employee, str | None, str | None] | None:
    employee = db.get(Employee, employee_id)
    if employee is None:
        return None
    employee.full_name = full_name.strip()
    employee.specialty = specialty
    employee.phone = phone.strip() if phone else None
    employee.birth_date = birth_date
    employee.car_plates = car_plates.strip() if car_plates and car_plates.strip() else None
    employee.department_id = department_id
    employee.workshop_id = workshop_id
    db.commit()
    db.refresh(employee)
    return _employee_with_names(db, employee)


def delete_employee(db: Session, employee_id: uuid.UUID) -> bool:
    employee = db.get(Employee, employee_id)
    if employee is None:
        return False
    db.delete(employee)
    db.commit()
    return True


# ---- Права доступа (видимость вкладок по роли) -------------------------


def list_role_tab_visibility(db: Session) -> list[RoleTabVisibility]:
    return list(db.scalars(select(RoleTabVisibility).order_by(RoleTabVisibility.role)))


def create_role_tab_visibility(
    db: Session,
    *,
    role: str,
    visible_tabs: list[str],
    all_departments: bool = False,
    cash_correction: bool = False,
    request_disqualify_unchecked: bool = False,
    manual_payments: bool = False,
    task_board_employee_filter: bool = False,
    video_jobs_manage: bool = False,
    cash_view: bool = True,
    planner_any_status_orders: bool = False,
    bonus_calc: bool = False,
    bonus_calc_manager: bool = False,
    bonus_calc_insurance: bool = False,
    bonus_calc_receptionist: bool = False,
    video_archive: bool = False,
) -> RoleTabVisibility:
    row = RoleTabVisibility(
        role=role,
        visible_tabs=visible_tabs,
        all_departments=all_departments,
        cash_correction=cash_correction,
        request_disqualify_unchecked=request_disqualify_unchecked,
        manual_payments=manual_payments,
        task_board_employee_filter=task_board_employee_filter,
        video_jobs_manage=video_jobs_manage,
        cash_view=cash_view,
        planner_any_status_orders=planner_any_status_orders,
        bonus_calc=bonus_calc,
        bonus_calc_manager=bonus_calc_manager,
        bonus_calc_insurance=bonus_calc_insurance,
        bonus_calc_receptionist=bonus_calc_receptionist,
        video_archive=video_archive,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def update_role_tab_visibility(
    db: Session,
    row_id: uuid.UUID,
    *,
    role: str,
    visible_tabs: list[str],
    all_departments: bool = False,
    cash_correction: bool = False,
    request_disqualify_unchecked: bool = False,
    manual_payments: bool = False,
    task_board_employee_filter: bool = False,
    video_jobs_manage: bool = False,
    cash_view: bool = True,
    planner_any_status_orders: bool = False,
    bonus_calc: bool = False,
    bonus_calc_manager: bool = False,
    bonus_calc_insurance: bool = False,
    bonus_calc_receptionist: bool = False,
    video_archive: bool = False,
) -> RoleTabVisibility | None:
    row = db.get(RoleTabVisibility, row_id)
    if row is None:
        return None
    row.role = role
    row.visible_tabs = visible_tabs
    row.all_departments = all_departments
    row.cash_correction = cash_correction
    row.request_disqualify_unchecked = request_disqualify_unchecked
    row.manual_payments = manual_payments
    row.task_board_employee_filter = task_board_employee_filter
    row.video_jobs_manage = video_jobs_manage
    row.cash_view = cash_view
    row.planner_any_status_orders = planner_any_status_orders
    row.bonus_calc = bonus_calc
    row.bonus_calc_manager = bonus_calc_manager
    row.bonus_calc_insurance = bonus_calc_insurance
    row.bonus_calc_receptionist = bonus_calc_receptionist
    row.video_archive = video_archive
    db.commit()
    db.refresh(row)
    return row


def delete_role_tab_visibility(db: Session, row_id: uuid.UUID) -> bool:
    row = db.get(RoleTabVisibility, row_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def get_visible_tabs_for_role(db: Session, role: str) -> list[str]:
    """Baked into the session cookie at login (see endpoints/auth.py) so the
    Edge middleware can enforce it without a DB round trip - same reasoning
    as the cookie carrying `role` itself. A role with no configured row here
    is fail-open (sees every tab), not fail-closed - a missing/not-yet-
    configured row must never silently lock staff out."""
    row = db.scalar(select(RoleTabVisibility).where(RoleTabVisibility.role == role))
    return list(row.visible_tabs) if row is not None else list(NAV_TAB_KEYS)


# ---- Статусы слесарки ------------------------------------------------


def list_slesarka_statuses(db: Session) -> list[SlesarkaStatus]:
    return list(db.scalars(select(SlesarkaStatus).order_by(SlesarkaStatus.name)))


def create_slesarka_status(db: Session, *, name: str, color: str) -> SlesarkaStatus:
    status = SlesarkaStatus(name=name.strip(), color=color)
    db.add(status)
    db.commit()
    db.refresh(status)
    return status


def update_slesarka_status(
    db: Session, status_id: uuid.UUID, *, name: str, color: str
) -> SlesarkaStatus | None:
    status = db.get(SlesarkaStatus, status_id)
    if status is None:
        return None
    status.name = name.strip()
    status.color = color
    db.commit()
    db.refresh(status)
    return status


def delete_slesarka_status(db: Session, status_id: uuid.UUID) -> bool:
    status = db.get(SlesarkaStatus, status_id)
    if status is None:
        return False
    db.delete(status)
    db.commit()
    return True


# ---- Аудит-лог (read-only) ---------------------------------------------


def list_audit_log(
    db: Session,
    *,
    limit: int = 200,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
) -> list[ScheduleAuditLog]:
    """The change log, newest first; `entity_type`/`entity_id` narrow it to one
    record's history (the cash entry dialog's "История изменений")."""
    stmt = select(ScheduleAuditLog)
    if entity_type is not None:
        stmt = stmt.where(ScheduleAuditLog.entity_type == entity_type)
    if entity_id is not None:
        stmt = stmt.where(ScheduleAuditLog.entity_id == entity_id)
    stmt = stmt.order_by(ScheduleAuditLog.created_at.desc()).limit(limit)
    return list(db.scalars(stmt))
