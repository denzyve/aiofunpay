"""Модели ответа /events/get."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    Field,
    ValidationError,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    field_validator,
)

from ._base import Model, OrderRoleValue


class EventType(StrEnum):
    #: Покупатель оплатил заказ.
    ORDER_PAID = "order.paid"
    #: Выполнение заказа подтверждено.
    ORDER_CLOSED = "order.closed"
    #: Деньги возвращены полностью.
    ORDER_REFUNDED = "order.refunded"
    #: Возвращена часть денег. Отдельного события ``order.closed`` при этом не будет.
    ORDER_PARTIALLY_REFUNDED = "order.partially_refunded"
    #: Закрытый или возвращённый заказ снова стал оплаченным. Это та же покупка.
    ORDER_REOPENED = "order.reopened"


class EventOrder(Model):
    order_uid: str
    #: Ваша роль: в ленте есть и продажи, и покупки.
    role: OrderRoleValue


class Event(Model):
    cursor: str
    type: Annotated[EventType | str, Field(union_mode="left_to_right")]
    created_at: datetime
    #: Есть у событий ``order.*``.
    order: EventOrder | None = None

    @field_validator("order", mode="wrap")
    @classmethod
    def _tolerate_unknown_event(
        cls, value: Any, handler: ValidatorFunctionWrapHandler, info: ValidationInfo
    ) -> Any:
        """Событие незнакомого типа может быть устроено иначе и не должно ломать страницу."""
        try:
            return handler(value)
        except ValidationError:
            if isinstance(info.data.get("type"), EventType):
                raise
            return None


class OrderEvent(Event):
    """Событие заказа. Именно такие события отдают ``listen_events`` и ``start_polling``."""

    type: EventType
    order: EventOrder


class EventsPage(Model):
    events: list[Event]
    #: Передайте его как ``after`` в следующем запросе.
    next_cursor: str
    has_more: bool
    #: Старый курсор больше не действует: часть событий могла быть пропущена.
    cursor_expired: bool
