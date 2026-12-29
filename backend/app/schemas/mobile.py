import uuid

from pydantic import BaseModel


class MobileWorkOrder(BaseModel):
    work_order_id: uuid.UUID
    work_order_number: str
    plate: str  # номер из заказ-наряда


class MobilePlateResponse(BaseModel):
    # Прочитанный номер (None - на фото номер не найден); при ручном вводе - как введён.
    plate: str | None
    confidence: float = 1.0
    reliable: bool = True
    work_order: MobileWorkOrder | None = None
    method: str | None = None  # как прочитан номер: "ocr" (по рамке) или "detector"
    elapsed_ms: int | None = None  # время чтения номера на сервере
