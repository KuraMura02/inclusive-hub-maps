from app.ratelimit import RateLimiter


def test_sliding_window():
    rl = RateLimiter()
    assert rl.allow("k", 2, now=100.0)
    assert rl.allow("k", 2, now=100.5)
    assert not rl.allow("k", 2, now=101.0)   # 3rd within window rejected
    assert rl.allow("k", 2, now=161.1)       # old hits expired
    assert rl.allow("other", 2, now=101.0)   # separate key


def test_unlimited():
    rl = RateLimiter()
    for _ in range(100):
        assert rl.allow("k", 0)
