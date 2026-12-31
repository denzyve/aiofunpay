"""Сетевой слой: заголовки, cookie, проверка ответов и повторы."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

import httpx
from pydantic import ValidationError

from .backoff import Backoff
from .errors import ApiError, AuthError, FunPayError, NetworkError, RateLimitError, ServerError

logger = logging.getLogger("aiofunpay")

HOST = "funpay.com"
GOLDEN_KEY = "golden_key"

#: Программу называет заголовок FunPay-Client, а User-Agent по правилам API её не упоминает.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
)

_COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+")
_CLIENT_NAME = re.compile(r"[\x21-\x2e\x30-\x7e]+/[\x21-\x2e\x30-\x7e]+")
_HTTP_LOGGERS = ("httpx", "httpcore", "httpcore.connection", "httpcore.http11", "httpcore.http2")

T = TypeVar("T")

#: Включён, только пока идёт наш запрос. У каждой задачи asyncio значение своё,
#: поэтому на одновременные запросы других клиентов httpx он не влияет.
_own_request: ContextVar[bool] = ContextVar("aiofunpay_own_request", default=False)


def _is_foreign_record(record: logging.LogRecord) -> bool:
    """Фильтр для логгера httpx: убирает строки «HTTP Request» только о наших запросах."""
    return record.levelno > logging.INFO or not _own_request.get()


class ClientClosed(RuntimeError):
    """Клиент закрыли, пока операция ещё шла."""

    def __init__(self) -> None:
        super().__init__("Клиент FunPay закрыт")


class CookieStore:
    """Последнее значение каждой cookie от funpay.com."""

    def __init__(self, golden_key: str) -> None:
        self._cookies: dict[str, tuple[str, float | None]] = {GOLDEN_KEY: (golden_key, None)}

    def __repr__(self) -> str:
        return "CookieStore(<скрыто>)"

    def has_golden_key(self) -> bool:
        self._drop_expired()
        return GOLDEN_KEY in self._cookies

    def header(self) -> bytes:
        self._drop_expired()
        pairs = (f"{name}={value}" for name, (value, _) in self._cookies.items())
        return "; ".join(pairs).encode("latin-1")

    def update(self, response: httpx.Response) -> None:
        for name, value in response.headers.raw:
            if name.lower() == b"set-cookie":
                self._store(value.decode("latin-1"))

    def _store(self, header: str) -> None:
        pair, *raw_attributes = header.split(";")
        name, separator, value = pair.partition("=")
        name, value = name.strip(), value.strip()
        if not separator or not name:
            return
        attributes: dict[str, str] = {}
        for item in raw_attributes:
            key, _, attribute = item.partition("=")
            attributes[key.strip().lower()] = attribute.strip()
        if attributes.get("domain", "").lstrip(".").lower() not in ("", HOST):
            return
        expires = self._expires_at(attributes)
        if expires is not None and expires <= time.time():
            self._cookies.pop(name, None)  # так сервер просит удалить cookie
        else:
            self._cookies[name] = (value, expires)

    @staticmethod
    def _expires_at(attributes: Mapping[str, str]) -> float | None:
        try:
            return time.time() + int(attributes["max-age"])
        except (KeyError, ValueError):
            pass
        try:
            return parsedate_to_datetime(attributes["expires"]).timestamp()
        except (KeyError, ValueError, OverflowError, OSError):
            return None

    def _drop_expired(self) -> None:
        now = time.time()
        self._cookies = {
            name: (value, expires)
            for name, (value, expires) in self._cookies.items()
            if expires is None or expires > now
        }


class Transport:
    """Отправляет запросы на funpay.com по одному и повторяет неудачные.

    Запросы идут по очереди: так пауза после ошибки действует на весь клиент,
    а у каждой cookie всегда самое свежее значение.
    """

    def __init__(
        self,
        *,
        golden_key: str,
        client_name: str,
        user_agent: str,
        backoff: Backoff,
        timeout: float,
        http_transport: httpx.AsyncBaseTransport | None,
    ) -> None:
        # Само значение в текст ошибки не включаем.
        if not isinstance(golden_key, str) or not _COOKIE_VALUE.fullmatch(golden_key):
            raise ValueError("golden_key пустой или содержит недопустимые символы (пробел, кавычки)")
        if not _CLIENT_NAME.fullmatch(client_name):
            raise ValueError(
                "client_name должен быть вида «Название/версия» латиницей, например MyApp/1.0"
            )
        if not user_agent.isascii() or not user_agent.isprintable() or not user_agent.strip():
            raise ValueError("user_agent должен быть непустой строкой латиницей")
        if client_name.split("/")[0].lower() in user_agent.lower():
            raise ValueError("user_agent не должен содержать название программы из client_name")
        self._cookies = CookieStore(golden_key)
        self._headers = {"FunPay-Client": client_name, "User-Agent": user_agent}
        self._backoff = backoff
        self._timeout = timeout
        self._http_transport = http_transport
        self._http: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()
        self._closed = asyncio.Event()
        self._debug_warned = False

    @property
    def is_closed(self) -> bool:
        """Клиент был открыт и уже закрыт."""
        return self._closed.is_set()

    def ensure_open(self) -> None:
        if self._http is None:
            raise RuntimeError("Клиент не открыт. Используйте «async with FunPayClient(...)»")

    async def open(self) -> None:
        if self._http is not None:
            raise RuntimeError("Клиент уже открыт")
        # Сертификаты читаются с диска, поэтому делаем это в отдельном потоке.
        ssl_context = await asyncio.to_thread(httpx.create_ssl_context)
        self._closed = asyncio.Event()
        # Повторное добавление того же фильтра ничего не меняет.
        logging.getLogger("httpx").addFilter(_is_foreign_record)
        self._http = httpx.AsyncClient(
            headers=self._headers,
            timeout=self._timeout,
            transport=self._http_transport,
            verify=ssl_context,
            # По перенаправлениям не ходим, чтобы cookie не ушли на чужой адрес.
            follow_redirects=False,
        )

    async def close(self) -> None:
        http, self._http = self._http, None
        if http is None:
            return
        # Прерывает все ожидания и запросы, а замок дожидается, пока они действительно закончатся.
        self._closed.set()
        async with self._lock:
            await http.aclose()

    async def sleep(self, seconds: float) -> None:
        """Пауза, которую прерывает закрытие клиента."""

        async def pause() -> None:
            await self._backoff.sleep(seconds)

        await self._until_closed(pause())

    async def _until_closed(self, operation: Awaitable[T]) -> T:
        """Ждёт операцию, но при закрытии клиента отменяет её и бросает ``ClientClosed``."""
        work = asyncio.ensure_future(operation)
        closing = asyncio.create_task(self._closed.wait())
        try:
            await asyncio.wait({work, closing}, return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                return work.result()
            raise ClientClosed
        finally:
            work.cancel()
            closing.cancel()
            await asyncio.gather(work, closing, return_exceptions=True)

    async def request(
        self,
        method: str,
        path: str,
        parse: Callable[[Any], T],
        *,
        attempts: int | None,
        headers: Mapping[str, str] | None = None,
        **options: Any,
    ) -> T:
        """Выполняет запрос и разбирает ответ функцией ``parse``.

        ``attempts=None`` означает повторять без ограничения. ``AuthError`` не повторяется.
        """
        if self.is_closed:
            raise ClientClosed
        self.ensure_open()
        return await self._until_closed(
            self._request(method, path, parse, attempts, headers or {}, options)
        )

    async def _request(
        self,
        method: str,
        path: str,
        parse: Callable[[Any], T],
        attempts: int | None,
        headers: Mapping[str, str],
        options: dict[str, Any],
    ) -> T:
        attempt = 0
        while True:
            attempt += 1
            async with self._lock:
                await self._backoff.wait()
                result = await self._send(method, path, parse, headers, options)
                if not isinstance(result, FunPayError):
                    self._backoff.register_success()
                    return result
                pause = self._backoff.register_failure()
            if isinstance(result, AuthError) or attempt == attempts:
                raise result
            logger.warning(
                "%s %s: %s Повтор примерно через %.0f с.", method, path, result, pause
            )

    async def _send(
        self,
        method: str,
        path: str,
        parse: Callable[[Any], T],
        headers: Mapping[str, str],
        options: dict[str, Any],
    ) -> T | FunPayError:
        """Одна попытка. Ошибка возвращается, а не бросается.

        Так за нашей ошибкой не тянется исходная, в тексте которой могут быть секреты.
        """
        http = self._http
        if http is None:
            raise ClientClosed
        if not self._cookies.has_golden_key():
            return AuthError("FunPay завершил сессию. Войдите на сайт и возьмите новый golden_key.")
        self._warn_about_debug_logs()
        raw_headers = [(name.encode(), value.encode()) for name, value in headers.items()]
        raw_headers.append((b"Cookie", self._cookies.header()))
        own_request = _own_request.set(True)
        try:
            response = await http.request(
                method,
                f"https://{HOST}{path}",
                headers=raw_headers,
                **options,
            )
        except httpx.TimeoutException:
            return NetworkError("FunPay не ответил вовремя.")
        except httpx.RequestError as exc:
            return NetworkError(f"Не удалось связаться с FunPay ({type(exc).__name__}).")
        finally:
            _own_request.reset(own_request)
            # Своё хранилище cookie httpx нам не нужно: иначе было бы два источника.
            http.cookies.clear()
        self._cookies.update(response)
        logger.debug("%s %s: HTTP %d", method, path, response.status_code)

        error = _error_from_status(response.status_code)
        if error is not None:
            return error
        try:
            return parse(response.json())
        except FunPayError as exc:
            return exc
        except ValidationError as exc:
            # Берём только места и виды ошибок: сами значения могут быть секретными.
            problems = "; ".join(
                f"{'.'.join(map(str, item['loc'])) or 'ответ'} ({item['type']})"
                for item in exc.errors(include_input=False, include_context=False)[:5]
            )
            return ApiError(f"Непонятный ответ FunPay: {problems}.", status_code=200)
        except ValueError:
            return ApiError("Непонятный ответ FunPay: это не JSON.", status_code=200)

    def _warn_about_debug_logs(self) -> None:
        if self._debug_warned:
            return
        if any(logging.getLogger(name).isEnabledFor(logging.DEBUG) for name in _HTTP_LOGGERS):
            self._debug_warned = True
            logger.warning(
                "Для httpx/httpcore включён уровень DEBUG: в логи могут попасть cookie. "
                'Поставьте INFO: logging.getLogger("httpcore").setLevel(logging.INFO)'
            )


def _error_from_status(status: int) -> FunPayError | None:
    if status == 200:
        return None
    if status in (401, 403):
        return AuthError(
            f"FunPay отказал в доступе (HTTP {status}). Проверьте golden_key.", status_code=status
        )
    if status == 429:
        return RateLimitError("Слишком много запросов к FunPay (HTTP 429).", status_code=status)
    if status >= 500:
        return ServerError(f"Сбой на стороне FunPay (HTTP {status}).", status_code=status)
    return ApiError(f"Неуспешный ответ FunPay (HTTP {status}).", status_code=status)


def unwrap_success(payload: Any) -> Any:
    """Достаёт ``data`` из ответа ``{"status": "SUCCESS", "data": ...}``."""
    if not isinstance(payload, dict) or payload.get("status") != "SUCCESS" or "data" not in payload:
        raise ApiError("FunPay не подтвердил успех: в ответе нет status SUCCESS.", status_code=200)
    return payload["data"]
