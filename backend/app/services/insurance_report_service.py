"""Финансы -> Страховые: аналитический отчёт по страховым заказ-нарядам (product ask, 2026-12-24).

Перенос расчёта из программы «Свод по страховым ЗН» (CarServiceOrderAnalitics, Excel): отчёт
считается онлайн по данным ESP, без загрузки файлов. Что изменилось против программы:

- внешний ЗН - только по виду ремонта «Страховой» (в ESP он везде заполнен корректно);
- внутренний ЗН - по признаку is_internal в ESP, у автомобиля есть внешний ЗН;
- счета - work_order_invoices (повторные счета на ту же сумму считаются один раз);
- поступления - события оплат ЗН (work_order_payment_events), в т.ч. ручные;
- «Оплачено клиентом» и пустой «Комментарий» из файла не переносятся;
- период - все ЗН, что есть в ESP; листа «Содержание» нет (его заменяют подзакладки).

Листы: СВОД, три «Счета/Без счетов и поступлений», «Чистый убыток», «Минусовые машины»,
«Плюсовые машины», «Прибыльность» (блоки по месяцам поступления с цветом), «Ошибки».
Строки считаются так же, как в программе: см. комментарии у каждой части.
"""

from __future__ import annotations

import datetime
import io
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.work_order import WorkOrder
from app.models.work_order_invoice import WorkOrderInvoice
from app.models.work_order_line import WorkOrderLaborLine, WorkOrderPartLine
from app.models.work_order_payment_event import WorkOrderPaymentEvent

MSK = ZoneInfo("Europe/Moscow")
REPAIR_TYPE_INSURANCE = "СТРАХОВОЙ"
STATUS_CLOSED = "ЗАКРЫТ"
STATUS_COMPLETED = "ВЫПОЛНЕН"
STATUS_REFUSED = "ОТКАЗ"
STATUS_REQUEST = "ЗАЯВКА"

# «Направление» - страховой случай по автомобилю (1, 2, 3 ...). Один автомобиль может приходить
# по нескольким независимым делам: новое направление начинается, когда очередной внешний ЗН
# открыт позже окончания предыдущего (закрытие ЗН или последнее поступление по нему) более чем
# на DIRECTION_GAP_DAYS дней. Внутренний ЗН относится к направлению, в котором он открыт; если
# он открыт между направлениями, но не позже чем за DIRECTION_INTERNAL_LEAD_DAYS дней до
# начала следующего, то к следующему (внутренние работы обычно открывают раньше внешнего ЗН).
DIRECTION_GAP_DAYS = 30
DIRECTION_INTERNAL_LEAD_DAYS = 30

MONTHS_RU = {
    1: "Январь",
    2: "Февраль",
    3: "Март",
    4: "Апрель",
    5: "Май",
    6: "Июнь",
    7: "Июль",
    8: "Август",
    9: "Сентябрь",
    10: "Октябрь",
    11: "Ноябрь",
    12: "Декабрь",
}

CACHE_SECONDS = 120

# --- листы -----------------------------------------------------------------------------------

SHEET_SVOD = "svod"
SHEET_INVOICED_NOT_PAID = "invoiced_not_paid"
SHEET_NO_INVOICE_NO_PAY_1 = "no_invoice_no_pay_1"
SHEET_NO_INVOICE_NO_PAY_ALL = "no_invoice_no_pay_all"
SHEET_PURE_LOSS = "pure_loss"
SHEET_MINUS_CARS = "minus_cars"
SHEET_PLUS_CARS = "plus_cars"
SHEET_PROFITABILITY = "profitability"
SHEET_ERRORS = "errors"

SHEET_TITLES = {
    SHEET_SVOD: "Заказ-наряды СВОД",
    SHEET_INVOICED_NOT_PAID: "Счет без пост (1 Зак или Вып)",
    SHEET_NO_INVOICE_NO_PAY_1: "Без счет и пост (1 Зак или Вып)",
    SHEET_NO_INVOICE_NO_PAY_ALL: "Без счет и пост (Зак или Вып)",
    SHEET_PURE_LOSS: "Чистый убыток",
    SHEET_MINUS_CARS: "Минусовые машины",
    SHEET_PLUS_CARS: "Плюсовые машины",
    SHEET_PROFITABILITY: "Прибыльность",
    SHEET_ERRORS: "Ошибки",
}
SHEET_DESCRIPTIONS = {
    SHEET_SVOD: "Полный список внешних и внутренних заказ-нарядов по всем страховым автомобилям: "
    "даты, статусы, суммы, счета и поступления. Недоплата и Воздух посчитаны по автомобилю и "
    "показаны в первой строке его блока.",
    SHEET_INVOICED_NOT_PAID: "Внешние заказ-наряды со счётом, но без поступления - по автомобилям, "
    "где хотя бы один внутренний ЗН в статусе Закрыт или Выполнен.",
    SHEET_NO_INVOICE_NO_PAY_1: "Внешние заказ-наряды без счёта и без поступления - по автомобилям, "
    "где хотя бы один внутренний ЗН в статусе Закрыт или Выполнен.",
    SHEET_NO_INVOICE_NO_PAY_ALL: "Внешние заказ-наряды без счёта и без поступления - по "
    "автомобилям, "
    "где все внутренние ЗН имеют статус Закрыт и/или Выполнен.",
    SHEET_PURE_LOSS: "Автомобили, где все внешние ЗН в статусе Отказ, но есть внутренние работы с "
    "положительной суммой - чистый убыток по внутренним затратам.",
    SHEET_MINUS_CARS: "Автомобили с фактическими поступлениями, у которых сумма внутренних затрат "
    "(Воздух) больше суммы поступлений.",
    SHEET_PLUS_CARS: "Автомобили с фактическими поступлениями, у которых сумма поступлений больше "
    "суммы внутренних затрат (Воздух).",
    SHEET_PROFITABILITY: "Финансовый результат по автомобилям в разрезе месяцев поступления: "
    "накопленные поступления, прибыль/убыток и бонусный фонд с историческим определением "
    "зелёных/красных периодов.",
    SHEET_ERRORS: "Автоматически найденные ошибки в данных по заказ-нарядам: какой автомобиль/ЗН "
    "и в чём причина ошибки.",
}

