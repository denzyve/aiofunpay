import asyncio
import json
import logging
import traceback

import httpx
import pytest
import samples
from conftest import GOLDEN_KEY

from aiofunpay import (
    ApiError,
    AuthError,
    FunPayClient,
    FunPayError,
    NetworkError,
    OrderNotFoundError,
    RateLimitError,
    ServerError,
)

ACCOUNT = "/api/account/get"
CATALOG = "/api/catalog/get"
ORDERS = "/api/orders/get"
EVENTS = "/api/events/get"


def cookies_of(request: httpx.Request) -> dict[str, str]:
    return dict(pair.split("=", 1) for pair in request.headers["cookie"].split("; "))


# --- Методы и заголовки ---


async def test_get_account_request(client, server) -> None:
    server.add(ACCOUNT, samples.account())
    account = await client.get_account()
    assert account.user_id == 1
    [request] = server.requests
    assert (request.method, str(request.url)) == ("GET", "https://funpay.com/api/account/get")
    assert request.headers["funpay-client"] == "TestBot/1.0"
    assert "TestBot" not in request.headers["user-agent"]
    assert "python" not in request.headers["user-agent"].lower()
    assert cookies_of(request) == {"golden_key": GOLDEN_KEY}


async def test_common_headers_are_in_every_request(client, server) -> None:
    server.add(ACCOUNT, samples.account())
    server.add(CATALOG, samples.ok({"locale": "ru", "games": []}))
    server.add(ORDERS, samples.ok({}))
    server.add(EVENTS, samples.page(next_cursor="1"))
    server.add("/runner/", samples.runner())
    await client.get_account()
    await client.get_catalog()
    await client.get_orders(["A"])
    await client.get_events()
    server.add(ACCOUNT, samples.account())
    server.add(EVENTS, samples.page(next_cursor="1"))
    with pytest.raises(Exception, match="/runner/"):
        async for _ in client.listen_events():
            pass
    assert "/runner/" in server.paths()
    assert {r.headers["funpay-client"] for r in server.requests} == {"TestBot/1.0"}
    assert len({r.headers["user-agent"] for r in server.requests}) == 1


async def test_get_catalog_and_language(make_client, server) -> None:
    section = {"type_id": "chip", "local_id": 2, "name": "Gold"}
    games = [{"game_id": 2, "name": "Farm", "sections": [section]}]
    server.defaults[CATALOG] = samples.ok({"locale": "en", "games": games})
    async with make_client(language="uk") as client:
        catalog = await client.get_catalog()
        await client.get_catalog(language="en")
    assert catalog.games[0].sections[0].name == "Gold"
    assert [r.headers["accept-language"] for r in server.requests] == ["uk", "en"]


async def test_get_orders_request(client, server) -> None:
    server.add(ORDERS, samples.ok({"SFY4T8J7": samples.lot_order()}))
    orders = await client.get_orders(["SFY4T8J7", "CHUZHOJ"])
    assert list(orders) == ["SFY4T8J7"]
    [request] = server.requests
    assert request.method == "POST"
    assert request.headers["accept-language"] == "ru"
    assert request.headers["content-type"] == "application/json"
    assert json.loads(request.content) == {
        "order_uids": ["SFY4T8J7", "CHUZHOJ"],
        "include": ["details", "users", "review"],
    }


async def test_light_orders_request(client, server) -> None:
    server.defaults[ORDERS] = samples.ok({"A": samples.lot_order(order_uid="A")})
    await client.get_orders(["A"], full=False)
    await client.get_order("A", full=False, language="en")
    assert [json.loads(r.content)["include"] for r in server.requests] == [[], []]
    assert server.requests[1].headers["accept-language"] == "en"


async def test_get_order(client, server, fake_time) -> None:
    server.add(ORDERS, samples.ok({"A": samples.lot_order(order_uid="A")}), samples.ok([]))
    order = await client.get_order("A")
    assert (order.order_uid, order.buyer.name, order.review.rating) == ("A", "Admin", 5)
    body = json.loads(server.requests[0].content)
    assert body == {"order_uids": ["A"], "include": ["details", "users", "review"]}
    with pytest.raises(OrderNotFoundError, match="Заказ B не найден") as caught:
        await client.get_order("B")
    assert caught.value.order_uid == "B"
    assert len(server.requests) == 2  # ненайденный заказ не запрашивается повторно
    assert fake_time.sleeps == []


async def test_empty_orders_as_php_list(client, server) -> None:
    server.add(ORDERS, samples.ok([]))
    assert await client.get_orders(["A"]) == {}


async def test_get_orders_limits(client, server) -> None:
    for uids in ([], ["A"] * 101):
        with pytest.raises(ValueError, match="от 1 до 100"):
            await client.get_orders(uids)
    with pytest.raises(TypeError, match="get_order"):
        await client.get_orders("ENHZGW8Q")
    assert server.requests == []
    server.add(ORDERS, samples.ok({}))
    await client.get_orders(["A"] * 100)


