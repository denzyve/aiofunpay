from datetime import UTC, datetime
from decimal import Decimal

import pytest
import samples

from aiofunpay import EventType, OrderStatus
from aiofunpay.models import (
    Account,
    ChipTypeData,
    EventsPage,
    LotTypeData,
    Order,
    UnknownTypeData,
)


def test_account() -> None:
    account = Account.model_validate(samples.account()["data"])
    assert account.rating == 4.9
    assert account.balances["USD"].amount == Decimal("105.20")
    assert account.balances["RUB"].amount == Decimal("-0.10")
    assert account.created_at == datetime(2015, 6, 8, 10, 21, 30, tzinfo=UTC)


def test_banned_account_has_nulls() -> None:
    account = Account.model_validate(samples.banned_account()["data"])
    assert account.banned
    assert account.ban.expires_at is None
    assert (account.currency, account.is_seller, account.balances) == (None, None, None)
    assert (account.deal, account.rating, account.avatar) == (None, None, None)


def test_unknown_fields_and_values_are_accepted() -> None:
    raw = samples.account(novelty={"x": 1}, currency="GBP", locale="de")["data"]
    account = Account.model_validate(raw)
    assert (account.currency, account.locale) == ("GBP", "de")
    assert not hasattr(account, "novelty")
    ban = samples.banned_account(reason="new_reason")["data"]
    assert Account.model_validate(ban).ban.reason == "new_reason"


@pytest.mark.parametrize("status", list(OrderStatus))
def test_all_order_statuses(status) -> None:
    assert Order.model_validate(samples.lot_order(status=status.value)).status is status


def test_statuses_match_specification() -> None:
    assert set(OrderStatus) == {"unpaid", "paid", "closed", "refunded", "partially_refunded"}


def test_order_with_unknown_values() -> None:
    order = Order.model_validate(
        samples.lot_order(
            status="frozen", role="agent", section={"type_id": "gift", "local_id": 1}
        )
    )
    assert (order.status, order.role, order.section.type_id) == ("frozen", "agent", "gift")


def test_lot_and_chip_data() -> None:
    lot = Order.model_validate(samples.lot_order())
    assert isinstance(lot.type_data, LotTypeData)
    assert lot.amount == Decimal("59.99")
    fields = lot.type_data.fields
    assert fields["level"].value == 99
    assert fields["race"].value == "Elf"
    assert fields["class"].value["ru"] == "Гладиатор"
    assert lot.type_data.secrets[0].value.get_secret_value() == "SECRET-LOGIN:PASSWORD"

    chip = Order.model_validate(samples.chip_order())
    assert isinstance(chip.type_data, ChipTypeData)
    assert chip.type_data.amount == Decimal("618.86")
    assert chip.type_data.side.side_id == 7


def test_order_without_expansions() -> None:
    raw = samples.lot_order(game={"game_id": 1}, buyer={"user_id": 2}, seller={"user_id": 1})
    for key in ("review", "description", "type_data"):
        del raw[key]
    order = Order.model_validate(raw)
    assert (order.review, order.description, order.type_data) == (None, None, None)
    assert order.buyer.name is None


def test_unknown_type_data_does_not_reject_order_or_leak() -> None:
    order = Order.model_validate(samples.lot_order(type_data={"key": "SECRET-GIFT"}))
    assert isinstance(order.type_data, UnknownTypeData)
    assert order.type_data.raw == {"key": "SECRET-GIFT"}
    assert "SECRET" not in repr(order)


def test_empty_php_list_instead_of_map() -> None:
    assert Account.model_validate(samples.account(balances=[])["data"]).balances == {}


def test_unknown_event_of_any_shape_is_accepted() -> None:
    raw = samples.page(
        samples.event("1", "chat.new", order=["что-то", "другое"]),
        samples.event("2"),
        next_cursor="2",
    )
    first, second = EventsPage.model_validate(raw["data"]).events
    assert (first.type, first.order) == ("chat.new", None)
    assert second.type is EventType.ORDER_PAID


def test_secrets_are_hidden_in_repr_and_str() -> None:
    account = Account.model_validate(samples.account()["data"])
    order = Order.model_validate(samples.lot_order())
    for item in (account, account.session, order, order.type_data):
        assert "SECRET" not in repr(item) + str(item)
    assert "SECRET" not in account.model_dump_json() + order.model_dump_json()
    assert account.session.csrf_token.get_secret_value() == "SECRET-CSRF"
