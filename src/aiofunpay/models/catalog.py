"""Модели ответа /catalog/get."""

from __future__ import annotations

from ._base import LocaleValue, Model, Section


class CatalogSection(Section):
    name: str


class CatalogGame(Model):
    game_id: int
    name: str
    sections: list[CatalogSection]


class Catalog(Model):
    #: Язык названий.
    locale: LocaleValue
    games: list[CatalogGame]
