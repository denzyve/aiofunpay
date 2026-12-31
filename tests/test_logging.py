"""Что попадает в лог приложения."""

import asyncio
import logging

import httpx
import samples
from conftest import GOLDEN_KEY

from aiofunpay import EventsPage

ACCOUNT = "/api/account/get"
EVENTS = "/api/events/get"
OTHER = "https://example.test/other"


def other_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200)))


def lines(caplog, name: str) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name == name]


async def test_successful_requests_are_silent_at_info(client, server, caplog) -> None:
    caplog.set_level(logging.INFO)
    server.defaults[ACCOUNT] = samples.account()
    for _ in range(3):
        await client.get_account()
    assert len(server.requests) == 3
    assert not caplog.records


async def test_other_httpx_clients_are_still_logged(client, server, caplog) -> None:
    caplog.set_level(logging.INFO)
    server.defaults[ACCOUNT] = samples.account()
    async with other_client() as other:
        await other.get(OTHER)
        await client.get_account()
        await other.get(OTHER)
    messages = lines(caplog, "httpx")
    assert len(messages) == 2
    assert all(OTHER in message for message in messages)


async def test_simultaneous_requests_do_not_affect_each_other(
    make_client, server, caplog, monkeypatch
) -> None:
    caplog.set_level(logging.INFO)
    server.defaults[ACCOUNT] = samples.account()
    started, finish = asyncio.Event(), asyncio.Event()
    answer = server.handle

    async def slow_answer(request: httpx.Request) -> httpx.Response:
        started.set()
        await finish.wait()
        return await answer(request)

    monkeypatch.setattr(server, "handle", slow_answer)
    async with make_client() as client, other_client() as other:
        own = asyncio.create_task(client.get_account())
        await started.wait()
        await other.get(OTHER)  # наш запрос в это время ещё ждёт ответа
        assert not own.done()
        finish.set()
        await own
    [message] = lines(caplog, "httpx")
    assert OTHER in message


async def test_filter_is_added_once_and_httpx_settings_are_kept(make_client) -> None:
    async with make_client():
        pass
    logger = logging.getLogger("httpx")
    before = (list(logger.filters), logger.level, logger.disabled, logger.propagate)
    async with make_client(), make_client():
        pass
    assert (list(logger.filters), logger.level, logger.disabled, logger.propagate) == before


async def test_warnings_are_visible(client, server, caplog) -> None:
    caplog.set_level(logging.INFO)
    server.add(ACCOUNT, httpx.Response(500), samples.account())
    await client.get_account()
    assert not lines(caplog, "httpx")
    [record] = caplog.records
    assert (record.name, record.levelname) == ("aiofunpay", "WARNING")
    assert "HTTP 500" in record.getMessage()


async def test_debug_log_shows_requests_without_secrets(client, server, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="aiofunpay")
    cookie = {"Set-Cookie": "sid=SECRET-SID"}
    page = {"events": [], "next_cursor": "SECRET-NEXT", "has_more": False, "cursor_expired": False}
    server.add(ACCOUNT, httpx.Response(200, json=samples.account(), headers=cookie))
    server.add(EVENTS, {"status": "SUCCESS", "data": page})
    await client.get_account()
    assert isinstance(await client.get_events("SECRET-CURSOR"), EventsPage)
    assert lines(caplog, "aiofunpay") == [
        "GET /api/account/get: HTTP 200",
        "GET /api/events/get: HTTP 200",
    ]
    assert "SECRET" not in caplog.text
    assert GOLDEN_KEY not in caplog.text
