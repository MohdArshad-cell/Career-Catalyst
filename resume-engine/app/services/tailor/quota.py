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
-- Each scope has five limits. Project identifiers follow the limits.
local base = 5 + (#KEYS / 3) * 5
local projects = #ARGV - base
local function usage(key, field)
  return tonumber(redis.call('HGET', key, field) or 0)
end
local function daily_usage(key, project)
  -- Never grant an independent daily allowance merely because a key changed.
  if project == 'shared' then return usage(key, 'requests') end
  local count = usage(key, 'rpd:' .. project)
  -- Charge pre-mapping calls conservatively to the first declared project.
  if project == ARGV[base+1] then
    count = count + math.max(0, usage(key, 'assigned') - usage(key, 'mapped'))
  end
  -- Before project accounting, today's calls went to the original first key.
  -- Keep them charged to that project even if key order changes later.
  local original = redis.call('HGET', key, 'original_project') or ARGV[base+1]
  if project == original then
    count = count + math.max(0, usage(key, 'requests') - usage(key, 'assigned'))
  end
  return count
end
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
  -- Optional model pools retain a single aggregate daily limit.
  if i > 1 and i < #KEYS-2 and usage(KEYS[i+2], 'requests') >= rpd then return 'rpd' end
  if max_spend >= 0 and tonumber(redis.call('HGET', KEYS[i+2], 'spend') or 0) + spend > max_spend then
    return 'spend'
  end
end
-- Select and reserve in one atomic operation. Minute, spend, token and
-- provider cooldown checks above remain shared by all projects.
local start = usage(KEYS[3], 'last_project_index') % projects
local project_limit, user_limit = tonumber(ARGV[8]), tonumber(ARGV[base-2])
local selected
for offset = 0, projects-1 do
  local index = (start + offset) % projects + 1
  local project = ARGV[base+index]
  if daily_usage(KEYS[3], project) < project_limit and
     daily_usage(KEYS[#KEYS], project) < user_limit then
    selected = index
    break
  end
end
if not selected then return 'rpd' end
redis.call('HSET', KEYS[3], 'last_project_index', selected)
for i = 1, #KEYS, 3 do
  redis.call('ZADD', KEYS[i+1], now, member .. ':' .. input)
  redis.call('PEXPIRE', KEYS[i+1], 61000)
  redis.call('HINCRBY', KEYS[i+2], 'requests', 1)
  if i == 1 or i == #KEYS-2 then
    redis.call('HSETNX', KEYS[i+2], 'original_project', ARGV[base+1])
    redis.call('HINCRBY', KEYS[i+2], 'assigned', 1)
    if ARGV[base+selected] ~= 'shared' then
      redis.call('HINCRBY', KEYS[i+2], 'mapped', 1)
    end
    redis.call('HINCRBY', KEYS[i+2], 'rpd:' .. ARGV[base+selected], 1)
  end
  redis.call('HINCRBY', KEYS[i+2], 'spend', spend)
  redis.call('HINCRBY', KEYS[i+2], 'tokens', input + output)
  redis.call('PEXPIRE', KEYS[i+2], day_ttl)
end
return selected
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
    project_index: int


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

    def admit(self, owner, input_tokens, spend_micros=0, now=None, *, output_tokens=0,
              project_ids=("default",)):
        if not project_ids or self.redis is None or input_tokens <= 0 or spend_micros < 0 or output_tokens < 0:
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
                                     spend_micros, ttl, output_tokens, *limits, *project_ids)
        except RedisError:
            return "unavailable", None
        if isinstance(verdict, int) and 1 <= verdict <= len(project_ids):
            return "admitted", Reservation(reservation, tuple(keys), input_tokens, spend_micros,
                                           output_tokens, verdict - 1)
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
