"""Atomically reserve provider capacity in project, model pool, and user scopes."""
import json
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
-- Each scope has six limits. Project identifiers follow the limits.
local opts = cjson.decode(ARGV[6])
local base = 6 + (#KEYS / 3) * 6
local projects = #ARGV - base
local health = opts.health
local function blocked(key)
  return redis.call('EXISTS', key) == 1
end
local function usage(key, field)
  return tonumber(redis.call('HGET', key, field) or 0)
end
local function daily_usage(key, project)
  -- Never grant an independent daily allowance merely because a key changed.
  if project == 'shared' then return usage(key, 'requests') end
  local count = usage(key, 'rpd:' .. project)
  -- Unknown historical usage could belong to any configured project.
  count = count + math.max(0, usage(key, 'assigned') - usage(key, 'mapped'))
  -- Before project accounting, today's calls went to the original first key.
  -- Keep them charged to that project even if key order changes later.
  local original = redis.call('HGET', key, 'original_project')
  if not original or original == 'shared' or project == original then
    count = count + math.max(0, usage(key, 'requests') - usage(key, 'assigned'))
  end
  return count
end
local probe = false
if health then
  local until_ms = usage(health, 'until_ms')
  if until_ms > now then return {'circuit', math.ceil((until_ms-now)/1000)} end
  probe = until_ms > 0
  if probe and blocked(health..':probe') then return 'probing' end
  -- Avoid spending the last fraction of the deadline on a degraded route.
  local good, bad = usage(health, 'successes'), usage(health, 'failures')
  if not probe and opts.backup and bad > good and now - usage(health, 'window') < 300000
      and usage(health, 'latency_ms') > opts.remaining then
    return 'degraded'
  end
end
local function check(minute, day, limits, aggregate)
  local rpm,tpm,rpd,spend_limit,daily,otp = unpack(limits)
  if daily >= 0 and usage(day, 'tokens') + input + output > daily then return 'daily_tokens' end
  if spend_limit >= 0 and usage(day, 'spend') + spend > spend_limit then return 'spend' end
  if aggregate and usage(day, 'requests') >= rpd then return 'rpd' end
  redis.call('ZREMRANGEBYSCORE', minute, '-inf', now - 60000)
  local attempts = redis.call('ZRANGE', minute, 0, -1, 'WITHSCORES')
  local reserved, generated = input, output
  local issue
  -- Walk newest first. The first request that no longer fits is the last
  -- one that must expire before the proposed reservation fits.
  for j = #attempts-1, 1, -2 do
    local attempt = attempts[j]
    reserved = reserved + tonumber(string.match(attempt, ':(%d+)$'))
    generated = generated + tonumber(string.match(attempt, ':(%d+):%d+$') or 0)
    if (#attempts-j+1)/2 >= rpm then issue = 'rpm'
    elseif reserved > tpm or (otp >= 0 and generated > otp) then issue = 'tpm' end
    if issue then return issue, math.max(1,math.ceil((tonumber(attempts[j+1])+60000-now)/1000)) end
  end
  if reserved > tpm or (otp >= 0 and generated > otp) then return 'tpm' end
end
local scopes = #KEYS
local rpm_left, rpd_left = tonumber(ARGV[7]), math.huge
local blocked_reason, blocked_wait, blocked_scope
for i = 1, scopes, 3 do
  local slot = (i-1)*2 + 7
  local limits = {}
  for j=slot,slot+5 do table.insert(limits,tonumber(ARGV[j])) end
  if blocked(KEYS[i]) then return {'cooldown', math.max(1,math.ceil(redis.call('PTTL', KEYS[i])/1000)), 'provider'} end
  local aggregate = i > 1 and i < scopes-2
  local issue, wait = check(KEYS[i+1],KEYS[i+2],limits,aggregate)
  local used = redis.call('ZCOUNT', KEYS[i+1], '('..(now-60000), '+inf')
  rpm_left = math.min(rpm_left, limits[1] - used)
  if aggregate then rpd_left = math.min(rpd_left, limits[3] - usage(KEYS[i+2], 'requests')) end
  -- Check all overlapping scopes before returning a minute wait when the day is exhausted.
  if issue and (not blocked_reason or (blocked_wait and (not wait or wait > blocked_wait))) then
    blocked_reason, blocked_wait, blocked_scope = issue, wait, opts.scopes[(i+2)/3]
  end
end
local start = usage(KEYS[3], 'last_project_index') % projects
local project_limit, user_limit = tonumber(ARGV[9]), tonumber(ARGV[base-3])
local selected, remaining
local refused, delay, scope = 'access', 0, 'credential'
for offset = 0, projects-1 do
  local index = (start + offset) % projects + 1
  local project = ARGV[base+index]
  local allowed = true
  if opts.blocks then
    for _,key in ipairs(opts.blocks[index]) do
      if blocked(key) then allowed = false end
    end
  end
  if allowed then
    local cap = opts.caps and opts.caps[project]
    local capacity = (cap and math.min(cap[3],project_limit) or project_limit) - daily_usage(KEYS[3], project)
    local left = math.min(capacity, user_limit - daily_usage(KEYS[scopes], project))
    local route_rpm = rpm_left
    local issue, wait
    scope = 'project'
    if left <= 0 then
      issue = 'rpd'
      if capacity > 0 then scope = 'user' end
    elseif cap then
      local key = opts.prefix..'account:'..project
      issue, wait = check(key..':minute',key..':'..opts.day,cap,true)
      route_rpm = math.min(route_rpm, cap[1] - redis.call('ZCOUNT', key..':minute', '('..(now-60000), '+inf'))
      if not issue then
        table.insert(KEYS,key..':cooldown')
        table.insert(KEYS,key..':minute')
        table.insert(KEYS,key..':'..opts.day)
      end
    end
    if not issue then
      selected, remaining, rpm_left = index, math.min(left, rpd_left)-1, route_rpm
      break
    end
    refused, delay = issue, wait or 0
    remaining = math.min(left, rpd_left) - 1
  end
end
if blocked_reason and (selected or not blocked_wait or refused ~= 'rpd') then
  return {blocked_reason, blocked_wait or 0, blocked_scope, math.max(0,rpm_left),
          remaining and math.max(0,remaining+1)}
end
if not selected then
  return {refused, delay, scope, refused == 'rpm' and 0 or math.max(0,rpm_left),
          remaining and math.max(0,remaining+1)}
end
if probe then
  redis.call('SET',health..':probe',member,'PX',opts.lease)
  redis.call('HSET',health,'state','half_open')
end
redis.call('HSET', KEYS[3], 'last_project_index', selected)
for i = 1, #KEYS, 3 do
  redis.call('ZADD', KEYS[i+1], now, member .. ':' .. output .. ':' .. input)
  redis.call('PEXPIRE', KEYS[i+1], 61000)
  redis.call('HSET', KEYS[i+2], member, 'reserved')
  redis.call('HINCRBY', KEYS[i+2], 'requests', 1)
  if i == 1 or i == scopes-2 then
    -- A filtered model route need not include the first legacy credential.
    redis.call('HSETNX', KEYS[i+2], 'original_project', 'shared')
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
return {'admitted',selected,remaining,probe and 1 or 0,rpm_left-1}
"""

# Only for a confirmed pre-send abort. Share the reconciliation marker so repeated
# cancellation cannot refund another request or a reconciled provider response.
CANCEL = """
for i = 1, #KEYS-1, 3 do
  local day = KEYS[i+2]
  if redis.call('HGET', day, ARGV[1]) == 'reserved' then
    redis.call('HDEL', day, ARGV[1])
    redis.call('HINCRBY', day, 'requests', -1)
    redis.call('HINCRBY', day, 'tokens', -tonumber(ARGV[3]))
    redis.call('HINCRBY', day, 'spend', -tonumber(ARGV[4]))
    if i == 1 or string.find(day, ':user:', 1, true) then
      redis.call('HINCRBY', day, 'assigned', -1)
      if ARGV[5] ~= 'shared' then redis.call('HINCRBY', day, 'mapped', -1) end
      redis.call('HINCRBY', day, 'rpd:'..ARGV[5], -1)
    end
    redis.call('ZREM', KEYS[i+1], ARGV[2])
  elseif redis.call('EXISTS', day) == 0 then
    redis.call('ZREM', KEYS[i+1], ARGV[2])
  end
end
if ARGV[6] == '1' and redis.call('GET', KEYS[#KEYS]) == ARGV[1] then
  redis.call('DEL', KEYS[#KEYS])
end
"""

RECONCILE = """
for i = 1, #KEYS, 2 do
  local score = redis.call('ZSCORE', KEYS[i], ARGV[1])
  if score then
    redis.call('ZREM', KEYS[i], ARGV[1])
    redis.call('ZADD', KEYS[i], score, ARGV[2])
    redis.call('PEXPIRE', KEYS[i], 61000)
  end
  if redis.call('HGET', KEYS[i+1], ARGV[4]) == 'reserved' then
    redis.call('HDEL', KEYS[i+1], ARGV[4])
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
    output_tpm: int | None = None

    def __post_init__(self):
        for val in (self.rpm, self.input_tpm, self.rpd):
            if type(val) is not int or val < 1:
                raise ValueError("invalid quota")
        for val in (self.daily_tokens, self.spend_micros, self.output_tpm):
            if val is not None and (type(val) is not int or val < 0):
                raise ValueError("invalid cap")

    def args(self):
        return (self.rpm, self.input_tpm, self.rpd,
                self.spend_micros if self.spend_micros is not None else -1,
                self.daily_tokens if self.daily_tokens is not None else -1,
                self.output_tpm if self.output_tpm is not None else -1)


@dataclass(frozen=True)
class Reservation:
    identifier: str
    keys: tuple[str, ...]
    input_tokens: int
    spend_micros: int
    output_tokens: int
    project_index: int
    remaining: int
    probe: bool
    project: str = "shared"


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
        self.delay = 0
        self.scope = ""
        self.remaining_rpm = self.remaining_rpd = None

    def admit(self, owner, input_tokens, spend_micros=0, now=None, *, output_tokens=0,
              project_ids=("shared",), health=None, blocks=None, caps=None,
              remaining_ms=20000, backup=False):
        self.remaining_rpm = self.remaining_rpd = None
        self.scope = ""
        if not project_ids or self.redis is None or input_tokens <= 0 or spend_micros < 0 or output_tokens < 0:
            return "unavailable", None
        day, ttl = pacific_day(now or datetime.now(timezone.utc))
        user_key = sha256(owner.encode()).hexdigest()
        scopes = [*self.shared, ("user:" + user_key, self.user_limits)]
        self.delay = 0
        reservation = uuid4().hex
        options = dict(prefix=self.prefix, day=day, lease=remaining_ms + 5000,
                       remaining=remaining_ms, backup=backup)
        options["scopes"] = ["application" if key == "project" else key.split(":")[0]
                             for key, _ in scopes]
        if blocks:
            options["blocks"] = blocks
        if health:
            options["health"] = health
        if caps:
            options["caps"] = {k: v.args() for k, v in caps.items()}
        keys, limits = [], []
        for scope, limit in scopes:
            if min(limit.rpm, limit.input_tpm, limit.rpd) < 1:
                return "unavailable", None
            key = self.prefix + scope
            keys.extend((key + ":cooldown", key + ":minute", key + ":" + day))
            limits.extend(limit.args())
        try:
            verdict = self.redis.eval(ADMIT, len(keys), *keys, reservation, input_tokens,
                                     spend_micros, ttl, output_tokens, json.dumps(options), *limits, *project_ids)
        except RedisError:
            return "unavailable", None
        if isinstance(verdict, list):
            kind, value, *extra = verdict
            if kind in (b"admitted", "admitted"):
                index = value - 1
                project = project_ids[index]
                if caps and project in caps:
                    key = self.prefix + "account:" + project
                    keys.extend((key + ":cooldown", key + ":minute", key + ":" + day))
                self.remaining_rpm, self.remaining_rpd = extra[2], extra[0]
                return "admitted", Reservation(reservation, tuple(keys), input_tokens, spend_micros,
                                               output_tokens, index, extra[0], bool(extra[1]), project)
            self.delay = value
            if len(extra) >= 3:
                self.remaining_rpm, self.remaining_rpd = extra[1:3]
            if extra:
                self.scope = extra[0].decode() if isinstance(extra[0], bytes) else extra[0]
            verdict = kind
        if isinstance(verdict, bytes):
            verdict = verdict.decode("ascii")
        return verdict, None

    def cancel(self, ticket, circuit):
        self.redis.eval(CANCEL, len(ticket.keys) + 1, *ticket.keys, circuit + ":probe",
                        ticket.identifier, f"{ticket.identifier}:{ticket.output_tokens}:{ticket.input_tokens}",
                        ticket.input_tokens + ticket.output_tokens, ticket.spend_micros, ticket.project,
                        int(ticket.probe))

    def reconcile(self, reservation, input_tokens, spend_micros, *, output_tokens=None, thinking_tokens=0):
        if input_tokens <= 0 or spend_micros < 0:
            return
        keys = [key for index, key in enumerate(reservation.keys) if index % 3 != 0]
        total_output = reservation.output_tokens if output_tokens is None else output_tokens + thinking_tokens
        token_delta = input_tokens + total_output - reservation.input_tokens - reservation.output_tokens
        # Keep underestimated usage and never reduce billing on an ambiguous transport failure.
        self.redis.eval(RECONCILE, len(keys), *keys,
                        f"{reservation.identifier}:{reservation.output_tokens}:{reservation.input_tokens}",
                        f"{reservation.identifier}:{total_output}:{input_tokens}",
                        spend_micros - reservation.spend_micros, reservation.identifier,
                        token_delta, output_tokens or 0, thinking_tokens)

    def suspend(self, seconds):
        seconds = max(1, seconds)
        self.redis.eval("""
            local ttl = redis.call('TTL', KEYS[1])
            if ttl < tonumber(ARGV[1]) then redis.call('SET', KEYS[1], '1', 'EX', ARGV[1]) end
        """, 1, self.prefix + "project:cooldown", seconds)
