"""Ошибки библиотеки. Все они наследуются от ``FunPayError``.

В тексты ошибок намеренно не попадают ответы сервера, cookie и ключи:
такие тексты часто оказываются в логах или в чате с ботом.
"""

from __future__ import annotations


class FunPayError(Exception):
    """Общий предок всех ошибок библиотеки."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        #: Код HTTP, если сервер успел ответить.
        self.status_code = status_code


class AuthError(FunPayError):
    """FunPay не принял golden_key (HTTP 401/403) или завершил сессию.

    Повтор не поможет, поэтому библиотека не повторяет такой запрос сама.
    """


class RateLimitError(FunPayError):
    """Слишком много запросов (HTTP 429)."""


class ServerError(FunPayError):
    """Сбой на стороне FunPay (HTTP 5xx)."""


class NetworkError(FunPayError):
    """Ответ не получен: нет сети, истекло время ожидания и так далее."""


class ApiError(FunPayError):
    """Прочий неуспешный или непонятный ответ."""


class OrderNotFoundError(FunPayError):
    """Заказа с таким номером нет, или он вам недоступен."""

    def __init__(self, order_uid: str) -> None:
        super().__init__(f"Заказ {order_uid} не найден или недоступен этому аккаунту.")
        self.order_uid = order_uid


class StorageError(FunPayError):
    """Не удалось прочитать или записать место в ленте событий."""
