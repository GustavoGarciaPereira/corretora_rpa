from __future__ import annotations

from corretor.interfaces.web.login_rate_limit import LoginRateLimiter


def test_rate_limiter_bloqueia_apos_max_e_libera_com_janela() -> None:
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60)

    assert limiter.retry_after("cliente", now=100.0) == 0
    assert limiter.record_failure("cliente", now=100.0) == 0
    assert limiter.record_failure("cliente", now=110.0) == 0
    assert limiter.retry_after("cliente", now=115.0) == 0
    assert limiter.record_failure("cliente", now=120.0) == 40
    assert limiter.retry_after("cliente", now=125.0) == 35
    assert limiter.retry_after("cliente", now=160.0) == 0
    assert limiter.retry_after("outro-cliente", now=125.0) == 0


def test_rate_limiter_reset_libera_cliente() -> None:
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=300)

    limiter.record_failure("cliente", now=10.0)
    assert limiter.record_failure("cliente", now=20.0) > 0
    assert limiter.retry_after("cliente", now=25.0) > 0

    limiter.reset("cliente")

    assert limiter.retry_after("cliente", now=25.0) == 0