async def test_get_events_passes_cursor(client, server) -> None:
    server.add(EVENTS, samples.page(next_cursor="9"), samples.page(next_cursor="10"))
    await client.get_events()
    await client.get_events("9 +&")
    assert "after" not in server.requests[0].url.params
    assert server.requests[1].url.params["after"] == "9 +&"


# --- Cookie ---


def with_cookies(*cookies: str, status: int = 200) -> httpx.Response:
    headers = [(b"Set-Cookie", cookie.encode()) for cookie in cookies]
    return httpx.Response(status, json=samples.account(), headers=headers)


async def test_latest_value_of_every_cookie_is_sent(client, server) -> None:
    server.add(
        ACCOUNT,
        with_cookies("PHPSESSID=one; path=/; HttpOnly", "lang=ru; Domain=.funpay.com; Path=/en/"),
        with_cookies("PHPSESSID=two; path=/", "golden_key=novyj; Domain=funpay.com; Max-Age=999"),
        samples.account(),
    )
    for _ in range(3):
        await client.get_account()
    assert cookies_of(server.requests[1]) == {
        "golden_key": GOLDEN_KEY,
        "PHPSESSID": "one",
        "lang": "ru",
    }
    assert cookies_of(server.requests[2]) == {
        "golden_key": "novyj",
        "PHPSESSID": "two",
        "lang": "ru",
    }


async def test_cookies_from_failed_response_are_kept(client, server) -> None:
    server.add(ACCOUNT, with_cookies("a=1", status=500), samples.account())
    await client.get_account()
    assert cookies_of(server.requests[1])["a"] == "1"


async def test_cookie_removal_and_foreign_domain(client, server) -> None:
    server.add(
        ACCOUNT,
        with_cookies("a=1", "b=2", "evil=1; Domain=example.com", "мусор", "имя=да"),
        with_cookies("a=x; Max-Age=0", "b=x; Expires=Thu, 01-Jan-1970 00:00:00 GMT"),
        samples.account(),
    )
    for _ in range(3):
        await client.get_account()
    first, second = (dict(server.requests[n].headers.raw)[b"Cookie"].decode() for n in (1, 2))
    # Даже необычная cookie возвращается серверу без искажений.
    assert first == f"golden_key={GOLDEN_KEY}; a=1; b=2; имя=да"
    assert second == f"golden_key={GOLDEN_KEY}; имя=да"


async def test_removed_golden_key_means_auth_error(client, server) -> None:
    server.add(ACCOUNT, with_cookies("golden_key=deleted; Max-Age=0"))
    await client.get_account()
    with pytest.raises(AuthError, match="завершил сессию"):
        await client.get_account()
    assert len(server.requests) == 1


async def test_redirect_is_not_followed(client, server) -> None:
    redirect = httpx.Response(302, headers={"Location": "https://example.com/steal"})
    server.defaults[ACCOUNT] = redirect
    with pytest.raises(ApiError):
        await client.get_account()
    assert {r.url.host for r in server.requests} == {"funpay.com"}


# --- Ошибки и повторы ---


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(429), RateLimitError),
        (httpx.Response(500), ServerError),
        (httpx.Response(503, text="<html>"), ServerError),
        (httpx.Response(400), ApiError),
        (httpx.Response(204), ApiError),
        (httpx.Response(201, json=samples.account()), ApiError),
        (httpx.Response(200, text="<html>"), ApiError),
        (httpx.Response(200, content=b"\xff\xfe\x00"), ApiError),
        ({"status": "ERROR", "data": {}}, ApiError),
        ({"status": "SUCCESS"}, ApiError),
        ([], ApiError),
        (samples.ok({"user_id": 1}), ApiError),
        (samples.ok(None), ApiError),
        (httpx.ConnectError("нет сети"), NetworkError),
        (httpx.ReadTimeout("долго"), NetworkError),
    ],
)
async def test_error_types_and_three_attempts(client, server, fake_time, answer, error) -> None:
    server.defaults[ACCOUNT] = answer
    with pytest.raises(FunPayError) as caught:
        await client.get_account()
    assert type(caught.value) is error
    assert len(server.requests) == 3
    assert fake_time.sleeps == [5, 10]


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_error_is_not_repeated(client, server, fake_time, status) -> None:
    server.defaults[ACCOUNT] = httpx.Response(status)
    with pytest.raises(AuthError) as caught:
        await client.get_account()
    assert caught.value.status_code == status
    assert len(server.requests) == 1
    # Но если программа всё же повторит запрос сама, пауза будет.
    with pytest.raises(AuthError):
        await client.get_account()
    assert fake_time.sleeps == [5]


async def test_success_after_failures(client, server, fake_time) -> None:
    server.add(ACCOUNT, httpx.Response(502), httpx.ConnectError("x"), samples.account())
    assert (await client.get_account()).user_id == 1
    assert fake_time.sleeps == [5, 10]


async def test_pause_is_shared_between_methods(client, server, fake_time) -> None:
    server.defaults[ACCOUNT] = httpx.Response(500)
    server.add(CATALOG, samples.ok({"locale": "ru", "games": []}))
    with pytest.raises(ServerError):
        await client.get_account()
    await client.get_catalog()
    assert fake_time.sleeps == [5, 10, 20]


