from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import fakeredis
from redis.exceptions import ConnectionError

from app.services.tailor.quota import Limits, ProviderBudget, pacific_day


def test_atomic_scope_reservation_and_independent_owner_budget():
    redis = fakeredis.FakeRedis()
    quota = ProviderBudget(redis, "project", Limits(8, 16000, 80), Limits(2, 8000, 10))
    with ThreadPoolExecutor(max_workers=12) as pool:
        verdicts = list(pool.map(lambda _: quota.admit("owner", 3200)[0], range(20)))
    assert verdicts.count("admitted") == 2
    assert set(verdicts) == {"admitted", "rpm"}
    assert quota.admit("distinct", 6400)[0] == "admitted"
    assert quota.admit("third", 3201)[0] == "tpm"
    assert quota.admit("third", 3200)[0] == "admitted"


def test_project_and_model_limits_share_admission_operation():
    quota = ProviderBudget(fakeredis.FakeRedis(), "project", Limits(8, 10000, 80),
                           Limits(5, 9000, 8), pools=[("lite", Limits(1, 4000, 10))])
    assert quota.admit("owner", 1700)[0] == "admitted"
    assert quota.admit("other-owner", 1700)[0] == "rpm"


def test_daily_capacity_and_spend_reconciliation():
    redis = fakeredis.FakeRedis()
    quota = ProviderBudget(redis, "project", Limits(8, 10000, 2, spend_micros=100),
                           Limits(5, 9000, 8))
    assert quota.admit("owner", 1000, 101)[0] == "spend"
    verdict, reservation = quota.admit("owner", 1000, 50)
    assert verdict == "admitted"
    quota.reconcile(reservation, 1300, 70)
    quota.reconcile(reservation, 1300, 70)
    assert quota.admit("owner", 1000, 31)[0] == "spend"
    assert quota.admit("owner", 1000, 30)[0] == "admitted"
    assert quota.admit("other", 1000)[0] == "rpd"


def test_cooldown_and_redis_loss(monkeypatch):
    redis = fakeredis.FakeRedis()
    quota = ProviderBudget(redis, "project", Limits(8, 16000, 80), Limits(2, 8000, 10))
    quota.suspend(120)
    quota.suspend(60)
    assert quota.admit("owner", 3200) == ("cooldown", None)
    assert redis.ttl(quota.prefix + "project:cooldown") > 60
    def offline(*args):
        raise ConnectionError("simulated")
    monkeypatch.setattr(redis, "eval", offline)
    assert quota.admit("owner", 3200) == ("unavailable", None)


def test_pacific_date_and_dst_boundary():
    assert pacific_day(datetime(2026, 3, 8, 8, tzinfo=timezone.utc)) == ("2026-03-08", 23 * 3600_000)
    assert pacific_day(datetime(2026, 11, 1, 7, tzinfo=timezone.utc)) == ("2026-11-01", 25 * 3600_000)
    assert pacific_day(datetime(2026, 11, 1, 6, 59, tzinfo=timezone.utc)) == ("2026-10-31", 60_000)


def test_daily_token_budget_reconciles_input_output_and_thinking():
    redis = fakeredis.FakeRedis()
    quota = ProviderBudget(redis, "project", Limits(8, 16000, 80, daily_tokens=2000), Limits(8, 16000, 80))
    verdict, reservation = quota.admit("owner", 1200, output_tokens=800)
    assert verdict == "admitted"
    assert quota.admit("owner", 1)[0] == "daily_tokens"
    quota.reconcile(reservation, 1200, 0, output_tokens=300, thinking_tokens=200)
    assert quota.admit("owner", 299)[0] == "admitted"
    key = reservation.keys[2]
    assert redis.hget(key, "actual_output") == b"300"
    assert redis.hget(key, "actual_thinking") == b"200"
