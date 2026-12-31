"""Примеры импортируются без ключей, а бот на aiogram проверяется с поддельным Telegram."""

import asyncio
import importlib.util
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock

import pytest
import samples
from conftest import StopServer

pytest.importorskip("dotenv")
EXAMPLES = Path(__file__).parent.parent / "examples"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def no_keys(monkeypatch) -> None:
    for name in ("FUNPAY_GOLDEN_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def bot_module() -> ModuleType:
    pytest.importorskip("aiogram")
    return load("aiogram_bot")


@pytest.mark.parametrize("name", ["quickstart", "background_worker"])
def test_examples_import_without_keys(name) -> None:
    assert load(name).main


async def test_background_worker_counts_each_sale_once(client, server) -> None:
    module = load("background_worker")
    counter = module.SalesCounter()
    module.register_handlers(client, counter)
    server.defaults["/api/account/get"] = samples.account()
    server.defaults["/api/orders/get"] = samples.ok({"UID1": samples.lot_order(order_uid="UID1")})
    purchase = samples.event("2", order={"order_uid": "MY", "role": "buyer"})
    repeated = samples.event("3", order={"order_uid": "UID1", "role": "seller"})
    server.add("/runner/", samples.runner(True, "t1"))
    server.add(
        "/api/events/get",
        samples.page(next_cursor="0"),
        samples.page(samples.event("1"), purchase, repeated, next_cursor="3"),
    )
    with pytest.raises(StopServer):
        await client.start_polling()
    assert counter.report() == f"Продаж: 1. Сумма: {Decimal('59.99')} USD"


def test_aiogram_bot_without_keys_explains_what_to_do(bot_module, monkeypatch) -> None:
    monkeypatch.setattr(bot_module, "load_dotenv", lambda: None)
    with pytest.raises(SystemExit, match=r"\.env"):
        bot_module.run()


async def test_bot_reports_current_order_state(bot_module, client, server) -> None:
    bot = AsyncMock()
    bot_module.register_handlers(client, bot, 42)
    server.defaults["/api/account/get"] = samples.account()
    # Событие говорит «оплачен», но к моменту чтения заказ уже закрыт.
    server.defaults["/api/orders/get"] = samples.ok(
        {"UID1": samples.lot_order(order_uid="UID1", status="closed")}
    )
    purchase = samples.event("2", order={"order_uid": "MY", "role": "buyer"})
    server.add("/runner/", samples.runner(True, "t1"))
    server.add(
        "/api/events/get",
        samples.page(next_cursor="0"),
        samples.page(samples.event("1"), purchase, next_cursor="2"),
    )
    with pytest.raises(StopServer):
        await client.start_polling()
    [call] = bot.send_message.await_args_list
    assert call.args[0] == 42
    assert "Заказ UID1: закрыт" in call.args[1]
    assert "SECRET" not in call.args[1]


async def test_telegram_and_funpay_work_in_one_loop(
    bot_module, make_client, server, monkeypatch, tmp_path
) -> None:
    """Бот целиком: отвечает владельцу, пока FunPay ждёт, и чисто завершается при AuthError."""
    import httpx
    from aiogram import Bot
    from aiogram.client.session.base import BaseSession
    from aiogram.methods import GetMe, GetUpdates, SendMessage
    from aiogram.types import Message, Update, User

    from aiofunpay import AuthError

    answered = asyncio.Event()
    sent: list[str] = []

    def update(number: int, chat_id: int) -> Update:
        message = {
            "message_id": number,
            "date": 0,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": chat_id, "is_bot": False, "first_name": "Имя"},
            "text": "/account",
            "entities": [{"type": "bot_command", "offset": 0, "length": 8}],
        }
        return Update.model_validate({"update_id": number, "message": message})

    class FakeTelegram(BaseSession):
        updates = [update(1, 666), update(2, 42)]  # первый пишет посторонний

        async def make_request(self, bot, method, timeout=None):
            if isinstance(method, GetMe):
                return User(id=1, is_bot=True, first_name="Бот", username="test_bot")
            if isinstance(method, GetUpdates):
                if self.updates:
                    return [self.updates.pop(0)]
                await asyncio.sleep(3600)
            if isinstance(method, SendMessage):
                assert method.chat_id == 42
                sent.append(method.text)
                answered.set()
                return Message.model_validate(
                    {"message_id": 9, "date": 0, "chat": {"id": 42, "type": "private"}}
                )
            return True

        async def close(self) -> None: ...

        async def stream_content(self, *args, **kwargs):
            yield b""

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(bot_module, "Bot", lambda token: Bot(token, session=FakeTelegram()))
    monkeypatch.setattr(bot_module, "FunPayClient", lambda key, client_name: make_client())
    server.defaults["/api/account/get"] = samples.account()
    server.defaults["/runner/"] = samples.runner()
    server.add("/api/events/get", samples.page(next_cursor="0"))

    async def expire_key() -> None:
        await answered.wait()
        server.add("/runner/", httpx.Response(401))

    helper = asyncio.create_task(expire_key())
    async with asyncio.timeout(10):
        with pytest.raises(AuthError):
            await bot_module.main("key", "1:token", 42)
    await helper
    assert len(sent) == 2
    assert "Аккаунт: Dipper" in sent[0]
    assert "golden_key" in sent[1]
    assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
