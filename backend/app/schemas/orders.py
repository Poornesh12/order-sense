import uuid
from datetime import date
from typing import Annotated

from pydantic import BaseModel, Field, model_validator


class LineIn(BaseModel):
    product_id: int | None = None
    sku: str | None = Field(default=None, max_length=32)
    # float accepted so a non-integer gets the domain error INVALID_QUANTITY instead of a schema error
    quantity: Annotated[float, Field(ge=-1_000_000, le=1_000_000)]

    @model_validator(mode="after")
    def _one_ref(self) -> "LineIn":
        if self.product_id is None and not self.sku:
            raise ValueError("each line needs product_id or sku")
        return self


class OrderCreate(BaseModel):
    delivery_location_id: int
    delivery_date: date
    lines: list[LineIn] = Field(default_factory=list, max_length=300)
    notes: str | None = Field(default=None, max_length=500)


class LinesUpdate(BaseModel):
    version: int
    lines: list[LineIn] = Field(max_length=300)


class NotesUpdate(BaseModel):
    version: int
    notes: str | None = Field(default=None, max_length=500)


class VersionOnly(BaseModel):
    version: int


class CopyFrom(BaseModel):
    version: int
    source_order_id: uuid.UUID


class CancelRequest(BaseModel):
    version: int
    reason: str = Field(min_length=3, max_length=200)


class ResolveAlert(BaseModel):
    note: str | None = Field(default=None, max_length=500)
