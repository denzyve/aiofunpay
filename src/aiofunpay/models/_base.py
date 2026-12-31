"""Общие части моделей."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


class Model(BaseModel):
    """Основа всех моделей.

    Незнакомые поля игнорируются: API может получить новые в любой момент.
    """

    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)


def _empty_list_to_dict(value: Any) -> Any:
    return {} if value == [] else value


_V = TypeVar("_V")

#: Словарь из ответа. Некоторые серверы отдают пустой словарь как ``[]``, принимаем и это.
JsonMap = Annotated[dict[str, _V], BeforeValidator(_empty_list_to_dict)]


class Locale(StrEnum):
    EN = "en"
    RU = "ru"
    UK = "uk"


class Currency(StrEnum):
    USD = "USD"
    EUR = "EUR"
    RUB = "RUB"


class SectionType(StrEnum):
    LOT = "lot"
    CHIP = "chip"


class OrderRole(StrEnum):
    BUYER = "buyer"
    SELLER = "seller"


# Известное значение становится элементом перечисления, незнакомое остаётся строкой.
_KNOWN_FIRST = Field(union_mode="left_to_right")
LocaleValue = Annotated[Locale | str, _KNOWN_FIRST]
CurrencyValue = Annotated[Currency | str, _KNOWN_FIRST]
SectionTypeValue = Annotated[SectionType | str, _KNOWN_FIRST]
OrderRoleValue = Annotated[OrderRole | str, _KNOWN_FIRST]


class Game(Model):
    game_id: int
    name: str | None = None


class Section(Model):
    """Раздел каталога. Его определяет пара ``type_id`` и ``local_id``."""

    type_id: SectionTypeValue
    local_id: int
