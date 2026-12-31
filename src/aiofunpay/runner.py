"""Runner: дешёвый способ узнать, появилось ли что-то новое в ленте событий."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .errors import ApiError
from .transport import Transport


@dataclass(frozen=True)
class EventsUpdate:
    """Ответ Runner об объекте ``events``."""

    tag: str
    #: ``True``: пора читать ленту. ``False``: нужно проверить аккаунт.
    data: Any


async def poll_events(
    transport: Transport, user_id: int, tag: str, *, attempts: int | None
) -> EventsUpdate | None:
    """Спрашивает Runner о новых событиях. ``None`` означает, что изменений нет."""

    def parse(payload: Any) -> EventsUpdate | None:
        objects = payload.get("objects") if isinstance(payload, dict) else None
        if not isinstance(objects, list):
            raise ApiError("Непонятный ответ Runner: нет списка objects.", status_code=200)
        for item in objects:
            if (
                isinstance(item, dict)
                and item.get("type") == "events"
                and str(item.get("id")) == str(user_id)
            ):
                new_tag = item.get("tag")
                return EventsUpdate("" if new_tag is None else str(new_tag), item.get("data"))
        return None

    objects = [{"type": "events", "id": user_id, "tag": tag}]
    return await transport.request(
        "POST",
        "/runner/",
        parse,
        attempts=attempts,
        headers={"X-Requested-With": "XMLHttpRequest"},
        data={"objects": json.dumps(objects)},
    )