SVOD_HEADERS = [
    "Комментарий",
    "VIN",
    "Автомобиль",
    "Страховая",
    "Заказ-наряд",
    "Дата заказ-наряда",
    "Дата внутреннего заказ-наряда",
    "Дата закрытия заказ-наряда",
    "Месяц внешнего ЗН",
    "Год внешнего ЗН",
    "Год закрытия внутреннего ЗН",
    "Месяц закрытия внутреннего ЗН",
    "Год внутреннего ЗН",
    "Месяц внутреннего ЗН",
    "Статус внешнего ЗН",
    "Статус внутреннего ЗН",
    "Тип заказ-наряда",
    "Плательщик",
    "Организация",
    "Сумма работ по зн",
    "Сумма запчастей по зн",
    "Общая сумма по зн",
    "Работы (опл клиентом)",
    "Детали (опл клиентом)",
    "Франшиза",
    "Дата счета",
    "Номер счета",
    "Сумма счета",
    "Дата поступления",
    "Поступление",
    "Недоплата",
    "Воздух",
    "Направление",
]
# Эти столбцы файловой программы в ESP не нужны: «Комментарий» всегда был пустым, «Оплачено
# клиентом» в ESP нет (оплаты клиента - обычные платежи ЗН).
SVOD_DROP_COLUMNS = {0, 22, 23, 24}
SVOD_FORMATS = {
    "Дата заказ-наряда": "date",
    "Дата внутреннего заказ-наряда": "date",
    "Дата закрытия заказ-наряда": "date",
    "Год внешнего ЗН": "int",
    "Год закрытия внутреннего ЗН": "int",
    "Год внутреннего ЗН": "int",
    "Сумма работ по зн": "number",
    "Сумма запчастей по зн": "number",
    "Общая сумма по зн": "number",
    "Сумма счета": "number",
    "Поступление": "number",
    "Недоплата": "number",
    "Воздух": "number",
    "Направление": "int",
}

I_CAR = 2
I_ORDER_NUMBER = 4
I_ORDER_DATE = 5
I_INT_DATE = 6
I_CLOSED_DATE = 7
I_MONTH_EXTERNAL = 8
I_YEAR_EXTERNAL = 9
I_STATUS_EXTERNAL = 14
I_STATUS_INTERNAL = 15
I_TYPE = 16
I_WORKS = 19
I_PARTS = 20
I_TOTAL = 21
I_INVOICE_DATES = 25
I_INVOICE_SUM = 27
I_RECEIPT = 29
I_NEDOPLATA = 30
I_VOZDUH = 31
I_DIRECTION = 32

EXTRA_BASE_HEADERS = [
    "Автомобиль",
    "Год внешнего ЗН",
    "Месяц внешнего ЗН",
    "Дата заказ-наряда",
    "Номер заказ-наряда",
    "Статус заказ-наряда",
    "Тип заказ-наряда",
    "Сумма деталей",
    "Сумма работ",
    "Общая сумма",
    "Направление",
]
EXTRA_BASE_FORMATS = {
    "Дата заказ-наряда": "date",
    "Год внешнего ЗН": "int",
    "Направление": "int",
    "Сумма деталей": "number",
    "Сумма работ": "number",
    "Общая сумма": "number",
}
DETAIL_HEADERS = [
    "Автомобиль",
    "Внешний заказ-наряд",
    "Месяц",
    "Год",
    "Статус",
    "Общая сумма по заказ-наряду",
    "Дата счета",
    "Номер счета",
    "Сумма счета",
    "Направление",
]
DETAIL_FORMATS = {
    "Год": "int",
    "Направление": "int",
    "Общая сумма по заказ-наряду": "number",
    "Сумма счета": "number",
}
PROFITABILITY_HEADERS = [
    "Год",
    "Месяц",
    "Дата поступления",
    "Автомобиль",
    "Тип заказ наряда",
    "Номер заказ наряда",
    "Дата заказ наряда",
    "Дата закрытия заказ-наряда",
    "Статус заказ наряда",
    "Сумма заказ наряда",
    "Дата счета",
    "Сумма счета",
    "Сумма внешнего заказ наряда",
    "Сумма внутренних заказ наряда",
    "Сумма поступления",
    "Прибыль/Убыток",
    "Бонусный фонд",
    "Направление",
]
PROFITABILITY_FORMATS = {
    "Год": "int",
    "Направление": "int",
    "Дата поступления": "date",
    "Дата заказ наряда": "date",
    "Дата закрытия заказ-наряда": "date",
    "Сумма заказ наряда": "money",
    "Сумма счета": "money",
    "Сумма внешнего заказ наряда": "money",
    "Сумма внутренних заказ наряда": "money",
    "Сумма поступления": "money",
    "Прибыль/Убыток": "money",
    "Бонусный фонд": "money",
}
ERROR_HEADERS = [
    "Автомобиль",
    "Заказ-наряд",
    "Тип заказ-наряда",
    "Статус заказ-наряда",
    "Дата заказ-наряда",
    "Сумма заказ-наряда",
    "Сумма поступления",
    "Причина ошибки",
]
ERROR_FORMATS = {
    "Дата заказ-наряда": "date",
    "Сумма заказ-наряда": "number",
    "Сумма поступления": "number",
}
ERROR_NO_INTERNAL = "Внешний заказ-наряд без внутренних"


# --- мелкие утилиты --------------------------------------------------------------------------


def _norm_header(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).lower()


def _norm_num(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "").strip().upper())


def _month_ru(d: datetime.date | None) -> str | None:
    return MONTHS_RU.get(d.month) if d else None


def _fmt_date(d: datetime.date | None) -> str | None:
    return d.strftime("%d.%m.%Y") if d else None


def _parse_date(text: str) -> datetime.date | None:
    try:
        return datetime.datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except (ValueError, AttributeError):
        return None


