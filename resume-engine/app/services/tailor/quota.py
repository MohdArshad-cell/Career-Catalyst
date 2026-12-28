"""Atomically reserve provider capacity in project, model pool, and user scopes."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from uuid import uuid4
from zoneinfo import ZoneInfo

from redis.exceptions import RedisError

PACIFIC = ZoneInfo("America/Los_Angeles")

ADMIT = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)
local member, input, spend, day_ttl, output = ARGV[1], tonumber(ARGV[2]), tonumber(ARGV[3]), ARGV[4], tonumber(ARGV[5])
for i = 1, #KEYS, 3 do
  local slot = math.floor((i - 1) / 3) * 5 + 6
  local rpm, tpm, rpd, max_spend = tonumber(ARGV[slot]), tonumber(ARGV[slot+1]),
                                  tonumber(ARGV[slot+2]), tonumber(ARGV[slot+3])
  local daily = tonumber(ARGV[slot+4])
  if daily >= 0 and tonumber(redis.call('HGET', KEYS[i+2], 'tokens') or 0) + input + output > daily then
    return 'daily_tokens'
  end
  if redis.call('EXISTS', KEYS[i]) == 1 then return 'cooldown' end
  redis.call('ZREMRANGEBYSCORE', KEYS[i+1], '-inf', now - 60000)
  local attempts = redis.call('ZRANGE', KEYS[i+1], 0, -1)
  if #attempts >= rpm then return 'rpm' end
  local reserved = input
  for _, attempt in ipairs(attempts) do
    reserved = reserved + tonumber(string.match(attempt, ':(%d+)$'))
  end
  if reserved > tpm then return 'tpm' end
  if tonumber(redis.call('HGET', KEYS[i+2], 'requests') or 0) >= rpd then return 'rpd' end
  if max_spend >= 0 and tonumber(redis.call('HGET', KEYS[i+2], 'spend') or 0) + spend > max_spend then
    return 'spend'
  end
end
-- The first scope is shared across workers, owners and both Tailor endpoints.
local sequence
for i = 1, #KEYS, 3 do
  redis.call('ZADD', KEYS[i+1], now, member .. ':' .. input)
  redis.call('PEXPIRE', KEYS[i+1], 61000)
  local count = redis.call('HINCRBY', KEYS[i+2], 'requests', 1)
  if i == 1 then sequence = count end
  redis.call('HINCRBY', KEYS[i+2], 'spend', spend)
  redis.call('HINCRBY', KEYS[i+2], 'tokens', input + output)
  redis.call('PEXPIRE', KEYS[i+2], day_ttl)
end
return sequence
"""

RECONCILE = """
for i = 1, #KEYS, 2 do
  local score = redis.call('ZSCORE', KEYS[i], ARGV[1])
  if score then
    redis.call('ZREM', KEYS[i], ARGV[1])
    redis.call('ZADD', KEYS[i], score, ARGV[2])
  end
  if redis.call('EXISTS', KEYS[i+1]) == 1 and
     redis.call('HSETNX', KEYS[i+1], ARGV[4], 1) == 1 then
    redis.call('HINCRBY', KEYS[i+1], 'spend', ARGV[3])
    redis.call('HINCRBY', KEYS[i+1], 'tokens', ARGV[5])
    redis.call('HINCRBY', KEYS[i+1], 'actual_output', ARGV[6])
    redis.call('HINCRBY', KEYS[i+1], 'actual_thinking', ARGV[7])
  end
end
"""


@dataclass(frozen=True)
class Limits:
    rpm: int
    input_tpm: int
    rpd: int
    spend_micros: int | None = None
    daily_tokens: int | None = None

    def args(self):
        return (self.rpm, self.input_tpm, self.rpd,
                self.spend_micros if self.spend_micros is not None else -1,
                self.daily_tokens if self.daily_tokens is not None else -1)


@dataclass(frozen=True)
class Reservation:
    identifier: str
    keys: tuple[str, ...]
    input_tokens: int
    spend_micros: int
    output_tokens: int
    sequence: int


def pacific_day(now):
    local = now.astimezone(PACIFIC)
    midnight = datetime.combine(local.date() + timedelta(days=1), time(), PACIFIC)
    ttl = max(1, int((midnight.astimezone(timezone.utc) - now).total_seconds() * 1000))
    return local.date().isoformat(), ttl


class ProviderBudget:
    def __init__(self, redis, project, project_limits, user_limits, pools=()):
        self.redis = redis
        project_key = sha256(project.encode()).hexdigest()[:24]
        self.prefix = f"tailor:quota:{{{project_key}}}:"
        self.shared = [("project", project_limits), *pools]
        self.user_limits = user_limits

    def admit(self, owner, input_tokens, spend_micros=0, now=None, *, output_tokens=0):
        if self.redis is None or input_tokens <= 0 or spend_micros < 0 or output_tokens < 0:
            return "unavailable", None
        day, ttl = pacific_day(now or datetime.now(timezone.utc))
        user_key = sha256(owner.encode()).hexdigest()
        scopes = [*self.shared, ("user:" + user_key, self.user_limits)]
        reservation = uuid4().hex
        keys, limits = [], []
        for scope, limit in scopes:
            if min(limit.rpm, limit.input_tpm, limit.rpd) < 1:
                return "unavailable", None
            key = self.prefix + scope
            keys.extend((key + ":cooldown", key + ":minute", key + ":" + day))
            limits.extend(limit.args())
        try:
            verdict = self.redis.eval(ADMIT, len(keys), *keys, reservation, input_tokens,
                                     spend_micros, ttl, output_tokens, *limits)
        except RedisError:
            return "unavailable", None
        if isinstance(verdict, int) and verdict > 0:
            return "admitted", Reservation(reservation, tuple(keys), input_tokens, spend_micros,
                                           output_tokens, verdict)
        if isinstance(verdict, bytes):
            verdict = verdict.decode("ascii")
        return verdict, None

    def reconcile(self, reservation, input_tokens, spend_micros, *, output_tokens=None, thinking_tokens=0):
        if input_tokens <= 0 or spend_micros < 0:
            return
        keys = [key for index, key in enumerate(reservation.keys) if index % 3 != 0]
        total_output = reservation.output_tokens if output_tokens is None else output_tokens + thinking_tokens
        token_delta = input_tokens + total_output - reservation.input_tokens - reservation.output_tokens
        # Keep underestimated usage and never reduce billing on an ambiguous transport failure.
        self.redis.eval(RECONCILE, len(keys), *keys,
                        f"{reservation.identifier}:{reservation.input_tokens}",
                        f"{reservation.identifier}:{input_tokens}",
                        spend_micros - reservation.spend_micros, reservation.identifier,
                        token_delta, output_tokens or 0, thinking_tokens)

    def suspend(self, seconds):
        seconds = min(max(1, seconds), 86400)
        self.redis.eval("""
            local ttl = redis.call('TTL', KEYS[1])
            if ttl < tonumber(ARGV[1]) then redis.call('SET', KEYS[1], '1', 'EX', ARGV[1]) end
        """, 1, self.prefix + "project:cooldown", seconds)
