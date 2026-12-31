"""Модели ответа /account/get."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import Field, SecretStr

from ._base import CurrencyValue, JsonMap, LocaleValue, Model


class BanReason(StrEnum):
    BUYER_COMPLAINT = "buyer_complaint"
    CONTACT_SHARING = "contact_sharing"
    RELATED_ACCOUNT_BUYER_COMPLAINT = "related_account_buyer_complaint"
    RELATED_ACCOUNT_ISSUE = "related_account_issue"
    EARLY_CONFIRMATION_REQUEST = "early_confirmation_request"
    SUSPICIOUS_ACTIVITY = "suspicious_activity"
    OFF_PLATFORM_SALE = "off_platform_sale"
    BARTER = "barter"
    ILLEGALLY_OBTAINED_GOODS = "illegally_obtained_goods"
    INVALID_OFFER = "invalid_offer"
    OFFER_LISTING_VIOLATION = "offer_listing_violation"
    SUSPICIOUS_PAYMENT = "suspicious_payment"
    CHAT_SPAM = "chat_spam"
    UNAUTHORIZED_ACCOUNT_ACCESS = "unauthorized_account_access"
    TOXICITY = "toxicity"
    REVIEW_ABUSE = "review_abuse"
    UNSPECIFIED = "unspecified"


class Avatar(Model):
    small_url: str
    large_url: str


class Balance(Model):
    #: Сумма может быть отрицательной.
    amount: Decimal


class AccountDeal(Model):
    balances: JsonMap[Balance]


class Ban(Model):
    #: ``None`` означает бессрочную блокировку.
    expires_at: datetime | None = None
    reason: Annotated[BanReason | str, Field(union_mode="left_to_right")]
    comment: str | None = None


class CurrentSession(Model):
    """Секреты сессии. При печати скрыты, значение даёт ``.get_secret_value()``."""

    csrf_token: SecretStr
    logout_url: SecretStr


class Account(Model):
    """Аккаунт. У заблокированного многие поля равны ``None``."""

    user_id: int
    username: str
    avatar: Avatar | None = None
    locale: LocaleValue
    created_at: datetime
    rating: float | None = None
    review_count: int
    currency: CurrencyValue | None = None
    is_seller: bool | None = None
    balances: JsonMap[Balance] | None = None
    deal: AccountDeal | None = None
    banned: bool
    ban: Ban | None = None
    session: CurrentSession
