from payments.messaging.retry import DeadLetter, Retry, RetryPolicy

POLICY = RetryPolicy(max_attempts=3, base_delay_ms=2000)


def test_retries_until_max_attempts_then_dead_letters() -> None:
    assert POLICY.next_step(1) == Retry("payments.new.retry.1", next_attempt=2)
    assert POLICY.next_step(2) == Retry("payments.new.retry.2", next_attempt=3)
    assert POLICY.next_step(3) == DeadLetter()


def test_delays_grow_exponentially() -> None:
    assert [POLICY.delay_ms(a) for a in POLICY.retried_attempts()] == [2000, 4000]


def test_single_attempt_policy_never_retries() -> None:
    policy = RetryPolicy(max_attempts=1, base_delay_ms=100)

    assert list(policy.retried_attempts()) == []
    assert policy.next_step(1) == DeadLetter()
