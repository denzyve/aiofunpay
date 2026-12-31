"""Хранение места в ленте событий между запусками программы.

Нужно только тем, кто включил ``resume=True`` или передал своё хранилище.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from .errors import StorageError

logger = logging.getLogger("aiofunpay")


class CursorStorage(Protocol):
    """Что должно уметь своё хранилище, например поверх базы данных.

    Курсор — это непрозрачная строка FunPay, которая обозначает место в ленте событий.
    """

    async def load(self, user_id: int) -> str | None:
        """Возвращает сохранённый курсор аккаунта или ``None``."""
        ...

    async def save(self, user_id: int, cursor: str) -> None:
        """Надёжно сохраняет курсор аккаунта."""
        ...


class _DamagedFileError(StorageError):
    pass


class FileCursorStorage:
    """Хранит место в ленте в выбранном вами JSON-файле, отдельно для каждого аккаунта.

    Работа с диском идёт в отдельном потоке, поэтому программа не замирает.
    Одним файлом должна пользоваться только одна запущенная программа.
    """

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    async def load(self, user_id: int) -> str | None:
        return await asyncio.to_thread(self._load, user_id)

    async def save(self, user_id: int, cursor: str) -> None:
        await asyncio.to_thread(self._save, user_id, cursor)

    def _load(self, user_id: int) -> str | None:
        with self._lock:
            return self._read().get(str(user_id))

    def _save(self, user_id: int, cursor: str) -> None:
        with self._lock:
            try:
                cursors = self._read()
            except _DamagedFileError:
                cursors = {}  # о повреждении уже сообщил load
            cursors[str(user_id)] = cursor
            try:
                self._write(cursors)
            except OSError as exc:
                raise StorageError(f"Не удалось записать файл {self._path}: {exc}") from exc

    def _read(self) -> dict[str, str]:
        try:
            content = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise StorageError(f"Не удалось прочитать файл {self._path}: {exc}") from exc
        except ValueError:
            content = None
        if not isinstance(content, dict) or not all(isinstance(v, str) for v in content.values()):
            # Молча начать с чистого листа нельзя: бот незаметно пропустил бы события.
            raise _DamagedFileError(
                f"Файл {self._path} повреждён. Если удалить его, "
                "события начнут приходить с текущего момента."
            )
        return content

    def _write(self, cursors: dict[str, str]) -> None:
        """Пишет во временный файл и подменяет им старый.

        Если программа упадёт посреди записи, старый файл останется целым.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            dir=self._path.parent, prefix=f"{self._path.name}.", suffix=".cursor.tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(cursors, file, ensure_ascii=False, indent=2)
                file.flush()
                os.fsync(file.fileno())
            self._replace(temp_name)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise

    def _replace(self, temp_name: str) -> None:
        # В Windows антивирус может на мгновение занять файл, поэтому пробуем несколько раз.
        # time.sleep здесь безопасен: код выполняется в отдельном потоке.
        for _ in range(4):
            try:
                os.replace(temp_name, self._path)
                return
            except PermissionError:
                time.sleep(0.05)
        os.replace(temp_name, self._path)


class ResumeStorage:
    """Хранилище для ``resume=True``: файл в стандартной папке данных пользователя.

    Если с файлом что-то не так, пишет предупреждение и не мешает программе работать.
    """

    def __init__(self, app_name: str) -> None:
        self._app_name = app_name
        self._warned = False

    async def load(self, user_id: int) -> str | None:
        try:
            return await self._file(user_id).load(user_id)
        except StorageError as exc:
            logger.warning(
                "%s Не знаю, где остановился прошлый запуск, начинаю с текущего момента.", exc
            )
            return None

    async def save(self, user_id: int, cursor: str) -> None:
        try:
            await self._file(user_id).save(user_id, cursor)
        except StorageError as exc:
            if not self._warned:
                self._warned = True
                logger.warning(
                    "%s Продолжаю работать, но после перезапуска "
                    "события за время простоя не придут.",
                    exc,
                )
        else:
            self._warned = False

    def _file(self, user_id: int) -> FileCursorStorage:
        # quote заменяет символы, недопустимые в именах файлов.
        name = f"{quote(self._app_name, safe='')}_{user_id}.json"
        try:
            return FileCursorStorage(user_data_dir() / "aiofunpay" / name)
        except RuntimeError:
            raise StorageError("Не удалось найти домашнюю папку пользователя.") from None


def user_data_dir() -> Path:
    """Стандартная папка данных пользователя в Windows, macOS и Linux."""
    if sys.platform == "win32":
        variable, default = "LOCALAPPDATA", "AppData/Local"
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    else:
        variable, default = "XDG_DATA_HOME", ".local/share"
    configured = Path(os.environ.get(variable, ""))
    return configured if configured.is_absolute() else Path.home() / default
