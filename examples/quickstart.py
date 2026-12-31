"""Самый короткий пример: печатает аккаунт и новые события о заказах.

Запуск: заполните .env по образцу .env.example и выполните
    python examples/quickstart.py
"""

import asyncio
import os

from dotenv import load_dotenv

from aiofunpay import FunPayClient


async def main(golden_key: str) -> None:
    async with FunPayClient(golden_key, client_name="QuickstartExample/1.0") as client:
        account = await client.get_account()
        print(f"Аккаунт: {account.username}, рейтинг: {account.rating}")

        print("Жду новые события о заказах. Остановить: Ctrl+C")
        async for event in client.listen_events():
            order = await client.get_order(event.order.order_uid)
            print(f"{event.type}: {order.description}, {order.amount} {order.currency}")


if __name__ == "__main__":
    load_dotenv()
    key = os.getenv("FUNPAY_GOLDEN_KEY")
    if not key:
        raise SystemExit("Впишите FUNPAY_GOLDEN_KEY в файл .env")
    try:
        asyncio.run(main(key))
    except KeyboardInterrupt:
        print("Остановлено")
