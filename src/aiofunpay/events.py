"""Бесконечное чтение ленты событий."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime

from .backoff import Backoff
from .models import Account, Event, EventsPage, EventType, OrderEvent
from .runner import poll_events
from .storage import CursorStorage
from .transport import ClientClosed, Transport

logger = logging.getLogger("aiofunpay")

#: Как часто проверять, не закончилась ли блокировка (в секундах).
_BAN_CHECK_INTERVAL = 300.0
#: Пауза между страницами ленты (в секундах).
_PAGE_PAUSE = 1.0


async def listen(
    *,
    transport: Transport,
    backoff: Backoff,
    storage: CursorStorage | None,
    get_account: Callable[[], Awaitable[Account]],
    get_events: Callable[[str | None], Awaitable[EventsPage]],
    poll_interval: float,
) -> AsyncGenerator[OrderEvent, None]:
    """Отдаёт события по одному, пока клиент не закроют.

    ``get_account`` и ``get_events`` должны повторять запрос до успеха или ``AuthError``.
    Без ``storage`` место в ленте живёт только в переменной ``cursor``.
    """
    transport.ensure_open()

    async def find_start(user_id: int) -> str:
        saved = await storage.load(user_id) if storage else None
        if saved is not None:
            return saved
        # Без курсора FunPay отдаёт пустую страницу и текущий конец ленты.
        # Узнаём его до первого вопроса Runner, чтобы не потерять событие между ними.
        cursor = (await get_events(None)).next_cursor
        if storage:
            await storage.save(user_id, cursor)
        return cursor

    try:
        user_id = await _wait_for_active_account(get_account, transport)
        cursor = await find_start(user_id)
        tag = ""
        refusals = 0  # сколько раз подряд Runner ответил data: false

        while True:
            update = await poll_events(transport, user_id, tag, attempts=None)

            if update is None:
                refusals = 0
            elif update.data is True:
                refusals = 0
                has_more = True
                while has_more:
                    page = await get_events(cursor)
                    if page.cursor_expired:
                        logger.warning(
                            "Место в ленте устарело: часть событий могла быть пропущена. "
                            "Проверьте заказы на сайте. Продолжаю с текущего момента."
                        )
                    for event in page.events:
                        order_event = _to_order_event(event)
                        if order_event is not None:
                            yield order_event
                    # Сюда попадаем, только когда получатель попросил следующее событие,
                    # то есть закончил обработку всей страницы.
                    cursor = page.next_cursor
                    if storage:
                        await storage.save(user_id, cursor)
                    has_more = page.has_more
                    if has_more:
                        await transport.sleep(_PAGE_PAUSE)
                # Тег запоминаем лишь теперь, когда прочитаны все страницы.
                tag = update.tag
            elif update.data is False:
                tag = ""
                refusals += 1
                logger.warning("Runner больше не отдаёт события этого аккаунта, проверяю аккаунт.")
                if refusals > 1:
                    await transport.sleep(backoff.delay_for(refusals - 1))
                current_id = await _wait_for_active_account(get_account, transport)
                if current_id != user_id:
                    user_id = current_id
                    cursor = await find_start(user_id)
            else:
                logger.warning("Runner прислал незнакомое значение data для events, пропускаю.")

            await transport.sleep(poll_interval)
    except ClientClosed:
        return


def _to_order_event(event: Event) -> OrderEvent | None:
    if not isinstance(event.type, EventType):
        logger.info("Пропущено событие неизвестного типа: %r", event.type)
        return None
    if event.order is None:
        logger.warning("Пропущено событие %s без данных заказа.", event.type)
        return None
    return OrderEvent(
        cursor=event.cursor, type=event.type, created_at=event.created_at, order=event.order
    )


async def _wait_for_active_account(
    get_account: Callable[[], Awaitable[Account]], transport: Transport
) -> int:
    """Возвращает user_id. Если аккаунт заблокирован, ждёт конца блокировки."""
    while True:
        account = await get_account()
        if not account.banned:
            return account.user_id
        delay = _BAN_CHECK_INTERVAL
        expires_at = account.ban.expires_at if account.ban else None
        if expires_at is None:
            logger.warning("Аккаунт заблокирован, срок не указан. Жду снятия блокировки.")
        else:
            logger.warning("Аккаунт заблокирован до %s. Жду.", expires_at.isoformat())
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            remaining = (expires_at - datetime.now(UTC)).total_seconds()
            delay = min(max(remaining, 5.0), delay)
        await transport.sleep(delay)
