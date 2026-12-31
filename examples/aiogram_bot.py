"""Telegram-бот на aiogram: сообщает владельцу о продажах на FunPay.

Опрос Telegram и чтение событий FunPay работают одновременно в одной программе.

Запуск: заполните .env по образцу .env.example и выполните
    python examples/aiogram_bot.py
"""

import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import Message
from dotenv import load_dotenv

from aiofunpay import AuthError, FunPayClient, FunPayError, OrderEvent, OrderRole

logger = logging.getLogger("example_bot")

STATUS_NAMES = {
    "unpaid": "не оплачен",
    "paid": "оплачен",
    "closed": "закрыт",
    "refunded": "деньги возвращены",
    "partially_refunded": "возвращена часть денег",
}


def create_router(owner_id: int) -> Router:
    """Команды бота. Чужие сообщения он не замечает."""
    router = Router()
    router.message.filter(F.chat.id == owner_id)

    @router.message(Command("start"))
    async def start(message: Message) -> None:
        await message.answer("Я сообщу о новых продажах. Команда /account покажет аккаунт.")

    @router.message(Command("account"))
    async def show_account(message: Message, client: FunPayClient) -> None:
        try:
            # Не заставляем человека ждать, если FunPay недоступен.
            async with asyncio.timeout(40):
                account = await client.get_account()
        except (FunPayError, TimeoutError):
            await message.answer("FunPay сейчас не отвечает, попробуйте позже.")
            return
        lines = [f"Аккаунт: {account.username}", f"Рейтинг: {account.rating or 'нет'}"]
        for currency, balance in (account.balances or {}).items():
            lines.append(f"{currency}: {balance.amount}")
        await message.answer("\n".join(lines))

    return router


def register_handlers(client: FunPayClient, bot: Bot, owner_id: int) -> None:
    """Что делать с событиями FunPay."""

    @client.on_event()
    async def notify(event: OrderEvent) -> None:
        if event.order.role != OrderRole.SELLER:
            return  # собственные покупки не интересуют
        # Событие могло устареть, поэтому узнаём состояние заказа прямо сейчас.
        order = await client.get_order(event.order.order_uid)
        await bot.send_message(
            owner_id,
            f"Заказ {order.order_uid}: {STATUS_NAMES.get(order.status, order.status)}\n"
            f"{order.description or 'Без описания'}\n"
            f"Сумма: {order.amount} {order.currency}\n"
            f"Покупатель: {order.buyer.name or order.buyer.user_id}",
        )


async def watch_funpay(client: FunPayClient, bot: Bot, owner_id: int) -> None:
    try:
        await client.start_polling()
    except AuthError:
        await bot.send_message(owner_id, "FunPay не принял golden_key. Обновите его в .env.")
        raise


async def main(golden_key: str, token: str, owner_id: int) -> None:
    async with (
        Bot(token) as bot,
        FunPayClient(golden_key, client_name="AiogramExample/1.0") as client,
    ):
        register_handlers(client, bot, owner_id)
        dispatcher = Dispatcher()
        dispatcher.include_router(create_router(owner_id))
        polling = asyncio.create_task(
            dispatcher.start_polling(bot, client=client, close_bot_session=False)
        )
        watching = asyncio.create_task(watch_funpay(client, bot, owner_id))
        try:
            # Если остановилась одна часть, останавливаем и вторую.
            finished, _ = await asyncio.wait(
                {polling, watching}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in finished:
                task.result()
        finally:
            watching.cancel()
            try:
                await dispatcher.stop_polling()
            except RuntimeError:  # опрос Telegram не начался или уже закончился
                polling.cancel()
            await asyncio.gather(polling, watching, return_exceptions=True)


def run() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO)
    golden_key = os.getenv("FUNPAY_GOLDEN_KEY")
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    owner_id = os.getenv("TELEGRAM_CHAT_ID")
    if not golden_key or not token or not owner_id:
        raise SystemExit("Заполните .env по образцу .env.example")
    try:
        asyncio.run(main(golden_key, token, int(owner_id)))
    except KeyboardInterrupt:
        logger.info("Бот остановлен")


if __name__ == "__main__":
    run()
