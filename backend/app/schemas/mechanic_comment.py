import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class MechanicCommentCreate(BaseModel):
    plate: str = Field(min_length=1, max_length=20)
    text: str = Field(min_length=1, max_length=5000)


class MechanicCommentOut(BaseModel):
    id: uuid.UUID
    plate: str
    text: str
    author_name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class MechanicCommentSaved(MechanicCommentOut):
    # К чему привязан: пустое - не найдено (комментарий всё равно сохранён по номеру).
    work_order_number: str | None = None
    linked_work_order: bool
    linked_job: bool
    linked_stay: bool
