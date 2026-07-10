from stock_tracker.ui.vibe import FORTUNES, fortune_for, vibe_bar, vibe_label


def test_vibe_label():
    assert vibe_label(3, 1) == ("🐂", "Bullish")
    assert vibe_label(1, 3) == ("🐻", "Bearish")
    assert vibe_label(2, 2) == ("🦀", "Crab market")


def test_vibe_bar_proportions():
    assert vibe_bar(4, 0, width=8) == "🟩" * 8
    assert vibe_bar(0, 4, width=8) == "🟥" * 8
    bar = vibe_bar(2, 2, width=8)
    assert bar.count("🟩") == 4 and bar.count("🟥") == 4
    assert vibe_bar(0, 0, width=4) == "⬜" * 4  # no data


def test_fortune_rotates_on_interval():
    assert fortune_for(0.0, interval=30.0) == FORTUNES[0]
    assert fortune_for(30.0, interval=30.0) == FORTUNES[1]
    assert fortune_for(29.0, interval=30.0) == FORTUNES[0]
    # wraps around
    assert fortune_for(30.0 * len(FORTUNES), interval=30.0) == FORTUNES[0]