def _local_date(moment: datetime.datetime | None) -> datetime.date | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        return moment.date()
    return moment.astimezone(MSK).date()


def _extract_vin(text: str | None) -> str:
    if not text:
        return ""
    for token in re.split(r"[^A-Za-z0-9]+", str(text).upper()):
        if (
            len(token) == 17
            and re.fullmatch(r"[A-Z0-9]+", token)
            and not any(c in token for c in "IOQ")
        ):
            return token
    return ""


@dataclass
class OrderRow:
    number: str
    date: datetime.date | None
    date_closed: datetime.date | None
    status: str
    payer: str
    org: str
    car: str
    vin: str
    car_key: str
    total: float
    parts: float
    works: float
    repair_type: str
    is_external: bool
    is_internal: bool


# --- загрузка из ESP -------------------------------------------------------------------------


def load_orders(db: Session) -> list[OrderRow]:
    """Внешние ЗН (вид ремонта «Страховой») и кандидаты во внутренние (признак is_internal)."""
    orders = db.scalars(
        select(WorkOrder).where(
            WorkOrder.doc_type == "work_order",
            or_(func.upper(WorkOrder.repair_type) == REPAIR_TYPE_INSURANCE, WorkOrder.is_internal),
        )
    ).all()
    ids = [o.id for o in orders]
    works = dict(
        db.execute(
            select(
                WorkOrderLaborLine.work_order_id,
                func.sum(func.coalesce(WorkOrderLaborLine.total_amount, WorkOrderLaborLine.amount)),
            )
            .where(WorkOrderLaborLine.work_order_id.in_(ids))
            .group_by(WorkOrderLaborLine.work_order_id)
        ).all()
    )
    parts = dict(
        db.execute(
            select(
                WorkOrderPartLine.work_order_id,
                func.sum(func.coalesce(WorkOrderPartLine.total_amount, WorkOrderPartLine.amount)),
            )
            .where(WorkOrderPartLine.work_order_id.in_(ids))
            .group_by(WorkOrderPartLine.work_order_id)
        ).all()
    )
    rows = []
    for o in orders:
        car = (o.vehicle_description or "").strip()
        vin = o.vin or _extract_vin(car)
        rows.append(
            OrderRow(
                number=o.external_number,
                date=_local_date(o.document_date),
                date_closed=_local_date(o.closed_date),
                status=(o.status or "").strip(),
                payer=(o.payer_name or "").strip(),
                org=(o.organization or "").strip(),
                car=car,
                vin=vin,
                car_key=vin if vin else _norm_header(car),
                total=float(o.amount or 0),
                parts=float(parts.get(o.id) or 0),
                works=float(works.get(o.id) or 0),
                repair_type=(o.repair_type or "").strip(),
                is_external=(o.repair_type or "").strip().upper() == REPAIR_TYPE_INSURANCE,
                is_internal=bool(o.is_internal),
            )
        )
    return rows


def load_invoices(db: Session) -> dict[str, dict]:
    """{номер ЗН: {dates, nums, sum}}. Повторный счёт на ту же сумму - один раз."""
    data: dict[str, dict] = {}
    seen: dict[str, set] = defaultdict(set)
    query = (
        select(
            WorkOrder.external_number,
            WorkOrderInvoice.document_date,
            WorkOrderInvoice.external_number,
            WorkOrderInvoice.amount,
        )
        .join(WorkOrder, WorkOrder.id == WorkOrderInvoice.work_order_id)
        .order_by(WorkOrderInvoice.document_date)
    )
    for number, doc_date, invoice_number, amount in db.execute(query):
        key = _norm_num(number)
        amount_f = float(amount or 0)
        entry = data.setdefault(key, {"dates": [], "nums": [], "sum": 0.0})
        if amount_f in seen[key]:
            continue
        seen[key].add(amount_f)
        d = _fmt_date(_local_date(doc_date))
        if d and d not in entry["dates"]:
            entry["dates"].append(d)
        if invoice_number and invoice_number not in entry["nums"]:
            entry["nums"].append(invoice_number)
        entry["sum"] += amount_f
    return data


def load_receipts(db: Session) -> dict[str, dict]:
    """{номер ЗН: {dates, sum, items[(дата, сумма)]}}: платежи ЗН (настоящие и ручные)."""
    data: dict[str, dict] = {}
    query = (
        select(
            WorkOrder.external_number, WorkOrderPaymentEvent.paid_at, WorkOrderPaymentEvent.amount
        )
        .join(WorkOrder, WorkOrder.id == WorkOrderPaymentEvent.work_order_id)
        .where(WorkOrderPaymentEvent.is_fictitious.is_(False))
        .order_by(WorkOrderPaymentEvent.paid_at)
    )
    for number, paid_at, amount in db.execute(query):
        key = _norm_num(number)
        entry = data.setdefault(key, {"dates": [], "sum": 0.0, "items": []})
        item_date = _local_date(paid_at)
        item_sum = float(amount or 0)
        d = _fmt_date(item_date)
        if d and d not in entry["dates"]:
            entry["dates"].append(d)
        entry["sum"] += item_sum
        if item_date is not None:
            entry["items"].append((item_date, item_sum))
    return data


# --- направления -----------------------------------------------------------------------------


def _order_end(row: OrderRow, receipts: dict) -> datetime.date | None:
    """Когда внешний ЗН «закончился»: позже из даты закрытия и даты последнего поступления.
    None - ещё не закончен (нет ни закрытия, ни поступлений)."""
    dates = [d for d in (row.date_closed,) if d]
    dates += [d for d, _ in receipts.get(_norm_num(row.number), {}).get("items", []) if d]
    return max(dates) if dates else None


