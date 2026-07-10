import stock_tracker.providers.ratelimit as rl
from stock_tracker.providers.ratelimit import RateLimitGate


def _fake_clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(rl.time, "monotonic", lambda: now[0])
    return now


def test_gate_blocks_then_recovers(monkeypatch):
    clock = _fake_clock(monkeypatch)
    g = RateLimitGate(base_cooldown=10.0, max_cooldown=100.0)
    assert g.allowed()
    g.note_throttled()
    assert not g.allowed()
    clock[0] += 11
    assert g.allowed()


def test_gate_exponential_backoff(monkeypatch):
    _fake_clock(monkeypatch)
    g = RateLimitGate(base_cooldown=10.0, max_cooldown=1000.0)
    g.note_throttled()
    assert g.retry_after() == 10.0
    g.note_throttled()
    assert g.retry_after() == 20.0
    g.note_throttled()
    assert g.retry_after() == 40.0


def test_gate_success_resets_streak(monkeypatch):
    _fake_clock(monkeypatch)
    g = RateLimitGate(base_cooldown=10.0)
    g.note_throttled()
    g.note_throttled()
    g.note_success()
    assert g.allowed()
    g.note_throttled()
    assert g.retry_after() == 10.0  # back to base after a success


def test_gate_honors_retry_after(monkeypatch):
    _fake_clock(monkeypatch)
    g = RateLimitGate()
    g.note_throttled(retry_after=42.0)
    assert g.retry_after() == 42.0


def test_gate_ignores_stale_success(monkeypatch):
    _fake_clock(monkeypatch)
    g = RateLimitGate(base_cooldown=10.0)
    gen = g.generation()          # snapshot before a would-be request
    g.note_throttled()            # a concurrent thread gets 429 → gate closed
    assert not g.allowed()
    g.note_success(gen)           # stale success from before the throttle
    assert not g.allowed()        # cooldown must be preserved
    g.note_success(g.generation())  # a fresh success may clear it
    assert g.allowed()
