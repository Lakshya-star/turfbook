from datetime import datetime, time
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class VenueCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    sport: str = Field(..., min_length=2, max_length=50)
    city: str = Field(..., min_length=2, max_length=100)
    address: str = Field(..., min_length=5, max_length=500)
    base_price: Decimal = Field(..., gt=0, max_digits=10, decimal_places=2)
    open_time: time
    close_time: time

    @model_validator(mode="after")
    def validate_hours(self) -> "VenueCreate":
        if self.close_time <= self.open_time:
            raise ValueError("close_time must be after open_time")
        return self


class VenueUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    sport: str | None = Field(default=None, min_length=2, max_length=50)
    city: str | None = Field(default=None, min_length=2, max_length=100)
    address: str | None = Field(default=None, min_length=5, max_length=500)
    base_price: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    open_time: time | None = None
    close_time: time | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_hours(self) -> "VenueUpdate":
        if self.open_time is not None and self.close_time is not None:
            if self.close_time <= self.open_time:
                raise ValueError("close_time must be after open_time")
        return self


class VenueResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    sport: str
    city: str
    address: str
    base_price: Decimal
    open_time: time
    close_time: time
    is_active: bool
    created_at: datetime
