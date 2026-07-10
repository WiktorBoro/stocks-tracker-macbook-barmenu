from stock_tracker.ui.flash import FlashTracker


def test_no_flash_on_first_sighting():
    ft = FlashTracker(duration=1.0)
    ft.observe("k", 100.0, ts=1.0, now=0.0)
    assert ft.flash_dir("k", 0.0) == 0


def test_flash_up_then_expires():
    ft = FlashTracker(duration=1.0)
    ft.observe("k", 100.0, ts=1.0, now=0.0)     # baseline
    ft.observe("k", 101.0, ts=2.0, now=10.0)    # price up on a new fetch
    assert ft.flash_dir("k", 10.0) == 1
    assert ft.flash_dir("k", 10.5) == 1
    assert ft.flash_dir("k", 11.5) == 0         # expired after `duration`


def test_flash_down():
    ft = FlashTracker(duration=1.0)
    ft.observe("k", 100.0, ts=1.0, now=0.0)
    ft.observe("k", 99.0, ts=2.0, now=5.0)
    assert ft.flash_dir("k", 5.0) == -1


def test_no_flash_when_price_unchanged():
    ft = FlashTracker(duration=1.0)
    ft.observe("k", 100.0, ts=1.0, now=0.0)
    ft.observe("k", 100.0, ts=2.0, now=5.0)     # new fetch, same price
    assert ft.flash_dir("k", 5.0) == 0


def test_no_flash_when_timestamp_unchanged():
    ft = FlashTracker(duration=1.0)
    ft.observe("k", 100.0, ts=1.0, now=0.0)
    ft.observe("k", 105.0, ts=1.0, now=5.0)     # same ts → not a new fetch, ignore
    assert ft.flash_dir("k", 5.0) == 0
