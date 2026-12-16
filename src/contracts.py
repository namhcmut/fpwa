"""Shared Pydantic v2 Data Contracts for all Medallion layers."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ENTITIES: tuple[str, ...] = ("customers", "products", "orders", "order_items")

PRIMARY_KEYS: dict[str, str] = {
    "customers": "customer_id",
    "products": "product_id",
    "orders": "order_id",
    "order_items": "order_item_id",
}

VALID_SEGMENTS: tuple[str, ...] = ("Consumer", "SMB", "Enterprise")
VALID_ORDER_STATUSES: tuple[str, ...] = (
    "completed",
    "pending",
    "cancelled",
    "refunded",
)


class CustomerRecord(BaseModel):
    """Validated customer record for Silver & Gold dimensions."""

    model_config = ConfigDict(str_strip_whitespace=True)

    customer_id: str = Field(min_length=1)
    full_name: str = Field(min_length=1)
    email: str = Field(min_length=5)
    city: str = Field(min_length=1)
    segment: Literal["Consumer", "SMB", "Enterprise"]
    signup_date: str

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
        """Verify basic email structure without external dependencies."""
        if "@" not in value or "." not in value.split("@")[-1] or " " in value:
            raise ValueError(f"Invalid email format: {value!r}")
        return value.lower()

    @field_validator("signup_date")
    @classmethod
    def validate_signup_date(cls, value: str) -> str:
        """Ensure signup_date conforms to ISO YYYY-MM-DD."""
        parsed = date.fromisoformat(value)
        return parsed.isoformat()


class ProductRecord(BaseModel):
    """Validated product catalog record."""

    model_config = ConfigDict(str_strip_whitespace=True)

    product_id: str = Field(min_length=1)
    product_name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    unit_price: float = Field(gt=0)
    cost_price: float = Field(gt=0)

    @field_validator("cost_price")
    @classmethod
    def validate_cost_not_exceeding_price(cls, value: float, info) -> float:
        """Ensure cost_price is positive and does not exceed unit_price."""
        unit_price = info.data.get("unit_price")
        if unit_price is not None and value > unit_price:
            raise ValueError(
                f"cost_price ({value}) cannot exceed unit_price ({unit_price})"
            )
        return round(float(value), 2)


class OrderRecord(BaseModel):
    """Validated order header record."""

    model_config = ConfigDict(str_strip_whitespace=True)

    order_id: str = Field(min_length=1)
    customer_id: str = Field(min_length=1)
    order_timestamp: str
    status: Literal["completed", "pending", "cancelled", "refunded"]
    payment_method: str = Field(min_length=1)
    shipping_fee: float = Field(ge=0)

    @field_validator("order_timestamp")
    @classmethod
    def validate_order_timestamp(cls, value: str) -> str:
        """Ensure order_timestamp is a valid ISO 8601 datetime string."""
        parsed = datetime.fromisoformat(value)
        return parsed.isoformat()


class OrderItemRecord(BaseModel):
    """Validated order line-item record."""

    model_config = ConfigDict(str_strip_whitespace=True)

    order_item_id: str = Field(min_length=1)
    order_id: str = Field(min_length=1)
    product_id: str = Field(min_length=1)
    quantity: int = Field(gt=0)
    unit_price: float = Field(gt=0)
    discount_pct: float = Field(ge=0.0, le=0.8)


CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "customers": CustomerRecord,
    "products": ProductRecord,
    "orders": OrderRecord,
    "order_items": OrderItemRecord,
}