def assign_directions(ext_list: list, int_list: list, receipts: dict) -> dict:
    """Раскладывает внешние и внутренние ЗН одного автомобиля по направлениям (1, 2, 3 ...).
    Возвращает {id(строки): номер направления}."""
    refused = (_norm_header(STATUS_REFUSED), _norm_header(STATUS_REQUEST))
    far = datetime.date.max
    gap = datetime.timedelta(days=DIRECTION_GAP_DAYS)
    lead = datetime.timedelta(days=DIRECTION_INTERNAL_LEAD_DAYS)

    ordered = sorted(ext_list, key=lambda r: r.date or datetime.date.max)
    spans: list[list] = []  # направление: [начало, конец] (конец far - пока есть незаконченный ЗН)
    result: dict = {}
    for r in ordered:
        if _norm_header(r.status) in refused:
            continue
        start = r.date or datetime.date.min
        end = _order_end(r, receipts) or far
        if spans and spans[-1][1] != far and start > spans[-1][1] + gap:
            spans.append([start, end])
        elif spans:
            spans[-1][1] = far if far in (spans[-1][1], end) else max(spans[-1][1], end)
        else:
            spans.append([start, end])
        result[id(r)] = len(spans)

    if not spans:
        spans.append([datetime.date.min, far])

    for r in ordered:  # «Отказ»/«Заявка» не открывают направление, а примыкают к ближайшему
        if id(r) in result:
            continue
        d = r.date or datetime.date.min
        n = 1
        for i, (start, _) in enumerate(spans, 1):
            if start <= d:
                n = i
        result[id(r)] = n

    for r in int_list:
        d = r.date
        if d is None:
            result[id(r)] = len(spans)
            continue
        prev = max((i for i, (start, _) in enumerate(spans, 1) if start <= d), default=None)
        nxt = min((i for i, (start, _) in enumerate(spans, 1) if start > d), default=None)
        if (
            nxt is not None
            and spans[nxt - 1][0] - d <= lead
            and (prev is None or d > spans[prev - 1][1])
        ):
            result[id(r)] = nxt
        else:
            result[id(r)] = prev or nxt or 1
    return result


# --- расчёт листов ---------------------------------------------------------------------------


def _extra_base_row(svod_row: list) -> list:
    status = svod_row[I_STATUS_EXTERNAL]
    if status is None:
        status = svod_row[I_STATUS_INTERNAL]
    return [
        svod_row[I_CAR],
        svod_row[9],
        svod_row[I_MONTH_EXTERNAL],
        svod_row[I_ORDER_DATE],
        svod_row[I_ORDER_NUMBER],
        status,
        svod_row[I_TYPE],
        svod_row[I_PARTS],
        svod_row[I_WORKS],
        svod_row[I_TOTAL],
        svod_row[I_DIRECTION],
    ]


