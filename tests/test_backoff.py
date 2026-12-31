import pytest

from aiofunpay import Backoff


def test_pause_doubles_from_5_seconds_to_5_minutes() -> None:
    backoff = Backoff(rng=lambda: 0.0)
    assert [backoff.delay_for(n) for n in range(1, 9)] == [5, 10, 20, 40, 80, 160, 300, 300]


def test_spread_is_small() -> None:
    assert Backoff(rng=lambda: 1.0).delay_for(1) == pytest.approx(5.5)


def test_thousands_of_failures_do_not_overflow() -> None:
    assert Backoff(rng=lambda: 0.0).delay_for(5000) == 300


async def test_wait_only_after_failure(fake_time) -> None:
    backoff = Backoff(sleep=fake_time.sleep, clock=fake_time.clock, rng=lambda: 0.0)
    await backoff.wait()
    assert fake_time.sleeps == []
    backoff.register_failure()
    await backoff.wait()
    assert fake_time.sleeps == [5]
    backoff.register_success()
    backoff.register_failure()
    await backoff.wait()
    assert fake_time.sleeps == [5, 5]  # после успеха счёт начинается заново


def test_bad_settings_are_rejected() -> None:
    with pytest.raises(ValueError):
        Backoff(initial=0)
    with pytest.raises(ValueError):
        Backoff(spread=-1)
