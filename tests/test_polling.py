"""Обработчики: on_event и start_polling."""

import asyncio

import httpx
import pytest
import samples
from conftest import StopServer

from aiofunpay import AuthError, EventType

EVENTS = "/api/events/get"
RUNNER = "/runner/"


@pytest.fixture(autouse=True)
def feed(server) -> None:
    """Лента с двумя событиями: оплата и закрытие."""
    server.defaults["/api/account/get"] = samples.account()
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(
        EVENTS,
        samples.page(next_cursor="0"),
        samples.page(
            samples.event("1", "order.paid"), samples.event("2", "order.closed"), next_cursor="2"
        ),
    )


async def test_handlers_run_in_turn_by_type(client) -> None:
    calls = []

    @client.on_event(EventType.ORDER_PAID)
    async def paid(event) -> None:
        await asyncio.sleep(0)
        calls.append(("paid", event.cursor))

    @client.on_event()
    async def everything(event) -> None:
        calls.append(("all", event.cursor))

    @client.on_event("order.closed", EventType.ORDER_REFUNDED)
    async def finished(event) -> None:
        calls.append(("finished", event.cursor))

    with pytest.raises(StopServer):
        await client.start_polling()
    assert calls == [("paid", "1"), ("all", "1"), ("all", "2"), ("finished", "2")]


async def test_handler_error_is_logged_and_does_not_stop_polling(client, server, caplog) -> None:
    calls = []

    @client.on_event()
    async def broken(event) -> None:
        raise ZeroDivisionError

    @client.on_event()
    async def working(event) -> None:
        calls.append(event.cursor)

    server.add(RUNNER, samples.runner(True, "t2"))
    server.add(EVENTS, samples.page(samples.event("3"), next_cursor="3"))
    with pytest.raises(StopServer):
        await client.start_polling()
    assert calls == ["1", "2", "3"]
    assert caplog.text.count("Ошибка в обработчике") == 3
    assert "ZeroDivisionError" in caplog.text
    assert "UID1" in caplog.text


async def test_resume_and_interval_are_passed(client, server, fake_time, user_folder) -> None:
    @client.on_event()
    async def handler(event) -> None: ...

    with pytest.raises(StopServer):
        await client.start_polling(resume=True, poll_interval=9)
    assert fake_time.sleeps == [9]
    assert [path.name for path in user_folder.rglob("*.json")] == ["TestBot_1.json"]


async def test_auth_error_stops_polling(client, server) -> None:
    @client.on_event()
    async def handler(event) -> None: ...

    server.answers[RUNNER] = [httpx.Response(401)]
    with pytest.raises(AuthError):
        await client.start_polling()


@pytest.mark.parametrize("stop", ["cancel", "close"])
async def test_stop_while_handler_is_working(make_client, server, caplog, stop) -> None:
    """Остановка посреди обработчика: он обрывается на своём запросе, место не сдвигается."""
    client = make_client()
    started, calls = asyncio.Event(), []

    @client.on_event()
    async def slow(event) -> None:
        calls.append(event.cursor)
        started.set()
        await asyncio.sleep(0.05)
        await client.get_account()

    async with asyncio.timeout(5):
        async with client:
            task = asyncio.create_task(client.start_polling())
            await started.wait()
            if stop == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
        if stop == "close":
            assert await task is None
    assert calls == ["1"]
    assert "Ошибка" not in caplog.text
    assert asyncio.all_tasks() == {asyncio.current_task()}


async def test_mistakes_are_explained(client) -> None:
    with pytest.raises(RuntimeError, match="Нет обработчиков"):
        await client.start_polling()
    with pytest.raises(ValueError, match=r"order\.paid"):
        client.on_event("order.payed")

    async def handler(event) -> None: ...

    with pytest.raises(TypeError, match="скобки"):
        client.on_event(handler)
    with pytest.raises(TypeError, match="async def"):
        client.on_event()(lambda event: None)
    assert client.on_event()(handler) is handler  # функцию можно вызывать и дальше
