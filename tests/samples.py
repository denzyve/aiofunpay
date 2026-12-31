"""Вымышленные ответы, построенные по образцу спецификации."""

from __future__ import annotations

from typing import Any


def ok(data: Any) -> dict[str, Any]:
    return {"status": "SUCCESS", "data": data}


def account(**changes: Any) -> dict[str, Any]:
    data = {
        "user_id": 1,
        "username": "Dipper",
        "avatar": {"small_url": "https://example.test/s.jpg", "large_url": "https://example.test/l.jpg"},
        "locale": "en",
        "created_at": "2015-06-08T10:21:30Z",
        "rating": 4.9,
        "review_count": 1520,
        "currency": "USD",
        "is_seller": True,
        "balances": {"USD": {"amount": "105.20"}, "RUB": {"amount": "-0.10"}},
        "deal": {"balances": {"RUB": {"amount": "0.00"}}},
        "banned": False,
        "ban": None,
        "session": {
            "csrf_token": "SECRET-CSRF",
            "logout_url": "https://funpay.com/en/account/logout?token=SECRET-LOGOUT",
        },
    }
    return ok(data | changes)


def banned_account(**ban: Any) -> dict[str, Any]:
    details = {"expires_at": None, "reason": "contact_sharing", "comment": None}
    return account(
        avatar=None,
        rating=None,
        currency=None,
        is_seller=None,
        balances=None,
        deal=None,
        banned=True,
        ban=details | ban,
    )


def lot_order(**changes: Any) -> dict[str, Any]:
    order = {
        "order_uid": "SFY4T8J7",
        "game": {"game_id": 1, "name": "Sample Kingdom"},
        "section": {"type_id": "lot", "local_id": 8},
        "buyer": {"user_id": 2, "name": "Admin"},
        "seller": {"user_id": 1, "name": "Dipper"},
        "currency": "USD",
        "amount": "59.99",
        "created_at": "2026-02-24T15:30:00Z",
        "paid_at": "2026-02-24T15:30:00Z",
        "closed_at": None,
        "refunded_at": None,
        "partially_refunded_at": None,
        "status": "paid",
        "role": "seller",
        "chat": {"node_name": "users-1-2"},
        "review": {"text": "Thank you!", "rating": 5, "reply": None, "hidden": False},
        "description": "North, Gladiator",
        "type_data": {
            "node": {"node_id": 8, "name": "Accounts"},
            "offer_id": 1250,
            "fields": {
                "level": {"field_type_id": "int", "name": "Level", "value": 99},
                "race": {"field_type_id": "select", "name": "Race", "value": "Elf"},
                "class": {
                    "field_type_id": "str",
                    "name": "Class",
                    "value": {"en": "Gladiator", "ru": "Гладиатор"},
                },
            },
            "amount": "1",
            "player": "",
            "auto_delivery": True,
            "secrets": [{"value": "SECRET-LOGIN:PASSWORD"}],
            "server": {"server_id": 4, "name": "North"},
            "side": None,
        },
    }
    return order | changes


def chip_order(**changes: Any) -> dict[str, Any]:
    type_data = {
        "chip": {"chip_id": 1, "name": "Coins"},
        "amount": "618.86",
        "player": "Dipper",
        "server": None,
        "side": {"side_id": 7, "name": "West"},
    }
    base = lot_order(order_uid="ENHZGW8Q", section={"type_id": "chip", "local_id": 1})
    return base | {"type_data": type_data, "review": None} | changes


def event(cursor: str, type_: str = "order.paid", **changes: Any) -> dict[str, Any]:
    data = {
        "cursor": cursor,
        "type": type_,
        "created_at": "2026-02-24T15:38:14Z",
        "order": {"order_uid": f"UID{cursor}", "role": "seller"},
    }
    return data | changes


def page(
    *events: dict[str, Any], next_cursor: str, has_more: bool = False, expired: bool = False
) -> dict[str, Any]:
    return ok(
        {
            "events": list(events),
            "next_cursor": next_cursor,
            "has_more": has_more,
            "cursor_expired": expired,
        }
    )


def runner(data: Any = None, tag: str = "", user_id: Any = 1) -> dict[str, Any]:
    """Ответ Runner. Без аргументов: изменений нет."""
    if data is None:
        return {"objects": [], "response": False}
    return {
        "objects": [{"type": "events", "id": user_id, "tag": tag, "data": data}],
        "response": False,
    }
