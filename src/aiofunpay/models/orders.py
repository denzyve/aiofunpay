"""Модели ответа /orders/get."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    Field,
    SecretStr,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
)

from ._base import CurrencyValue, Game, JsonMap, Model, OrderRoleValue, Section


class OrderStatus(StrEnum):
    UNPAID = "unpaid"
    PAID = "paid"
    CLOSED = "closed"
    REFUNDED = "refunded"
    PARTIALLY_REFUNDED = "partially_refunded"


class LotFieldType(StrEnum):
    INT = "int"
    STR = "str"
    TEXT = "text"
    RADIO = "radio"
    SELECT = "select"


class User(Model):
    user_id: int
    #: Нет, если заказ запрошен с ``full=False``.
    name: str | None = None


class Chat(Model):
    node_name: str


class Review(Model):
    text: str | None = None
    rating: int | None = None
    reply: str | None = None
    hidden: bool


class LotNode(Model):
    node_id: int
    name: str | None = None


class Chip(Model):
    chip_id: int
    name: str | None = None


class Server(Model):
    server_id: int
    name: str | None = None


class Side(Model):
    side_id: int
    name: str | None = None


class LotField(Model):
    field_type_id: Annotated[LotFieldType | str, Field(union_mode="left_to_right")]
    name: str
    #: По спецификации: строка, целое число или словарь вида ``{"ru": ..., "en": ...}``.
    value: Any = None


class Secret(Model):
    """Выданный товар. При печати скрыт, значение даёт ``.value.get_secret_value()``."""

    value: SecretStr


class LotTypeData(Model):
    """Данные обычного лота."""

    node: LotNode
    offer_id: int
    fields: JsonMap[LotField]
    amount: Decimal
    player: str
    auto_delivery: bool
    secrets: list[Secret]
    server: Server | None = None
    side: Side | None = None


class ChipTypeData(Model):
    """Данные игровой валюты."""

    chip: Chip
    amount: Decimal
    player: str
    server: Server | None = None
    side: Side | None = None


class UnknownTypeData(Model):
    """Данные товара в формате, который эта версия библиотеки не знает.

    Внутри могут быть секреты, поэтому ``raw`` не показывается при печати.
    """

    raw: Any = Field(repr=False)


class Order(Model):
    order_uid: str
    game: Game
    section: Section
    buyer: User
    seller: User
    currency: CurrencyValue
    amount: Decimal
    created_at: datetime
    paid_at: datetime | None = None
    closed_at: datetime | None = None
    refunded_at: datetime | None = None
    partially_refunded_at: datetime | None = None
    status: Annotated[OrderStatus | str, Field(union_mode="left_to_right")]
    #: Ваша роль в заказе.
    role: OrderRoleValue
    chat: Chat
    #: ``None``, если отзыва нет или заказ запрошен с ``full=False``.
    review: Review | None = None
    #: Нет, если заказ запрошен с ``full=False``.
    description: str | None = None
    #: Нет, если заказ запрошен с ``full=False``.
    type_data: LotTypeData | ChipTypeData | UnknownTypeData | None = None

    @field_validator("type_data", mode="wrap")
    @classmethod
    def _tolerate_unknown_type_data(cls, value: Any, handler: ValidatorFunctionWrapHandler) -> Any:
        try:
            return handler(value)
        except ValidationError:
            return UnknownTypeData(raw=value)
