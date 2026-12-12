"""Two dimensional Redis token bucket: subject (anon_id/contact_id) and IP.

One Lua script reads both buckets, refills them by elapsed time, and only
consumes a token from each when both have one.  The script is atomic, so
concurrent collectors cannot overspend a bucket.  Retry-After is the number of
whole seconds until the slowest bucket regains a token (at least 1).
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

TOKEN_BUCKET_LUA = """
local now = tonumber(ARGV[1])
local a_rate = tonumber(ARGV[2])
local a_burst = tonumber(ARGV[3])
local i_rate = tonumber(ARGV[4])
local i_burst = tonumber(ARGV[5])
local ttl = tonumber(ARGV[6])

local function calc(key, rate, burst)
  local cur = redis.call('HMGET', key, 'tokens', 'ts')
  local tokens = tonumber(cur[1])
  local ts = tonumber(cur[2])
  if tokens == nil then
    tokens = burst
    ts = now
  end
  local delta = (now - ts) / 1000.0
  if delta < 0 then delta = 0 end
  tokens = math.min(burst, tokens + delta * rate)
  local retry = 0
  if tokens < 1 then
    retry = math.ceil((1 - tokens) / rate * 1000)
  end
  return tokens, retry
end

local at, ar = calc(KEYS[1], a_rate, a_burst)
local it, ir = calc(KEYS[2], i_rate, i_burst)

if at < 1 or it < 1 then
  local retry = ar
  if ir > retry then retry = ir end
  local dimension = 'anon'
  if at >= 1 then dimension = 'ip' end
  if at < 1 and it < 1 then dimension = 'both' end
  return {0, retry, dimension, math.floor(at), math.floor(it)}
end

redis.call('HSET', KEYS[1], 'tokens', at - 1, 'ts', now)
redis.call('PEXPIRE', KEYS[1], ttl)
redis.call('HSET', KEYS[2], 'tokens', it - 1, 'ts', now)
redis.call('PEXPIRE', KEYS[2], ttl)
return {1, 0, 'ok', math.floor(at - 1), math.floor(it - 1)}
"""


@dataclass
class RateDecision:
    allowed: bool
    dimension: str
    retry_after: int = 0
    limit: int = 0
    window_s: int = 0
    remaining: int = 0


class RateLimiter:
    def __init__(
        self,
        redis_client: Any,
        key_prefix: str = "track",
        anon_limit: int = 300,
        ip_limit: int = 3000,
        window_s: int = 60,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._redis = redis_client
        self._prefix = key_prefix
        self._anon_limit = int(anon_limit)
        self._ip_limit = int(ip_limit)
        self._window_s = max(1, int(window_s))
        self._clock = clock or time.time
        self._script = redis_client.register_script(TOKEN_BUCKET_LUA)

    def keys_for(self, anon_id: str | None, contact_id: str | None, ip: str) -> list[str]:
        if anon_id:
            subject = "anon:" + anon_id
        elif contact_id:
            subject = "contact:" + contact_id
        else:
            subject = "ip:" + ip
        return [
            self._prefix + ":rl:subject:" + subject,
            self._prefix + ":rl:ip:" + ip,
        ]

    def check(self, anon_id: str | None, contact_id: str | None, ip: str) -> RateDecision:
        now_ms = int(self._clock() * 1000)
        keys = self.keys_for(anon_id, contact_id, ip)
        anon_rate = self._anon_limit / float(self._window_s)
        ip_rate = self._ip_limit / float(self._window_s)
        ttl_ms = int(self._window_s * 1000 * 2)
        raw = self._script(
            keys=keys,
            args=[
                now_ms,
                anon_rate,
                self._anon_limit,
                ip_rate,
                self._ip_limit,
                ttl_ms,
            ],
        )
        allowed = int(raw[0]) == 1
        if allowed:
            return RateDecision(
                allowed=True,
                dimension="ok",
                limit=self._anon_limit,
                window_s=self._window_s,
                remaining=int(raw[3]),
            )
        retry_ms = int(raw[1])
        dimension = raw[2].decode() if isinstance(raw[2], bytes) else str(raw[2])
        limit = self._ip_limit if dimension == "ip" else self._anon_limit
        retry_after = max(1, math.ceil(retry_ms / 1000.0))
        return RateDecision(
            allowed=False,
            dimension=dimension,
            retry_after=retry_after,
            limit=limit,
            window_s=self._window_s,
            remaining=int(raw[3]),
        )
