import pytest

from stock_tracker.ui.odometer import Odometer


def test_first_value_is_the_price():
    od = Odometer(duration=1.0)
    assert od.value("k", 100.0, now=0.0) == 100.0


def test_unchanged_price_stays():
    od = Odometer(duration=1.0)
    od.value("k", 100.0, now=0.0)
    assert od.value("k", 100.0, now=0.5) == 100.0


def test_rolls_from_old_to_new():
    od = Odometer(duration=1.0)
    od.value("k", 100.0, now=0.0)
    # New target at t=0.5 → starts rolling from 100 toward 110.
    assert od.value("k", 110.0, now=0.5) == pytest.approx(100.0)   # progress 0
    mid = od.value("k", 110.0, now=1.0)                            # halfway
    assert 100.0 < mid < 110.0
    assert od.value("k", 110.0, now=1.6) == pytest.approx(110.0)   # past duration → settled


def test_zero_duration_snaps():
    od = Odometer(duration=0.0)
    od.value("k", 100.0, now=0.0)
    assert od.value("k", 200.0, now=0.0) == 200.0