def build_report(orders: list[OrderRow], invoices: dict, receipts: dict) -> dict:
    external_rows = [r for r in orders if r.is_external]
    insurance_keys = {r.car_key for r in external_rows}
    internal_rows = [
        r for r in orders if not r.is_external and r.is_internal and r.car_key in insurance_keys
    ]

    by_car: dict = defaultdict(lambda: {"external": [], "internal": []})
    for r in external_rows:
        by_car[r.car_key]["external"].append(r)
    for r in internal_rows:
        by_car[r.car_key]["internal"].append(r)

    # Один автомобиль может иметь несколько независимых дел (направлений): считаем и показываем
    # каждое отдельно (см. assign_directions).
    cars: dict = defaultdict(lambda: {"external": [], "internal": []})
    for car_key, g in by_car.items():
        direction = assign_directions(g["external"], g["internal"], receipts)
        for r in g["external"]:
            cars[(car_key, direction[id(r)])]["external"].append(r)
        for r in g["internal"]:
            cars[(car_key, direction[id(r)])]["internal"].append(r)
    cars = {k: v for k, v in cars.items() if v["external"]}

    car_keys_sorted = sorted(
        cars.keys(),
        key=lambda k: (min((e.date or datetime.date.max) for e in cars[k]["external"]), k),
    )

    svod_rows: list = []
    invoiced_not_paid: list = []
    no_inv_no_pay_1: list = []
    no_inv_no_pay_all: list = []
    pure_loss: list = []
    minus_cars: list = []
    plus_cars: list = []
    error_rows: list = []
    refused = _norm_header(STATUS_REFUSED)
    request = _norm_header(STATUS_REQUEST)
    closed_or_done = (_norm_header(STATUS_CLOSED), _norm_header(STATUS_COMPLETED))

    for key in car_keys_sorted:
        direction_no = key[1]
        g = cars[key]
        ext_list = sorted(g["external"], key=lambda r: r.date or datetime.date.max)
        int_list = sorted(g["internal"], key=lambda r: r.date or datetime.date.max)
        first_ext_date = ext_list[0].date if ext_list else None

        total_invoice = sum(invoices.get(_norm_num(r.number), {}).get("sum", 0.0) for r in ext_list)
        total_receipt = sum(receipts.get(_norm_num(r.number), {}).get("sum", 0.0) for r in ext_list)
        nedoplata = total_invoice - total_receipt

        vozduh_ext = sum(r.total for r in ext_list if _norm_header(r.status) != refused)
        vozduh_int = sum(r.total for r in int_list if _norm_header(r.status) != refused)
        vozduh = vozduh_ext - vozduh_int

        car_rows: list = []
        for r in ext_list:
            key_n = _norm_num(r.number)
            inv = invoices.get(key_n, {})
            rec = receipts.get(key_n, {})
            car_rows.append(
                [
                    None,
                    r.vin,
                    r.car,
                    r.payer,
                    r.number,
                    r.date,
                    None,
                    r.date_closed,
                    _month_ru(r.date),
                    r.date.year if r.date else None,
                    r.date_closed.year if r.date_closed else None,
                    _month_ru(r.date_closed),
                    None,
                    None,
                    r.status,
                    None,
                    "Внешний",
                    r.payer,
                    r.org,
                    r.works,
                    r.parts,
                    r.total,
                    None,
                    None,
                    None,
                    ", ".join(inv.get("dates", [])) or None,
                    ", ".join(inv.get("nums", [])) or None,
                    inv.get("sum"),
                    ", ".join(rec.get("dates", [])) or None,
                    rec.get("sum"),
                    None,
                    None,
                    direction_no,
                ]
            )
        for r in int_list:
            car_rows.append(
                [
                    None,
                    r.vin,
                    r.car,
                    None,
                    r.number,
                    first_ext_date,
                    r.date,
                    r.date_closed,
                    _month_ru(first_ext_date),
                    first_ext_date.year if first_ext_date else None,
                    r.date_closed.year if r.date_closed else None,
                    _month_ru(r.date_closed),
                    r.date.year if r.date else None,
                    _month_ru(r.date),
                    None,
                    r.status,
                    "Внутренний",
                    r.payer,
                    r.org,
                    r.works,
                    r.parts,
                    r.total,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    direction_no,
                ]
            )

        if car_rows:
            car_rows[0][I_NEDOPLATA] = round(nedoplata, 2)
            car_rows[0][I_VOZDUH] = round(vozduh, 2)
        svod_rows.extend(car_rows)

        # «Чистый убыток» / «Минусовые» / «Плюсовые»: из car_rows, без повторного анализа.
        all_external_refused = all(_norm_header(r.status) == refused for r in ext_list)
        has_positive_internal = any(r.total > 0 for r in int_list)
        if int_list and has_positive_internal and all_external_refused:
            loss_rows = [_extra_base_row(row) + [None] for row in car_rows]
            loss_rows[0][-1] = round(vozduh_int, 2)
            pure_loss.extend(loss_rows)

        if total_receipt > 0:
            if vozduh_int > total_receipt:
                rows = [_extra_base_row(row) + [None, None] for row in car_rows]
                rows[0][-2] = round(total_receipt, 2)
                rows[0][-1] = round(total_receipt - vozduh_int, 2)
                minus_cars.extend(rows)
            elif vozduh_int < total_receipt:
                rows = [_extra_base_row(row) + [None, None] for row in car_rows]
                rows[0][-2] = round(total_receipt, 2)
                rows[0][-1] = round(total_receipt - vozduh_int, 2)
                plus_cars.extend(rows)

        if not int_list:
            # Внешний ЗН не в статусе «Отказ»/«Заявка», у автомобиля нет ни одного внутреннего ЗН:
            # ошибка данных (страховой случай без внутренних работ).
            for r, row in zip(ext_list, car_rows, strict=True):
                if _norm_header(r.status) in (refused, request):
                    continue
                error_rows.append(
                    [
                        r.car,
                        r.number,
                        "Внешний",
                        r.status,
                        r.date,
                        r.total,
                        row[I_RECEIPT],
                        ERROR_NO_INTERNAL,
                    ]
                )
            continue

        has_closed_or_completed = any(_norm_header(r.status) in closed_or_done for r in int_list)
        all_closed_or_completed = all(_norm_header(r.status) in closed_or_done for r in int_list)

        def detail_row(r: OrderRow, direction_no: int = direction_no) -> list:
            inv = invoices.get(_norm_num(r.number), {})
            return [
                r.car,
                r.number,
                _month_ru(r.date),
                r.date.year if r.date else None,
                r.status,
                r.total,
                ", ".join(inv.get("dates", [])) or None,
                ", ".join(inv.get("nums", [])) or None,
                inv.get("sum"),
                direction_no,
            ]

        if has_closed_or_completed:
            for r in ext_list:
                key_n = _norm_num(r.number)
                inv_sum = invoices.get(key_n, {}).get("sum", 0.0)
                rec_sum = receipts.get(key_n, {}).get("sum", 0.0)
                has_invoice = inv_sum > 0
                has_receipt = rec_sum > 0
                if has_invoice and not has_receipt:
                    invoiced_not_paid.append(detail_row(r))
                if not has_invoice and not has_receipt and _norm_header(r.status) != refused:
                    no_inv_no_pay_1.append(detail_row(r))

        if all_closed_or_completed:
            for r in ext_list:
                if _norm_header(r.status) == refused:
                    continue
                key_n = _norm_num(r.number)
                if (
                    invoices.get(key_n, {}).get("sum", 0.0) <= 0
                    and receipts.get(key_n, {}).get("sum", 0.0) <= 0
                ):
                    no_inv_no_pay_all.append(detail_row(r))

    profitability = build_profitability(svod_rows, receipts)
    return {
        SHEET_SVOD: svod_rows,
        SHEET_INVOICED_NOT_PAID: invoiced_not_paid,
        SHEET_NO_INVOICE_NO_PAY_1: no_inv_no_pay_1,
        SHEET_NO_INVOICE_NO_PAY_ALL: no_inv_no_pay_all,
        SHEET_PURE_LOSS: pure_loss,
        SHEET_MINUS_CARS: minus_cars,
        SHEET_PLUS_CARS: plus_cars,
        SHEET_PROFITABILITY: profitability,
        SHEET_ERRORS: error_rows,
    }


def _last_day_of_month(year: int, month: int) -> datetime.date:
    if month == 12:
        return datetime.date(year, 12, 31)
    return datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)


def _internal_completed_for_month(status, date_closed, end_date) -> bool:
    """Историческая проверка «завершённости» внутреннего ЗН на конец месяца (лист «Прибыльность»):
    «Отказ» - завершён всегда; «Закрыт» - если дата закрытия не позже конца месяца; любой другой
    статус (включая «Выполнен») делает блок красным."""
    norm = _norm_header(status)
    if norm == _norm_header(STATUS_REFUSED):
        return True
    if norm == _norm_header(STATUS_CLOSED):
        return date_closed is not None and date_closed <= end_date
    return False


