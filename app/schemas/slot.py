from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, model_validator


class SlotGenerateRequest(BaseModel):
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_date_range(self) -> "SlotGenerateRequest":
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        if (self.end_date - self.start_date).days > 30:
            raise ValueError("Cannot generate more than 31 days of slots in one request")
        return self


class SlotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    venue_id: int
    start_time: datetime
    end_time: datetime
    price: Decimal
    status: str


class SlotGenerateResponse(BaseModel):
    venue_id: int
    created_count: int
    skipped_count: int
    slots: list[SlotResponse]
