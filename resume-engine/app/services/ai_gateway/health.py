"""Real requests drive circuit transitions. Probe admission lives in the quota Lua transaction."""
from .registry import Credential

RECORD = """
local key, probe = KEYS[1], KEYS[2]
local id, outcome, reason = ARGV[1], ARGV[2], ARGV[3]
local ms, threshold, initial, cap, delay = tonumber(ARGV[4]), tonumber(ARGV[5]),
    tonumber(ARGV[6]), tonumber(ARGV[7]), tonumber(ARGV[8])
local clock = redis.call('TIME')
local now = tonumber(clock[1])*1000 + math.floor(tonumber(clock[2])/1000)
local function get(field) return tonumber(redis.call('HGET',key,field) or 0) end
local recovering = redis.call('GET',probe) == id
if recovering then
  redis.call('DEL',probe)
  redis.call('HSET',key,'state','temporarily_unavailable')
end
if outcome == 'neutral' then return 0 end
-- Decay recent counts, and avoid a stale in-flight success closing a newer circuit.
if now - get('window') >= 300000 then
  redis.call('HSET',key,'window',now,'successes',0,'failures',0)
end
if outcome == 'ok' then
  redis.call('HINCRBY',key,'successes',1)
  local previous = get('latency_ms')
  redis.call('HSET',key,'last_success',now,'latency_ms',
     previous == 0 and ms or math.floor(previous*0.75 + ms*0.25))
  if recovering or get('until_ms') == 0 then
    redis.call('HSET',key,'consecutive',0,'until_ms',0,'state','healthy')
  end
else
  redis.call('HINCRBY',key,'failures',1)
  redis.call('HSET',key,'last_failure',now,'reason',reason)
  local n = redis.call('HINCRBY',key,'consecutive',1)
  if n >= threshold or delay > 0 or recovering then
    local seconds = math.max(delay, math.min(cap, initial * 2^math.max(0,n-threshold)))
    redis.call('HSET',key,'state','temporarily_unavailable',
               'until_ms',math.max(get('until_ms'),now + seconds*1000))
  end
end
local wait = math.max(0,math.ceil((get('until_ms')-now)/1000))
redis.call('EXPIRE',key,math.max(wait+600,3600))
return wait
"""


def blocks(prefix: str, model: str, key: Credential):
    return [prefix + "invalid:" + key.identifier,
            prefix + "denied:" + key.project + ":" + model,
            prefix + "restricted:" + key.project]


def record(redis, cfg, circuit, ticket, elapsed, failure):
    if not cfg.health:
        return 0
    state = "ok" if not failure else ("failure" if failure.transient else "neutral")
    return redis.eval(RECORD, 2, circuit, circuit + ":probe", ticket.identifier,
                      state, failure.reason if failure else "ok", elapsed, cfg.threshold,
                      cfg.initial, cfg.maximum, failure.delay if failure else 0)
