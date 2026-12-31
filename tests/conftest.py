"""Общие заготовки: поддельное время и поддельный FunPay. Настоящая сеть не используется."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from aiofunpay import Backoff, FunPayClient

GOLDEN_KEY = "vydumannyj-klyuch-123"


class FakeTime:
    """Часы, которые идут, только когда программа «спит»."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 3))
        self.now += seconds
        await asyncio.sleep(0)


class StopServer(Exception):
    """Заготовленные ответы кончились: останавливает бесконечное чтение."""


class FakeFunPay:
    """Отвечает заготовленными ответами и запоминает запросы."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: dict[str, list[Any]] = {}
        #: Что ответить, когда очередь пути пуста.
        self.defaults: dict[str, Any] = {}
        self.on_request: Callable[[httpx.Request], None] | None = None

    def add(self, path: str, *answers: Any) -> None:
        self.answers.setdefault(path, []).extend(answers)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        self.requests.append(request)
        if self.on_request:
            self.on_request(request)
        path = request.url.path
        if self.answers.get(path):
            answer = self.answers[path].pop(0)
        elif path in self.defaults:
            answer = self.defaults[path]
        else:
            raise StopServer(path)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def to(self, path: str) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.path == path]

    def runner_objects(self) -> list[dict[str, Any]]:
        result = []
        for request in self.to("/runner/"):
            form = parse_qs(request.content.decode(), keep_blank_values=True)
            assert set(form) == {"objects"}
            [item] = json.loads(form["objects"][0])
            result.append(item)
        return result


@pytest.fixture(autouse=True)
def user_folder(tmp_path_factory, monkeypatch):
    """Подменяет папку данных: тесты не должны трогать настоящую."""
    folder = tmp_path_factory.mktemp("user")
    for name in ("LOCALAPPDATA", "XDG_DATA_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(folder))
    return folder


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def server() -> FakeFunPay:
    return FakeFunPay()


@pytest.fixture
def make_client(server: FakeFunPay, fake_time: FakeTime) -> Callable[..., FunPayClient]:
    def make(**options: Any) -> FunPayClient:
        options.setdefault("client_name", "TestBot/1.0")
        backoff = Backoff(sleep=fake_time.sleep, clock=fake_time.clock, rng=lambda: 0.0)
        return FunPayClient(
            GOLDEN_KEY,
            backoff=backoff,
            transport=httpx.MockTransport(server.handle),
            **options,
        )

    return make


@pytest.fixture
async def client(make_client: Callable[..., FunPayClient]) -> Any:
    async with make_client() as funpay:
        yield funpay
