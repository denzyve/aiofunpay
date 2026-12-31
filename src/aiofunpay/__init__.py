"""Неофициальный асинхронный клиент официального API FunPay."""

from . import models
from .backoff import Backoff
from .client import EventHandler, FunPayClient
from .errors import (
    ApiError,
    AuthError,
    FunPayError,
    NetworkError,
    OrderNotFoundError,
    RateLimitError,
    ServerError,
    StorageError,
)
from .models import *  # noqa: F403
from .storage import CursorStorage, FileCursorStorage

__version__ = "0.1.0b1"

__all__ = [
    "ApiError",
    "AuthError",
    "Backoff",
    "CursorStorage",
    "EventHandler",
    "FileCursorStorage",
    "FunPayClient",
    "FunPayError",
    "NetworkError",
    "OrderNotFoundError",
    "RateLimitError",
    "ServerError",
    "StorageError",
]
__all__ += models.__all__