async def test_parallel_calls_do_not_burst_after_failure(client, server, fake_time) -> None:
    moments = []
    server.on_request = lambda request: moments.append(fake_time.now)
    server.add(ACCOUNT, httpx.Response(500), httpx.Response(500))
    server.defaults[ACCOUNT] = samples.account()
    await asyncio.gather(*(client.get_account() for _ in range(3)))
    assert moments[:3] == [1000, 1005, 1015]


async def test_cancelled_request_does_not_block_client(client, server) -> None:
    server.defaults[ACCOUNT] = samples.account()
    task = asyncio.create_task(client.get_account())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with asyncio.timeout(5):
        await client.get_account()


# --- Секреты и настройка ---


async def test_secrets_do_not_leak(client, server, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="aiofunpay")
    broken = samples.account(user_id="SECRET-ID")
    broken["data"]["session"] = {"csrf_token": ["SECRET-CSRF"], "logout_url": "SECRET"}
    server.add(
        ACCOUNT,
        with_cookies("sid=SECRET-SID", status=500),
        httpx.ConnectError(f"SECRET {GOLDEN_KEY}"),
        broken,
    )
    with pytest.raises(ApiError) as caught:
        await client.get_account()
    text = "".join(traceback.format_exception(caught.value)) + caplog.text + repr(client)
    text += repr(client._transport) + repr(client._transport._cookies)
    assert "session.csrf_token" in text  # место ошибки видно
    assert "SECRET" not in text
    assert GOLDEN_KEY not in text


@pytest.mark.parametrize("key", ["", " ", "a b", "ключ", "a;b", "a\n"])
def test_bad_golden_key_is_rejected_without_showing_it(key) -> None:
    with pytest.raises(ValueError) as caught:
        FunPayClient(key, client_name="Bot/1")
    assert not key.strip() or key not in str(caught.value)


@pytest.mark.parametrize("name", ["", "Bot", "Bot/", "/1", "Мой/1", "My Bot/1", "a/b/c"])
def test_bad_client_name(name) -> None:
    with pytest.raises(ValueError, match="client_name"):
        FunPayClient("key", client_name=name)


def test_bad_user_agent_and_language() -> None:
    with pytest.raises(ValueError, match="user_agent"):
        FunPayClient("key", client_name="MyBot/1", user_agent="mybot 1")
    with pytest.raises(ValueError, match="Язык"):
        FunPayClient("key", client_name="MyBot/1", language="de")


@pytest.mark.parametrize("name", ["httpx", "httpcore", "httpcore.http11"])
async def test_warning_about_debug_logs(client, server, caplog, name) -> None:
    server.defaults[ACCOUNT] = samples.account()
    caplog.set_level(logging.DEBUG, logger=name)
    await client.get_account()
    await client.get_account()
    assert caplog.text.count("включён уровень DEBUG") == 1


async def test_client_must_be_opened(make_client) -> None:
    client = make_client()
    with pytest.raises(RuntimeError, match="async with"):
        await client.get_account()
    async with client:
        with pytest.raises(RuntimeError, match="уже открыт"):
            await client.__aenter__()


async def test_open_and_close_without_context_manager(make_client, server) -> None:
    server.defaults[ACCOUNT] = samples.account()
    client = make_client()
    await client.close()  # закрыть неоткрытый клиент можно
    await client.open()
    await client.get_account()
    await client.close()
    await client.close()
    with pytest.raises(RuntimeError, match="закрыт"):
        await client.get_account()
    await client.open()
    await client.get_account()
    await client.close()


async def test_close_interrupts_waiting_call(make_client, server) -> None:
    """Вызов, который ждёт долгой паузы после ошибки, не задерживает закрытие."""
    client = make_client()
    waiting = asyncio.Event()

    async def endless_pause(seconds: float) -> None:
        waiting.set()
        await asyncio.sleep(3600)

    client._backoff.sleep = endless_pause
    server.defaults[ACCOUNT] = httpx.Response(500)
    async with asyncio.timeout(5):
        async with client:
            calls = [asyncio.create_task(client.get_account()) for _ in range(3)]
            await waiting.wait()
        results = await asyncio.gather(*calls, return_exceptions=True)
    assert [type(r).__mro__[1] for r in results] == [RuntimeError] * 3


def test_everything_is_importable_from_package() -> None:
    import aiofunpay
    from aiofunpay import errors, models

    names = set(models.__all__) | {
        name
        for name, item in vars(errors).items()
        if isinstance(item, type) and issubclass(item, FunPayError)
    }
    assert names <= set(aiofunpay.__all__)
    assert all(hasattr(aiofunpay, name) for name in aiofunpay.__all__)


def test_core_does_not_need_aiogram() -> None:
    import subprocess
    import sys

    code = "import sys, aiofunpay; print({'aiogram', 'dotenv'} & set(sys.modules))"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.stdout.strip() == "set()"
