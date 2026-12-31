import asyncio
import json
import os
import threading
from pathlib import Path

import pytest

from aiofunpay import FileCursorStorage, StorageError
from aiofunpay import storage as storage_module
from aiofunpay.storage import ResumeStorage, user_data_dir


async def test_cursors_are_separate_for_each_account(tmp_path) -> None:
    storage = FileCursorStorage(tmp_path / "папка" / "place.json")
    assert await storage.load(1) is None
    await storage.save(1, "a")
    await storage.save(2, "b")
    await storage.save(1, "c")
    assert await storage.load(1) == "c"
    assert await storage.load(2) == "b"


async def test_file_survives_restart_and_leaves_no_temp_files(tmp_path) -> None:
    path = tmp_path / "place.json"
    await FileCursorStorage(path).save(1, "77")
    assert await FileCursorStorage(path).load(1) == "77"
    assert os.listdir(tmp_path) == ["place.json"]


async def test_failed_write_keeps_old_file(tmp_path, monkeypatch) -> None:
    storage = FileCursorStorage(tmp_path / "place.json")
    await storage.save(1, "old")

    def broken(*args):
        raise OSError("диск переполнен")

    monkeypatch.setattr("aiofunpay.storage.os.replace", broken)
    with pytest.raises(StorageError):
        await storage.save(1, "new")
    assert await storage.load(1) == "old"
    assert os.listdir(tmp_path) == ["place.json"]


async def test_briefly_locked_file_is_retried(tmp_path, monkeypatch) -> None:
    storage = FileCursorStorage(tmp_path / "place.json")
    real, calls = os.replace, []

    def busy_once(*args):
        calls.append(args)
        if len(calls) == 1:
            raise PermissionError
        real(*args)

    monkeypatch.setattr("aiofunpay.storage.os.replace", busy_once)
    await storage.save(1, "x")
    assert await storage.load(1) == "x"


@pytest.mark.parametrize("content", ["{", "[]", '{"1": 5}'])
async def test_damaged_file_is_reported(tmp_path, content) -> None:
    path = tmp_path / "place.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(StorageError, match="повреждён"):
        await FileCursorStorage(path).load(1)


async def test_disk_work_happens_outside_event_loop_thread(tmp_path, monkeypatch) -> None:
    storage = FileCursorStorage(tmp_path / "place.json")
    threads = []
    original = storage._read
    monkeypatch.setattr(
        storage, "_read", lambda: (threads.append(threading.get_ident()), original())[1]
    )
    await storage.save(1, "x")
    await storage.load(1)
    assert len(threads) == 2
    assert threading.get_ident() not in threads


async def test_parallel_saves_do_not_lose_accounts(tmp_path) -> None:
    storage = FileCursorStorage(tmp_path / "place.json")
    await asyncio.gather(*(storage.save(n, str(n)) for n in range(20)))
    assert [await storage.load(n) for n in range(20)] == [str(n) for n in range(20)]


# --- resume=True ---


async def test_resume_file_is_separate_for_app_and_account(user_folder) -> None:
    await ResumeStorage("MyApp").save(1, "a")
    await ResumeStorage("MyApp").save(2, "b")
    await ResumeStorage("Other").save(1, "c")
    assert await ResumeStorage("MyApp").load(1) == "a"
    assert await ResumeStorage("MyApp").load(2) == "b"
    assert await ResumeStorage("Other").load(1) == "c"
    files = {path.name: path for path in user_folder.rglob("*.json")}
    assert set(files) == {"MyApp_1.json", "MyApp_2.json", "Other_1.json"}
    assert json.loads(files["MyApp_1.json"].read_text()) == {"1": "a"}


@pytest.mark.parametrize("name", ["..", "CON", 'a:b*c?"<>|', "..\\..\\x"])
async def test_strange_app_name_stays_inside_folder(user_folder, name) -> None:
    await ResumeStorage(name).save(1, "x")
    assert await ResumeStorage(name).load(1) == "x"
    [path] = [item for item in user_folder.rglob("*") if item.is_file()]
    assert path.parent == user_data_dir() / "aiofunpay"


async def test_unwritable_folder_gives_one_warning(user_folder, monkeypatch, caplog) -> None:
    blocker = user_folder / "file"
    blocker.write_text("это файл, а не папка", encoding="utf-8")
    monkeypatch.setattr(storage_module, "user_data_dir", lambda: blocker)
    storage = ResumeStorage("MyApp")
    await storage.save(1, "a")
    await storage.save(1, "b")
    assert caplog.text.count("Продолжаю работать") == 1


async def test_no_home_folder(monkeypatch, caplog) -> None:
    def no_home() -> Path:
        raise RuntimeError

    monkeypatch.setattr(storage_module, "user_data_dir", no_home)
    storage = ResumeStorage("MyApp")
    assert await storage.load(1) is None
    await storage.save(1, "a")
    assert "домашнюю папку" in caplog.text


async def test_damaged_resume_file_is_replaced(user_folder, caplog) -> None:
    await ResumeStorage("MyApp").save(1, "a")
    [path] = user_folder.rglob("*.json")
    path.write_text("{")
    storage = ResumeStorage("MyApp")
    assert await storage.load(1) is None
    assert "повреждён" in caplog.text
    await storage.save(1, "b")
    assert await ResumeStorage("MyApp").load(1) == "b"


@pytest.mark.parametrize(
    ("platform", "variable", "default"),
    [
        ("win32", "LOCALAPPDATA", "AppData/Local"),
        ("linux", "XDG_DATA_HOME", ".local/share"),
        ("darwin", None, "Library/Application Support"),
    ],
)
def test_standard_folders(monkeypatch, tmp_path, platform, variable, default) -> None:
    monkeypatch.setattr(storage_module.sys, "platform", platform)
    monkeypatch.setattr(storage_module.Path, "home", lambda: tmp_path)
    if variable:
        monkeypatch.setenv(variable, str(tmp_path / "своя"))
        assert user_data_dir() == tmp_path / "своя"
        monkeypatch.delenv(variable)
    assert user_data_dir() == tmp_path / default
