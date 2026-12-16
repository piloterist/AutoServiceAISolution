import uuid
from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.models.plate_label import LABEL_DONE, LABEL_PENDING, LABEL_STATUSES


class PlateFrameOut(BaseModel):
    id: uuid.UUID
    event_id: uuid.UUID  # снимок: /api/bays/events/{event_id}/snapshot
    bay_name: str
    camera_code: str | None
    captured_at: datetime
    reason: str
    auto_box: list[float] | None
    auto_conf: float | None
    label_box: list[float] | None
    status: str
    labeled_by: str | None
    labeled_at: datetime | None

    model_config = {"from_attributes": True}


class PlateFramesResponse(BaseModel):
    frames: list[PlateFrameOut]
    pending: int
    labeled: int
    no_plate: int
    skipped: int


class PlateFrameWrite(BaseModel):
    status: str
    # Рамка номера в долях кадра: x1, y1, x2, y2.
    box: list[float] | None = Field(default=None, min_length=4, max_length=4)

    @model_validator(mode="after")
    def _check(self) -> "PlateFrameWrite":
        if self.status not in LABEL_STATUSES:
            raise ValueError(f"status must be one of {LABEL_STATUSES}")
        if self.status == LABEL_DONE:
            if self.box is None:
                raise ValueError("Для статуса labeled нужна рамка")
            x1, y1, x2, y2 = self.box
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise ValueError("Рамка: x1<x2, y1<y2, значения от 0 до 1")
        elif self.status != LABEL_PENDING:
            self.box = None
        return self