def build_profitability(svod_rows: list, receipts: dict) -> list:
    """Блоки для листа «Прибыльность»: один блок на пару (автомобиль/направление, месяц
    поступления) плюс блоки закрытия внутренних ЗН и «поздних» внутренних ЗН (красный/синий).
    Строится только из готовых строк СВОД и поступлений по месяцам."""
    car_groups: dict = {}
    for row in svod_rows:
        key = (row[1] if row[1] else _norm_header(row[2]), row[I_DIRECTION])
        car_groups.setdefault(key, []).append(row)

    all_blocks: list = []
    refused = _norm_header(STATUS_REFUSED)

    for key, rows in car_groups.items():
        # Отказные внешние ЗН на листе «Прибыльность» не выводятся и не учитываются (ни суммы, ни
        # поступления, ни счета): ценности не представляют (25.12.2026).
        ext_rows = [
            r
            for r in rows
            if r[I_TYPE] == "Внешний" and _norm_header(r[I_STATUS_EXTERNAL]) != refused
        ]
        int_rows = [r for r in rows if r[I_TYPE] == "Внутренний"]
        if not ext_rows:
            continue

        # Поступления по месяцам - по отдельным платежам, а не по агрегату СВОД: деньги по
        # одному ЗН могли приходить в разные месяцы.
        receipts_by_month: dict = {}
        for r in ext_rows:
            entry = receipts.get(_norm_num(r[I_ORDER_NUMBER]))
            if not entry:
                continue
            for item_date, item_sum in entry.get("items", []):
                if not item_sum:
                    continue
                bucket = receipts_by_month.setdefault(
                    (item_date.year, item_date.month), {"sum": 0.0, "dates": []}
                )
                bucket["sum"] += item_sum
                bucket["dates"].append(item_date)

        if not receipts_by_month:
            continue

        invoice_date_set = set()
        for r in ext_rows:
            if r[I_INVOICE_DATES]:
                for part in str(r[I_INVOICE_DATES]).split(","):
                    part = part.strip()
                    if part:
                        invoice_date_set.add(part)
        invoice_dates_str = (
            ", ".join(sorted(invoice_date_set, key=lambda s: _parse_date(s) or datetime.date.max))
            or None
        )
        invoice_sums = [r[I_INVOICE_SUM] for r in ext_rows if r[I_INVOICE_SUM]]
        invoice_sum_total = round(sum(invoice_sums), 2) if invoice_sums else None

        ext_sorted = sorted(ext_rows, key=lambda r: r[I_ORDER_DATE] or datetime.date.max)
        int_sorted = sorted(int_rows, key=lambda r: r[I_INT_DATE] or datetime.date.max)
        first_month = min(receipts_by_month.keys())

        # Внутренние ЗН, открытые позже первого поступления по автомобилю («поздние»): не попадают
        # в блоки раньше месяца своего открытия. «Отказ» исключён - он всегда благополучный.
        late_open_month: dict = {}
        for r in int_sorted:
            if r[I_INT_DATE] is None or _norm_header(r[I_STATUS_INTERNAL]) == refused:
                continue
            om = (r[I_INT_DATE].year, r[I_INT_DATE].month)
            if om > first_month:
                late_open_month[id(r)] = om

        # Месяцы закрытия «поздних» ЗН (синие блоки): входят в диапазон месяцев и в общую цепочку.
        blue_close_months = {
            (r[I_CLOSED_DATE].year, r[I_CLOSED_DATE].month)
            for r in int_sorted
            if id(r) in late_open_month
            and r[I_CLOSED_DATE] is not None
            and _norm_header(r[I_STATUS_INTERNAL]) != refused
        }

        def order_rows_for(
            year, month, ext_sorted=ext_sorted, int_sorted=int_sorted, late=late_open_month
        ):
            cutoff = (year, month)
            visible_int = [r for r in int_sorted if id(r) not in late or late[id(r)] <= cutoff]
            return ext_sorted + visible_int

        def block_totals(year, month, order_rows_for=order_rows_for):
            rows_ = order_rows_for(year, month)
            ext_sum = round(
                sum(
                    r[I_TOTAL]
                    for r in rows_
                    if r[I_TYPE] == "Внешний" and _norm_header(r[I_STATUS_EXTERNAL]) != refused
                ),
                2,
            )
            int_sum = round(
                sum(
                    r[I_TOTAL]
                    for r in rows_
                    if r[I_TYPE] == "Внутренний" and _norm_header(r[I_STATUS_INTERNAL]) != refused
                ),
                2,
            )
            return ext_sum, int_sum

        def build_block_rows(
            year,
            month,
            receipt_date,
            cumulative_receipts,
            block_ext_total,
            block_int_total,
            profit_loss,
            bonus_fund,
            order_rows_for=order_rows_for,
            invoice_dates_str=invoice_dates_str,
            invoice_sum_total=invoice_sum_total,
            direction=key[1],
        ):
            out = []
            for i, r in enumerate(order_rows_for(year, month)):
                is_ext = r[I_TYPE] == "Внешний"
                order_date = r[I_ORDER_DATE] if is_ext else r[I_INT_DATE]
                status = r[I_STATUS_EXTERNAL] if is_ext else r[I_STATUS_INTERNAL]
                first = i == 0
                out.append(
                    [
                        year,
                        MONTHS_RU[month],
                        receipt_date,
                        r[I_CAR],
                        r[I_TYPE],
                        r[I_ORDER_NUMBER],
                        order_date,
                        r[I_CLOSED_DATE],
                        status,
                        r[I_TOTAL],
                        invoice_dates_str if first else None,
                        invoice_sum_total if first else None,
                        block_ext_total if first else None,
                        block_int_total if first else None,
                        round(cumulative_receipts, 2) if first else None,
                        profit_loss if first else None,
                        bonus_fund if first else None,
                        direction,
                    ]
                )
            return out

        def receipts_as_of(year, month, receipts_by_month=receipts_by_month):
            cutoff = (year, month)
            months_up_to = [ym for ym in receipts_by_month if ym <= cutoff]
            cumulative = sum(receipts_by_month[ym]["sum"] for ym in months_up_to)
            dates_up_to = [min(receipts_by_month[ym]["dates"]) for ym in months_up_to]
            return cumulative, (max(dates_up_to) if dates_up_to else None)

        last_receipt_month = max(receipts_by_month.keys())
        close_months = [
            (r[I_CLOSED_DATE].year, r[I_CLOSED_DATE].month)
            for r in int_sorted
            if r[I_CLOSED_DATE] is not None and id(r) not in late_open_month
        ]
        last_month = max([last_receipt_month] + close_months + list(blue_close_months))

        months_range = []
        y, m = first_month
        while (y, m) <= last_month:
            months_range.append((y, m))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)

        running_total = 0.0
        previous_green_profit_loss = None
        prev_color_green = None
        last_receipt_date = None

        for year, month in months_range:
            is_receipt_month = (year, month) in receipts_by_month
            if is_receipt_month:
                running_total += receipts_by_month[(year, month)]["sum"]
                last_receipt_date = min(receipts_by_month[(year, month)]["dates"])
            receipt_date = last_receipt_date
            end_date = _last_day_of_month(year, month)

            # Синий блок: в этом месяце закрылся «поздний» внутренний ЗН. Снимок = накопленные
            # поступления минус все внутренние ЗН, учтённые к концу месяца (поздние - только
            # закрытые к этому месяцу). Бонус = снимок минус уже выплаченный (положительный)
            # бонус прошлого периода. Блок входит в общую цепочку: следующие периоды вычитают
            # именно его снимок (правка 25.12.2026, Mazda М690ХХ790: окт -254 238,54, ноя 626 385).
            if (year, month) in blue_close_months:
                blue_ext_total, blue_int_visible = block_totals(year, month)
                still_open_late = sum(
                    r[I_TOTAL]
                    for r in int_sorted
                    if id(r) in late_open_month
                    and _norm_header(r[I_STATUS_INTERNAL]) != refused
                    and late_open_month[id(r)] <= (year, month)
                    and not (
                        r[I_CLOSED_DATE] is not None
                        and (r[I_CLOSED_DATE].year, r[I_CLOSED_DATE].month) <= (year, month)
                    )
                )
                blue_int_total = round(blue_int_visible - still_open_late, 2)
                blue_snapshot = round(running_total - blue_int_total, 2)
                blue_paid_before = max(previous_green_profit_loss or 0.0, 0.0)
                blue_bonus = round(blue_snapshot - blue_paid_before, 2)
                previous_green_profit_loss = blue_snapshot
                blue_rows = build_block_rows(
                    year,
                    month,
                    receipt_date,
                    running_total,
                    blue_ext_total,
                    blue_int_total,
                    blue_snapshot,
                    blue_bonus,
                )
                blue_sort_date = (
                    receipt_date if receipt_date is not None else datetime.date(year, month, 1)
                )
                all_blocks.append(
                    {
                        "sort_key": (year, month, blue_sort_date, key),
                        "rows": blue_rows,
                        "color": "blue",
                    }
                )

            relevant_int_rows = [
                r
                for r in int_sorted
                if id(r) not in late_open_month
                and (r[I_INT_DATE] is None or r[I_INT_DATE] <= end_date)
            ]
            block_is_green = all(
                _internal_completed_for_month(r[I_STATUS_INTERNAL], r[I_CLOSED_DATE], end_date)
                for r in relevant_int_rows
            )
            turned_green = prev_color_green is False and block_is_green
            prev_color_green = block_is_green

            if not is_receipt_month and not turned_green:
                continue

            block_ext_total, block_int_total = block_totals(year, month)
            profit_loss = round(running_total - block_int_total, 2)

            if block_is_green:
                if previous_green_profit_loss is None:
                    bonus_fund = profit_loss
                else:
                    # Вычитается только УЖЕ ВЫПЛАЧЕННЫЙ бонус: отрицательная прибыль прошлого
                    # периода (убыток, пока внутренний ЗН не покрыт) не выплачивалась, поэтому не
                    # вычитается (иначе «минус на минус» завышал бы бонус следующего месяца).
                    # Правка 24.12.2026; в Excel-программе было profit_loss - previous_profit_loss.
                    paid_before = max(previous_green_profit_loss, 0.0)
                    bonus_fund = round(profit_loss - paid_before, 2)
                previous_green_profit_loss = profit_loss
            else:
                bonus_fund = None

            block_rows = build_block_rows(
                year,
                month,
                receipt_date,
                running_total,
                block_ext_total,
                block_int_total,
                profit_loss,
                bonus_fund,
            )
            sort_date = receipt_date if receipt_date is not None else datetime.date(year, month, 1)
            all_blocks.append(
                {
                    "sort_key": (year, month, sort_date, key),
                    "rows": block_rows,
                    "color": "green" if block_is_green else "red",
                }
            )

        # Особые блоки «позднего» внутреннего ЗН: период открытия - красный (пока не закрыт, бонус
        # пустой). Синий блок периода закрытия строится в основном цикле выше (он входит в общую
        # цепочку бонуса). Открытие и закрытие в одном месяце - красный не нужен.
        for r in int_sorted:
            if id(r) not in late_open_month or _norm_header(r[I_STATUS_INTERNAL]) == refused:
                continue
            open_month = late_open_month[id(r)]
            close_month = (
                (r[I_CLOSED_DATE].year, r[I_CLOSED_DATE].month)
                if r[I_CLOSED_DATE] is not None
                else None
            )

            if close_month is None or close_month != open_month:
                oy, om = open_month
                cumulative, disp_date = receipts_as_of(oy, om)
                block_ext_total, block_int_total = block_totals(oy, om)
                profit_loss = round(cumulative - block_int_total, 2)
                block_rows = build_block_rows(
                    oy,
                    om,
                    disp_date,
                    cumulative,
                    block_ext_total,
                    block_int_total,
                    profit_loss,
                    None,
                )
                sort_date = disp_date if disp_date is not None else datetime.date(oy, om, 1)
                all_blocks.append(
                    {"sort_key": (oy, om, sort_date, key), "rows": block_rows, "color": "red"}
                )

    all_blocks.sort(key=lambda b: b["sort_key"])
    return all_blocks


