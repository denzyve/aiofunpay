"""Паузы после ошибок: 5 с, 10 с, 20 с и так далее, но не больше 5 минут."""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable


class Backoff:
    """Общий для клиента счётчик неудач подряд.

    Параметры ``sleep``, ``clock`` и ``rng`` нужны тестам, чтобы не ждать по-настоящему.
    """

    def __init__(
        self,
        initial: float = 5.0,
        maximum: float = 300.0,
        spread: float = 0.1,
        *,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        rng: Callable[[], float] = random.random,
    ) -> None:
        if not 0 < initial <= maximum:
            raise ValueError("Нужно 0 < initial <= maximum")
        if spread < 0:
            raise ValueError("spread не может быть отрицательным")
        self._initial = initial
        self._maximum = maximum
        self._spread = spread
        self._clock = clock
        self._rng = rng
        self._failures = 0
        self._not_before = 0.0
        self.sleep = sleep

    def delay_for(self, failures: int) -> float:
        """Пауза после указанного числа неудач подряд (от 1)."""
        # Степень ограничена, иначе после тысячи неудач число не поместится во float.
        delay = min(self._initial * 2 ** min(failures - 1, 60), self._maximum)
        # Случайная добавка нужна, чтобы много ботов не возвращались одновременно.
        return delay * (1 + self._spread * self._rng())

    def register_failure(self) -> float:
        """Запоминает неудачу и возвращает длину назначенной паузы."""
        self._failures += 1
        delay = self.delay_for(self._failures)
        self._not_before = self._clock() + delay
        return delay

    def register_success(self) -> None:
        self._failures = 0
        self._not_before = 0.0

    async def wait(self) -> None:
        """Ждёт конца назначенной паузы. Без неудач возвращается сразу."""
        while self._failures and (remaining := self._not_before - self._clock()) > 0:
            await self.sleep(remaining)
