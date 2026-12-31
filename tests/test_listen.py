"""Чтение событий: listen_events."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import samples
from conftest import StopServer

from aiofunpay import AuthError, FileCursorStorage, OrderEvent, StorageError

ACCOUNT = "/api/account/get"
EVENTS = "/api/events/get"
RUNNER = "/runner/"


class DictStorage:
    """Своё хранилище, каким его мог бы написать пользователь библиотеки."""

    def __init__(self, **places: str) -> None:
        self.places = {int(key.strip("_")): value for key, value in places.items()}

    async def load(self, user_id: int) -> str | None:
        return self.places.get(user_id)

    async def save(self, user_id: int, cursor: str) -> None:
        self.places[user_id] = cursor


@pytest.fixture(autouse=True)
def active_account(server) -> None:
    server.defaults[ACCOUNT] = samples.account()


def start_from(server, cursor: str = "0") -> None:
    """Ответ на запрос без after: пустая страница и текущий конец ленты."""
    server.add(EVENTS, samples.page(next_cursor=cursor))


async def collect(client, **options) -> list[str]:
    """Читает события, пока у поддельного сервера не кончатся ответы."""
    cursors = []
    with pytest.raises(StopServer):
        async for event in client.listen_events(**options):
            assert isinstance(event, OrderEvent)
            cursors.append(event.cursor)
    return cursors


def after(server) -> list[str | None]:
    return [request.url.params.get("after") for request in server.to(EVENTS)]


# --- Обычный режим: с текущего момента, без записи на диск ---


async def test_starts_from_now_and_loses_nothing_before_first_poll(client, server) -> None:
    start_from(server, "10")
    # Событие 11 случилось между первым запросом и первым вопросом Runner.
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(EVENTS, samples.page(samples.event("11"), next_cursor="11"))
    assert await collect(client) == ["11"]
    # Прежние события не запрашивались: сначала узнали конец ленты, потом читали после него.
    assert server.paths() == [ACCOUNT, EVENTS, RUNNER, EVENTS, RUNNER]
    assert after(server) == [None, "10"]


async def test_nothing_is_written_to_disk_by_default(
    client, server, user_folder, tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    start_from(server)
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(EVENTS, samples.page(samples.event("1"), next_cursor="1"))
    assert await collect(client) == ["1"]
    assert list(user_folder.rglob("*")) + list(tmp_path.rglob("*")) == []


async def test_new_listen_starts_from_now_again(client, server) -> None:
    for place in ("5", "90"):
        start_from(server, place)
        server.add(RUNNER, samples.runner(True, "t"))
        server.add(EVENTS, samples.page(next_cursor=place))
        await collect(client)
    assert after(server) == [None, "5", None, "90"]


async def test_runner_request_format(client, server) -> None:
    start_from(server)
    server.add(RUNNER, samples.runner())
    await collect(client)
    request = server.to(RUNNER)[0]
    assert (request.method, str(request.url)) == ("POST", "https://funpay.com/runner/")
    assert request.headers["x-requested-with"] == "XMLHttpRequest"
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    assert server.runner_objects()[0] == {"type": "events", "id": 1, "tag": ""}


async def test_feed_is_not_read_without_changes(client, server, fake_time) -> None:
    start_from(server)
    server.add(RUNNER, samples.runner(), samples.runner(), samples.runner())
    await collect(client, poll_interval=7)
    assert len(server.to(EVENTS)) == 1
    assert fake_time.sleeps == [7, 7, 7]


async def test_runner_tag_is_remembered(client, server) -> None:
    start_from(server)
    # id приходит строкой: сравнивать нужно как строки.
    server.add(RUNNER, samples.runner(True, "t1", "1"), samples.runner(True, "t2", "1"))
    server.add(EVENTS, samples.page(next_cursor="1"), samples.page(next_cursor="2"))
    await collect(client)
    assert [item["tag"] for item in server.runner_objects()] == ["", "t1", "t2"]


async def test_foreign_runner_objects_are_ignored(client, server) -> None:
    start_from(server)
    foreign = samples.runner(True, "x", 2)
    foreign["objects"].append({"type": "chat_node", "id": 1, "tag": "y", "data": True})
    foreign["objects"].append("мусор")
    server.add(RUNNER, foreign)
    await collect(client)
    assert len(server.to(EVENTS)) == 1
    assert [item["tag"] for item in server.runner_objects()] == ["", ""]


async def test_pages_are_read_with_pause_and_without_runner(client, server, fake_time) -> None:
    start_from(server)
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(
        EVENTS,
        samples.page(samples.event("1"), next_cursor="1", has_more=True),
        samples.page(samples.event("2"), next_cursor="2"),
    )
    assert await collect(client, poll_interval=7) == ["1", "2"]
    assert server.paths() == [ACCOUNT, EVENTS, RUNNER, EVENTS, EVENTS, RUNNER]
    assert after(server) == [None, "0", "1"]
    assert fake_time.sleeps == [1, 7]


# --- Сбои ---


async def test_network_failure_does_not_lose_events(client, server, fake_time) -> None:
    start_from(server)
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(
        EVENTS,
        samples.page(samples.event("1"), next_cursor="1", has_more=True),
        httpx.ConnectError("нет сети"),
        *[httpx.Response(500)] * 3,
        samples.ok({"events": "мусор"}),
        samples.page(samples.event("2"), next_cursor="2"),
    )
    assert await collect(client) == ["1", "2"]
    assert after(server) == [None, "0"] + ["1"] * 6
    assert server.paths().count(RUNNER) == 2  # повторы не требуют нового ответа Runner
    assert fake_time.sleeps == [1, 5, 10, 20, 40, 80, 5]


async def test_runner_failures_are_retried_without_limit(client, server, fake_time) -> None:
    start_from(server)
    failures = [httpx.ConnectError("x"), httpx.Response(429), {"objects": None}, []] * 3
    server.add(RUNNER, *failures, samples.runner(True, "t1"))
    server.add(EVENTS, samples.page(samples.event("1"), next_cursor="1"))
    assert await collect(client) == ["1"]
    assert fake_time.sleeps == [5, 10, 20, 40, 80, 160, 300, 300, 300, 300, 300, 300, 5]


@pytest.mark.parametrize("path", [ACCOUNT, RUNNER, EVENTS])
async def test_auth_error_stops_listening(client, server, path) -> None:
    start_from(server)
    server.add(RUNNER, samples.runner(True, "t1"))
    server.answers.setdefault(path, []).insert(0, httpx.Response(403))
    with pytest.raises(AuthError):
        async for _ in client.listen_events():
            pass


async def test_expired_place_warns_and_continues(client, server, caplog) -> None:
    storage = DictStorage(_1="old")
    server.add(RUNNER, samples.runner(True, "t1"), samples.runner(True, "t2"))
    server.add(
        EVENTS,
        samples.page(next_cursor="50", expired=True),
        samples.page(samples.event("51"), next_cursor="51"),
    )
    assert await collect(client, storage=storage) == ["51"]
    assert after(server) == ["old", "50"]
    assert "могла быть пропущена" in caplog.text


async def test_unknown_events_are_skipped_and_logged(client, server, caplog) -> None:
    caplog.set_level("INFO", logger="aiofunpay")
    start_from(server)
    unknown = samples.event("1", "chat.new", order="другое")
    no_order = samples.event("2")
    del no_order["order"]
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(EVENTS, samples.page(unknown, no_order, samples.event("3"), next_cursor="3"))
    assert await collect(client) == ["3"]
    assert "chat.new" in caplog.text
    assert "без данных заказа" in caplog.text


async def test_unknown_runner_data_is_ignored(client, server) -> None:
    start_from(server)
    server.add(RUNNER, samples.runner({"new": 1}, "t1"))
    await collect(client)
    assert len(server.to(EVENTS)) == 1
    assert server.runner_objects()[1]["tag"] == ""


# --- data: false и блокировка ---


async def test_data_false_resets_tag_but_keeps_place(client, server) -> None:
    start_from(server)
    server.add(
        RUNNER,
        samples.runner(True, "t1"),
        samples.runner(False, "t2"),
        samples.runner(True, "t3"),
    )
    server.add(
        EVENTS,
        samples.page(samples.event("1"), next_cursor="1"),
        samples.page(samples.event("2"), next_cursor="2"),
    )
    assert await collect(client) == ["1", "2"]
    assert [item["tag"] for item in server.runner_objects()] == ["", "t1", "", "t3"]
    assert after(server) == [None, "0", "1"]


@pytest.mark.parametrize("storage", [None, DictStorage()])
async def test_another_account_after_data_false(client, server, storage) -> None:
    server.add(RUNNER, samples.runner(False), samples.runner(True, "t", 2))
    server.add(ACCOUNT, samples.account(), samples.account(user_id=2))
    start_from(server, "5")
    start_from(server, "70")
    server.add(EVENTS, samples.page(next_cursor="71"))
    await collect(client, storage=storage)
    assert [item["id"] for item in server.runner_objects()] == [1, 2, 2]
    assert after(server) == [None, None, "70"]  # место первого аккаунта второму не передано
    if storage:
        assert storage.places == {1: "5", 2: "71"}


async def test_repeated_data_false_slows_down(client, server, fake_time) -> None:
    start_from(server)
    server.add(RUNNER, *[samples.runner(False)] * 4)
    await collect(client, poll_interval=1)
    assert fake_time.sleeps == [1, 5, 1, 10, 1, 20, 1]


async def test_expired_session_after_data_false(client, server) -> None:
    start_from(server)
    server.add(RUNNER, samples.runner(False))
    server.add(ACCOUNT, samples.account(), httpx.Response(401))
    with pytest.raises(AuthError):
        async for _ in client.listen_events():
            pass


async def test_waits_for_end_of_ban(client, server, fake_time, caplog) -> None:
    soon = (datetime.now(UTC) + timedelta(seconds=60)).isoformat()
    server.add(
        ACCOUNT, samples.banned_account(), samples.banned_account(expires_at=soon), samples.account()
    )
    start_from(server)
    server.add(RUNNER, samples.runner())
    await collect(client)
    assert fake_time.sleeps[0] == 300
    assert 5 <= fake_time.sleeps[1] <= 60
    assert server.paths()[:5] == [ACCOUNT, ACCOUNT, ACCOUNT, EVENTS, RUNNER]
    assert "заблокирован" in caplog.text


# --- Продолжение после перезапуска ---


async def test_resume_continues_after_restart_and_update(make_client, server, user_folder) -> None:
    start_from(server, "10")
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(EVENTS, samples.page(samples.event("11"), next_cursor="11"))
    async with make_client(client_name="MyApp/1.0") as client:
        assert await collect(client, resume=True) == ["11"]

    server.requests.clear()
    server.add(RUNNER, samples.runner(True, "t2"))
    server.add(EVENTS, samples.page(samples.event("12"), next_cursor="12"))
    async with make_client(client_name="MyApp/2.0") as client:  # версия другая
        assert await collect(client, resume=True) == ["12"]
    assert after(server) == ["11"]
    assert server.runner_objects()[0]["tag"] == ""

    server.requests.clear()
    start_from(server, "12")
    async with make_client(client_name="Other/1.0") as client:  # другое приложение
        await collect(client, resume=True)
    assert after(server) == [None]
    text = "".join(path.read_text() for path in user_folder.rglob("*.json"))
    assert "vydumannyj" not in text and "SECRET" not in text


async def test_resume_remembers_start_even_without_events(make_client, server) -> None:
    start_from(server, "10")
    async with make_client() as client:
        await collect(client, resume=True)
    server.requests.clear()
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(EVENTS, samples.page(samples.event("11"), next_cursor="11"))
    async with make_client() as client:
        assert await collect(client, resume=True) == ["11"]
    assert after(server) == ["10"]


async def test_resume_works_without_writable_folder(client, server, monkeypatch, caplog) -> None:
    def no_home():
        raise RuntimeError

    monkeypatch.setattr("aiofunpay.storage.user_data_dir", no_home)
    start_from(server)
    server.add(RUNNER, samples.runner(True, "t1"), samples.runner(True, "t2"))
    server.add(
        EVENTS,
        samples.page(samples.event("1"), next_cursor="1"),
        samples.page(samples.event("2"), next_cursor="2"),
    )
    assert await collect(client, resume=True) == ["1", "2"]
    assert after(server) == [None, "0", "1"]
    assert "Продолжаю работать" in caplog.text


async def test_place_is_saved_only_after_whole_page_is_processed(client, server) -> None:
    storage = DictStorage(_1="0")
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(EVENTS, samples.page(samples.event("1"), samples.event("2"), next_cursor="2"))
    seen = []
    with pytest.raises(StopServer):
        async for event in client.listen_events(storage=storage):
            seen.append((event.cursor, storage.places[1]))
    assert seen == [("1", "0"), ("2", "0")]
    assert storage.places == {1: "2"}


async def test_crash_in_handler_repeats_page_after_restart(make_client, server, tmp_path) -> None:
    path = tmp_path / "place.json"
    await FileCursorStorage(path).save(1, "0")
    server.add(RUNNER, samples.runner(True, "t1"))
    first = samples.page(samples.event("1"), next_cursor="1", has_more=True)
    second = samples.page(samples.event("2"), samples.event("3"), next_cursor="3")
    server.add(EVENTS, first, second)
    async with make_client() as client:
        with pytest.raises(ZeroDivisionError):
            async for event in client.listen_events(storage=FileCursorStorage(path)):
                if event.cursor == "3":
                    raise ZeroDivisionError
    assert await FileCursorStorage(path).load(1) == "1"

    server.requests.clear()
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(EVENTS, second)
    async with make_client() as client:
        assert await collect(client, storage=FileCursorStorage(path)) == ["2", "3"]
    assert after(server) == ["1"]


async def test_own_storage_failure_is_reported(client, server) -> None:
    class Broken(DictStorage):
        async def save(self, user_id: int, cursor: str) -> None:
            raise StorageError("нет места")

    start_from(server)
    with pytest.raises(StorageError):
        async for _ in client.listen_events(storage=Broken()):
            pass


# --- Остановка ---


@pytest.fixture
def endless_pause(server, make_client):
    """Клиент, у которого пауза между проверками никогда не кончается сама."""
    client = make_client()
    paused = asyncio.Event()

    async def pause(seconds: float) -> None:
        paused.set()
        await asyncio.sleep(3600)

    client._backoff.sleep = pause
    start_from(server)
    server.defaults[RUNNER] = samples.runner()
    return client, paused


async def read_all(client) -> str:
    async for _ in client.listen_events():
        pass
    return "цикл закончился"


async def test_closing_client_ends_loop(endless_pause) -> None:
    client, paused = endless_pause
    async with asyncio.timeout(5):
        async with client:
            task = asyncio.create_task(read_all(client))
            await paused.wait()
        assert await task == "цикл закончился"


async def test_closing_client_during_request_ends_loop(make_client, server) -> None:
    started = asyncio.Event()

    async def hang(request: httpx.Request) -> httpx.Response:
        started.set()
        await asyncio.sleep(3600)
        raise AssertionError

    server.handle = hang
    client = make_client()
    async with asyncio.timeout(5):
        async with client:
            task = asyncio.create_task(read_all(client))
            await started.wait()
        assert await task == "цикл закончился"


async def test_cancelling_task_stops_loop_and_keeps_client_usable(endless_pause) -> None:
    client, paused = endless_pause
    async with asyncio.timeout(5):
        async with client:
            task = asyncio.create_task(read_all(client))
            await paused.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert asyncio.all_tasks() == {asyncio.current_task()}
            assert (await client.get_account()).user_id == 1


async def test_unopened_client_is_an_error(make_client) -> None:
    with pytest.raises(RuntimeError, match="async with"):
        await read_all(make_client())


async def test_other_calls_work_while_event_is_processed(client, server) -> None:
    start_from(server)
    server.add(RUNNER, samples.runner(True, "t1"))
    server.add(EVENTS, samples.page(samples.event("1"), next_cursor="1"))
    server.add("/api/orders/get", samples.ok({"UID1": samples.lot_order(order_uid="UID1")}))
    with pytest.raises(StopServer):
        async for event in client.listen_events():
            assert (await client.get_order(event.order.order_uid)).status == "paid"


def test_zero_pause_is_rejected(make_client) -> None:
    with pytest.raises(ValueError):
        make_client().listen_events(poll_interval=0)