# --- вывод -----------------------------------------------------------------------------------


def _jsonable(value):
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value


def _sheet(key: str, headers: list, formats: dict, rows: list, colors: list | None = None) -> dict:
    sheet = {
        "key": key,
        "title": SHEET_TITLES[key],
        "description": SHEET_DESCRIPTIONS[key],
        "headers": headers,
        "formats": [formats.get(h) for h in headers],
        "rows": [[_jsonable(v) for v in row] for row in rows],
    }
    if colors is not None:
        sheet["row_colors"] = colors
    return sheet


def build_sheets(db: Session) -> list[dict]:
    """Все листы отчёта в порядке подзакладок."""
    data = build_report(load_orders(db), load_invoices(db), load_receipts(db))

    keep = [i for i in range(len(SVOD_HEADERS)) if i not in SVOD_DROP_COLUMNS]
    svod_headers = [SVOD_HEADERS[i] for i in keep]
    svod_rows = [[row[i] for i in keep] for row in data[SHEET_SVOD]]

    blocks = data[SHEET_PROFITABILITY]
    profit_rows = [row for block in blocks for row in block["rows"]]
    profit_colors = [block["color"] for block in blocks for _ in block["rows"]]

    pure_loss_headers = [*EXTRA_BASE_HEADERS, "Чистый убыток"]
    minus_headers = [*EXTRA_BASE_HEADERS, "Поступления", "Минус"]
    plus_headers = [*EXTRA_BASE_HEADERS, "Поступления", "Плюс"]
    extra_money = {
        "Чистый убыток": "number",
        "Поступления": "number",
        "Минус": "number",
        "Плюс": "number",
    }
    extra_formats = {**EXTRA_BASE_FORMATS, **extra_money}

    return [
        _sheet(SHEET_SVOD, svod_headers, SVOD_FORMATS, svod_rows),
        _sheet(
            SHEET_INVOICED_NOT_PAID, DETAIL_HEADERS, DETAIL_FORMATS, data[SHEET_INVOICED_NOT_PAID]
        ),
        _sheet(
            SHEET_NO_INVOICE_NO_PAY_1,
            DETAIL_HEADERS,
            DETAIL_FORMATS,
            data[SHEET_NO_INVOICE_NO_PAY_1],
        ),
        _sheet(
            SHEET_NO_INVOICE_NO_PAY_ALL,
            DETAIL_HEADERS,
            DETAIL_FORMATS,
            data[SHEET_NO_INVOICE_NO_PAY_ALL],
        ),
        _sheet(SHEET_PURE_LOSS, pure_loss_headers, extra_formats, data[SHEET_PURE_LOSS]),
        _sheet(SHEET_MINUS_CARS, minus_headers, extra_formats, data[SHEET_MINUS_CARS]),
        _sheet(SHEET_PLUS_CARS, plus_headers, extra_formats, data[SHEET_PLUS_CARS]),
        _sheet(
            SHEET_PROFITABILITY,
            PROFITABILITY_HEADERS,
            PROFITABILITY_FORMATS,
            profit_rows,
            profit_colors,
        ),
        _sheet(SHEET_ERRORS, ERROR_HEADERS, ERROR_FORMATS, data[SHEET_ERRORS]),
    ]


