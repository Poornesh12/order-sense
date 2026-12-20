from datetime import date, time
from decimal import Decimal

from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.auth import Route
from app.models.base import Base, TimestampMixin


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class Product(Base, TimestampMixin):
    __tablename__ = "products"
    __table_args__ = (
        Index(
            "ix_products_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    category: Mapped[str] = mapped_column(String(64), index=True)
    unit: Mapped[str] = mapped_column(String(32), default="each", server_default="each")
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list, server_default="{}")
    shelf_life_days: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class Menu(Base):
    __tablename__ = "menus"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    items: Mapped[list["MenuItem"]] = relationship(back_populates="menu")


class MenuItem(Base):
    __tablename__ = "menu_items"
    __table_args__ = (
        UniqueConstraint("menu_id", "product_id"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("min_qty IS NULL OR min_qty >= 0", name="min_qty_non_negative"),
        CheckConstraint("max_qty IS NULL OR max_qty > 0", name="max_qty_positive"),
        CheckConstraint("par_qty IS NULL OR par_qty >= 0", name="par_qty_non_negative"),
        CheckConstraint("min_qty IS NULL OR max_qty IS NULL OR min_qty <= max_qty", name="min_le_max"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    menu_id: Mapped[int] = mapped_column(ForeignKey("menus.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    min_qty: Mapped[int | None] = mapped_column(Integer)
    max_qty: Mapped[int | None] = mapped_column(Integer)
    par_qty: Mapped[int | None] = mapped_column(Integer)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    menu: Mapped[Menu] = relationship(back_populates="items")
    product: Mapped[Product] = relationship(lazy="joined")


class DeliveryLocation(Base, TimestampMixin):
    __tablename__ = "delivery_locations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"), index=True)
    menu_id: Mapped[int] = mapped_column(ForeignKey("menus.id"), index=True)
    address: Mapped[str] = mapped_column(String(255), default="", server_default="")
    delivery_notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    delivery_weekdays: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger))  # ISO 1=Mon..7=Sun
    cutoff_days_before: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    cutoff_time: Mapped[time] = mapped_column(Time, default=time(14, 0), server_default=text("'14:00'"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    account: Mapped[Account] = relationship(lazy="joined")
    route: Mapped[Route] = relationship(lazy="joined")
    menu: Mapped[Menu] = relationship(lazy="joined")


class ServiceException(Base):
    __tablename__ = "service_exceptions"
    __table_args__ = (UniqueConstraint("delivery_location_id", "date", postgresql_nulls_not_distinct=True),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    delivery_location_id: Mapped[int | None] = mapped_column(
        ForeignKey("delivery_locations.id", ondelete="CASCADE")
    )  # null = all locations
    date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(128))
