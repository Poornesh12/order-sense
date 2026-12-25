"""Contracts for events OrderSense consumes. JSON Schemas are committed under docs/events/inbound/."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator

SOURCE = "ordersense.production"
PRODUCT_AVAILABILITY_CHANGED = "ProductAvailabilityChanged"
SCHEMA_VERSION = "1"


class ProductAvailabilityChanged(BaseModel):
    """Production can't make `sku` from `unavailable_from` to `unavailable_to` (inclusive)."""

    model_config = ConfigDict(extra="forbid")

    sku: str = Field(min_length=1, max_length=32)
    unavailable_from: date
    unavailable_to: date
    reason: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def _dates(self) -> "ProductAvailabilityChanged":
        if self.unavailable_to < self.unavailable_from:
            raise ValueError("unavailable_to is before unavailable_from")
        return self


DETAIL_MODELS: dict[tuple[str, str], type[BaseModel]] = {
    (SOURCE, PRODUCT_AVAILABILITY_CHANGED): ProductAvailabilityChanged,
}
SCHEMA_FILES = {PRODUCT_AVAILABILITY_CHANGED: "inbound/product-availability-changed.v1.json"}


def json_schemas() -> dict[str, dict]:
    out = {}
    for (source, detail_type), model in DETAIL_MODELS.items():
        schema = model.model_json_schema(mode="validation")
        schema["title"] = f"{detail_type} detail (schema {SCHEMA_VERSION}, inbound)"
        schema["x-eventbridge"] = {"source": source, "detail-type": detail_type}
        out[SCHEMA_FILES[detail_type]] = schema
    return out