# Колонки с номером заказ-наряда: на вкладке они становятся ссылками на карточку ЗН.
LINK_HEADERS = {"Заказ-наряд", "Внешний заказ-наряд", "Номер заказ-наряда", "Номер заказ наряда"}


def _order_ids(db: Session, sheets: list[dict]) -> dict[str, str]:
    """Номер ЗН -> id карточки для номеров из колонок LINK_HEADERS (при повторе - самый свежий)."""
    numbers: set[str] = set()
    for sheet in sheets:
        for col, header in enumerate(sheet["headers"]):
            if header in LINK_HEADERS:
                numbers.update(
                    row[col] for row in sheet["rows"] if isinstance(row[col], str) and row[col]
                )
    if not numbers:
        return {}
    rows = db.execute(
        select(WorkOrder.external_number, WorkOrder.id)
        .where(WorkOrder.external_number.in_(numbers))
        .order_by(WorkOrder.document_date)
    ).all()
    return {number: str(order_id) for number, order_id in rows}


_cache: dict = {"at": 0.0, "sheets": None}


def get_report(db: Session, *, fresh: bool = False) -> dict:
    """Отчёт онлайн: считается по данным ESP; результат кэшируется на CACHE_SECONDS."""
    now = time.monotonic()
    if fresh or _cache["sheets"] is None or now - _cache["at"] > CACHE_SECONDS:
        sheets = build_sheets(db)
        _cache.update(
            at=now,
            sheets=sheets,
            order_ids=_order_ids(db, sheets),
            built_at=datetime.datetime.now(datetime.UTC),
        )
    return {
        "built_at": _cache["built_at"].isoformat(),
        "sheets": _cache["sheets"],
        "order_ids": _cache["order_ids"],
    }


def export_xlsx(db: Session) -> bytes:
    """Тот же отчёт книгой Excel: по листу на подзакладку (даты - датами, суммы - числами)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    fills = {
        "green": PatternFill("solid", start_color="FFC6EFCE", end_color="FFC6EFCE"),
        "red": PatternFill("solid", start_color="FFFFC7CE", end_color="FFFFC7CE"),
        "blue": PatternFill("solid", start_color="FFBDD7EE", end_color="FFBDD7EE"),
    }
    number_formats = {"number": "#,##0.00", "money": "#,##0.00", "int": "0", "date": "DD.MM.YYYY"}
    wb = Workbook()
    wb.remove(wb.active)
    for sheet in get_report(db, fresh=True)["sheets"]:
        ws = wb.create_sheet(sheet["title"][:31])
        ws.append(sheet["headers"])
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        colors = sheet.get("row_colors")
        for index, row in enumerate(sheet["rows"]):
            out = []
            for value, fmt in zip(row, sheet["formats"], strict=True):
                if fmt == "date" and isinstance(value, str):
                    value = datetime.date.fromisoformat(value)
                out.append(value)
            ws.append(out)
            for col, fmt in enumerate(sheet["formats"], start=1):
                cell = ws.cell(row=index + 2, column=col)
                if fmt in number_formats:
                    cell.number_format = number_formats[fmt]
                if colors:
                    cell.fill = fills[colors[index]]
        for col, header in enumerate(sheet["headers"], start=1):
            ws.column_dimensions[get_column_letter(col)].width = max(
                12, min(40, len(str(header)) + 4)
            )
        ws.freeze_panes = "A2"
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
