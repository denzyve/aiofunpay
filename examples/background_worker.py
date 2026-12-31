"""Обычное приложение: считает продажи в фоне и занимается своим делом.

Так же можно встроить FunPay в веб-сервис или настольную программу.

Запуск: заполните .env по образцу .env.example и выполните
    python examples/background_worker.py
"""

import asyncio
import logging
import os
from collections import defaultdict
from decimal import Decimal

from dotenv import load_dotenv

from aiofunpay import AuthError, EventType, FunPayClient, OrderEvent, OrderRole

REPORT_INTERVAL = 60


class SalesCounter:
    """Помнит оплаченные продажи с момента запуска."""

    def __init__(self) -> None:
        self._sales: dict[str, tuple[str, Decimal]] = {}

    def add(self, order_uid: str, currency: str, amount: Decimal) -> None:
        # Ключ — номер заказа, поэтому повторное событие не посчитается дважды.
        self._sales[order_uid] = (currency, amount)

    def report(self) -> str:
        totals: defaultdict[str, Decimal] = defaultdict(Decimal)
        for currency, amount in self._sales.values():
            totals[currency] += amount
        sums = ", ".join(f"{amount} {currency}" for currency, amount in totals.items())
        return f"Продаж: {len(self._sales)}. Сумма: {sums or 0}"


def register_handlers(client: FunPayClient, counter: SalesCounter) -> None:
    @client.on_event(EventType.ORDER_PAID)
    async def count_sale(event: OrderEvent) -> None:
        if event.order.role == OrderRole.SELLER:
            order = await client.get_order(event.order.order_uid)
            counter.add(order.order_uid, order.currency, order.amount)


async def main_work(counter: SalesCounter) -> None:
    """Здесь основная работа вашего приложения. В примере это отчёт раз в минуту."""
    while True:
        print(counter.report())
        await asyncio.sleep(REPORT_INTERVAL)


async def main(golden_key: str) -> None:
    counter = SalesCounter()
    async with FunPayClient(golden_key, client_name="WorkerExample/1.0") as client:
        register_handlers(client, counter)
        # Обе задачи работают одновременно. Если одна упадёт, остановится и вторая.
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(client.start_polling())
            tasks.create_task(main_work(counter))


if __name__ == "__main__":
    load_dotenv()
    logging.basicConfig(level=logging.INFO)
    key = os.getenv("FUNPAY_GOLDEN_KEY")
    if not key:
        raise SystemExit("Впишите FUNPAY_GOLDEN_KEY в файл .env")
    try:
        asyncio.run(main(key))
    except* AuthError:
        print("FunPay не принял golden_key. Обновите его в .env.")
    except* KeyboardInterrupt:
        print("Остановлено")
