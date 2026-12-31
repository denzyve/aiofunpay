"""Главный класс библиотеки."""

from __future__ import annotations

import inspect
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable
from contextlib import aclosing
from types import TracebackType
from typing import Any, Literal, Self, TypeVar

import httpx
from pydantic import TypeAdapter

from .backoff import Backoff
from .errors import OrderNotFoundError
from .events import listen
from .models import Account, Catalog, EventsPage, EventType, Locale, Order, OrderEvent
from .models._base import JsonMap
from .storage import CursorStorage, ResumeStorage
from .transport import DEFAULT_USER_AGENT, ClientClosed, Transport, unwrap_success

logger = logging.getLogger("aiofunpay")

#: Язык названий: ``"ru"``, ``"en"``, ``"uk"`` или элемент ``Locale``.
Language = Locale | Literal["ru", "en", "uk"]
#: Обработчик события: ``async def handler(event): ...``
EventHandler = Callable[[OrderEvent], Awaitable[object]]
_H = TypeVar("_H", bound=EventHandler)

_ATTEMPTS = 3
_MAX_ORDERS = 100
_ORDERS: TypeAdapter[dict[str, Order]] = TypeAdapter(JsonMap[Order])


class FunPayClient:
    """Асинхронный клиент официального API FunPay.

    Подходит любому приложению на asyncio: скрипту, веб-сервису, настольной программе, боту.

    Пример::

        async with FunPayClient(golden_key, client_name="MyApp/1.0") as client:
            account = await client.get_account()

    Если ``async with`` неудобен, вызовите :meth:`open` при запуске приложения
    и :meth:`close` при завершении.

    Обычный запрос делает до трёх попыток с паузами. Если FunPay долго недоступен,
    пауза доходит до 5 минут. Ограничить ожидание можно через ``asyncio.timeout``.

    :param golden_key: значение cookie ``golden_key``. Храните его в ``.env``, а не в коде.
    :param client_name: название и версия вашей программы, например ``MyApp/1.0``.
    :param language: язык названий в каталоге и заказах: ``ru``, ``en`` или ``uk``.
    :param user_agent: свой User-Agent. Не меняйте его часто и не пишите в нём имя программы.
    :param timeout: сколько секунд ждать ответа.
    :param backoff: свои настройки пауз после ошибок.
    :param transport: транспорт httpx, например ``httpx.MockTransport`` для тестов.
    """

    def __init__(
        self,
        golden_key: str,
        *,
        client_name: str,
        language: Language = Locale.RU,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: float = 30.0,
        backoff: Backoff | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client_name = client_name
        self._language = _check_language(language)
        self._backoff = backoff or Backoff()
        self._transport = Transport(
            golden_key=golden_key,
            client_name=client_name,
            user_agent=user_agent,
            backoff=self._backoff,
            timeout=timeout,
            http_transport=transport,
        )
        self._handlers: list[tuple[frozenset[EventType], EventHandler]] = []

    def __repr__(self) -> str:
        return f"FunPayClient(client_name={self._client_name!r})"

    async def open(self) -> None:
        """Готовит клиент к работе. ``async with`` вызывает этот метод сам."""
        await self._transport.open()

    async def close(self) -> None:
        """Закрывает соединения и останавливает чтение событий.

        Другие незаконченные вызовы завершатся с ``RuntimeError``. Повторный вызов безопасен.
        """
        await self._transport.close()

    async def __aenter__(self) -> Self:
        await self.open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    async def get_account(self) -> Account:
        """Возвращает текущий аккаунт. Работает и для заблокированного."""
        return await self._get_account(_ATTEMPTS)

    async def get_catalog(self, *, language: Language | None = None) -> Catalog:
        """Возвращает игры и их разделы."""
        return await self._transport.request(
            "GET",
            "/api/catalog/get",
            lambda payload: Catalog.model_validate(unwrap_success(payload)),
            attempts=_ATTEMPTS,
            headers=self._language_header(language),
        )

    async def get_order(
        self, order_uid: str, *, full: bool = True, language: Language | None = None
    ) -> Order:
        """Возвращает один заказ по его номеру.

        :param full: ``False`` вернёт только основное, см. :meth:`get_orders`.
        :raises OrderNotFoundError: заказа нет, или он вам недоступен.
        """
        order = (await self.get_orders([order_uid], full=full, language=language)).get(order_uid)
        if order is None:
            raise OrderNotFoundError(order_uid)
        return order

    async def get_orders(
        self,
        order_uids: Iterable[str],
        *,
        full: bool = True,
        language: Language | None = None,
    ) -> dict[str, Order]:
        """Возвращает сразу несколько заказов, от 1 до 100: словарь «номер → заказ».

        Ненайденных и недоступных заказов в словаре не будет.

        :param full: по умолчанию заказ приходит со всеми данными. ``False`` вернёт только
            основное (статус, сумму, даты, id участников): без описания, данных товара,
            имён и отзыва. Это полезно, если нужно быстро проверить статусы.
        """
        if isinstance(order_uids, str):
            raise TypeError("get_orders принимает список номеров. Для одного заказа есть get_order")
        uids = list(order_uids)
        if not 1 <= len(uids) <= _MAX_ORDERS:
            raise ValueError(f"Нужно от 1 до {_MAX_ORDERS} номеров заказов, передано: {len(uids)}")
        body = {"order_uids": uids, "include": ["details", "users", "review"] if full else []}
        return await self._transport.request(
            "POST",
            "/api/orders/get",
            lambda payload: _ORDERS.validate_python(unwrap_success(payload)),
            attempts=_ATTEMPTS,
            headers=self._language_header(language),
            json=body,
        )

    def on_event(self, *event_types: EventType | str) -> Callable[[_H], _H]:
        """Регистрирует обработчик событий для :meth:`start_polling`.

        Без аргументов обработчик получает все события::

            @client.on_event(EventType.ORDER_PAID)
            async def on_paid(event: OrderEvent) -> None:
                order = await client.get_order(event.order.order_uid)
        """
        if any(callable(item) for item in event_types):
            raise TypeError("Нужны скобки: @client.on_event()")
        try:
            types = frozenset(EventType(item) for item in event_types)
        except ValueError:
            known = ", ".join(EventType)
            raise ValueError(f"Неизвестный тип события. Доступны: {known}") from None

        def register(handler: _H) -> _H:
            if not inspect.iscoroutinefunction(handler) and not inspect.iscoroutinefunction(
                getattr(handler, "__call__", None)  # noqa: B004
            ):
                raise TypeError("Обработчик событий должен быть объявлен через async def")
            self._handlers.append((types, handler))
            return handler

        return register

    async def start_polling(
        self,
        *,
        resume: bool = False,
        storage: CursorStorage | None = None,
        poll_interval: float = 5.0,
    ) -> None:
        """Получает события и передаёт их обработчикам из :meth:`on_event`.

        Работает, пока не отменят задачу, не закроют клиент или FunPay не отклонит ключ
        (``AuthError``). Обработчики выполняются по очереди. Ошибка обработчика пишется в лог
        и не мешает остальным; это событие больше не придёт.

        Параметры те же, что у :meth:`listen_events`.
        """
        if not self._handlers:
            raise RuntimeError("Нет обработчиков. Добавьте хотя бы один через @client.on_event()")
        events = self.listen_events(resume=resume, storage=storage, poll_interval=poll_interval)
        async with aclosing(events):
            async for event in events:
                for types, handler in tuple(self._handlers):
                    if types and event.type not in types:
                        continue
                    try:
                        await handler(event)
                    except Exception as exc:
                        if isinstance(exc, ClientClosed) and self._transport.is_closed:
                            return  # клиент закрыли посреди обработки, это не ошибка
                        logger.exception(
                            "Ошибка в обработчике события %s (заказ %s)",
                            event.type,
                            event.order.order_uid,
                        )

    def listen_events(
        self,
        *,
        resume: bool = False,
        storage: CursorStorage | None = None,
        poll_interval: float = 5.0,
    ) -> AsyncGenerator[OrderEvent, None]:
        """Отдаёт новые события о заказах в цикле ``async for``.

        Пример::

            async for event in client.listen_events():
                print(event.type, event.order.order_uid)

        Приходят только события, которые случились после вызова. Сбои сети метод переживает
        сам и событий при этом не теряет. ``AuthError`` он передаёт вам. Когда клиент
        закрывают, цикл просто заканчивается.

        FunPay может прислать одно событие дважды, поэтому повтор не должен ничего ломать.

        :param resume: ``True`` включает продолжение после перезапуска: придут и события,
            случившиеся, пока программа была выключена. Место в ленте хранится в папке данных
            пользователя отдельно для каждого аккаунта и названия из ``client_name``.
            Одновременно запускайте только одну такую программу.
        :param storage: для опытных: своё хранилище места, например база данных или
            :class:`FileCursorStorage`. Тоже включает продолжение после перезапуска.
        :param poll_interval: пауза между проверками, в секундах.
        """
        if poll_interval <= 0:
            raise ValueError("poll_interval должен быть больше нуля")
        if storage is None and resume:
            storage = ResumeStorage(self._client_name.split("/")[0])
        return listen(
            transport=self._transport,
            backoff=self._backoff,
            storage=storage,
            get_account=lambda: self._get_account(None),
            get_events=lambda after: self._get_events(after, None),
            poll_interval=poll_interval,
        )

    async def get_events(self, after: str | None = None) -> EventsPage:
        """Для опытных: одна страница ленты событий, как её отдаёт API.

        Без ``after`` страница пустая, а ``next_cursor`` указывает на конец ленты.
        Обычно удобнее :meth:`listen_events`: вызывать этот метод по таймеру не следует.
        """
        return await self._get_events(after, _ATTEMPTS)

    async def _get_account(self, attempts: int | None) -> Account:
        return await self._transport.request(
            "GET",
            "/api/account/get",
            lambda payload: Account.model_validate(unwrap_success(payload)),
            attempts=attempts,
        )

    async def _get_events(self, after: str | None, attempts: int | None) -> EventsPage:
        return await self._transport.request(
            "GET",
            "/api/events/get",
            lambda payload: EventsPage.model_validate(unwrap_success(payload)),
            attempts=attempts,
            params=None if after is None else {"after": after},
        )

    def _language_header(self, language: Language | None) -> dict[str, str]:
        chosen = self._language if language is None else _check_language(language)
        return {"Accept-Language": chosen}


def _check_language(language: str) -> str:
    try:
        return Locale(language).value
    except ValueError:
        raise ValueError("Язык может быть только ru, en или uk") from None
