"""Protection against abuse and runaway costs: rate limits per client and spending caps.

All counters live in memory. That is enough for one small instance, but they reset when
the app restarts and are not shared between instances. The hard backstop is the spend
limit set in the Anthropic Console.
"""

import ipaddress
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

# Claude Opus 5.5 list prices, in US dollars per million tokens.
# (Prompt caching is not used. If it is added, cache reads and writes need their own prices.)
PRICE_INPUT_PER_MTOK = Decimal("4")
PRICE_OUTPUT_PER_MTOK = Decimal("20")
MILLION = Decimal(1_000_000)

# Never track more than this many clients or conversations: the least recently seen are
# forgotten first, so a flood of new addresses or conversation IDs can't fill the memory.
# Worst case for the rate limiter: 10,000 clients x 100 timestamps, about 40 MB.
MAX_TRACKED = 10_000


def cost_usd(input_tokens: int, output_tokens: int) -> Decimal:
    return (input_tokens * PRICE_INPUT_PER_MTOK + output_tokens * PRICE_OUTPUT_PER_MTOK) / MILLION


def client_key(address: str) -> str:
    """Rate-limit key for an IP address. One IPv6 customer usually has a whole /64 network,
    so all of its addresses share one key; otherwise rotating addresses would dodge the limit."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


class RateLimiter:
    """Sliding windows per client: at most `per_minute` requests in any 60 seconds
    and `per_day` in any 24 hours. Refused requests are not counted."""

    def __init__(self, per_minute: int, per_day: int, clock=time.monotonic):
        if per_minute < 1 or per_day < 1:
            raise ValueError("rate limits must be at least 1")
        self.windows = ((60, per_minute), (86_400, per_day))
        self.clock = clock
        self.hits: OrderedDict[str, deque[float]] = OrderedDict()
        self.lock = threading.Lock()  # chat requests run in parallel threads

    def check(self, client: str) -> int | None:
        """Record a request. Returns None if allowed, else the seconds to wait."""
        now = self.clock()
        longest = self.windows[-1][0]
        with self.lock:
            hits = self.hits.pop(client, None) or deque()
            self.hits[client] = hits  # most recently seen goes last
            while hits and hits[0] <= now - longest:
                hits.popleft()
            waits = []
            for window, limit in self.windows:
                recent = [t for t in hits if t > now - window]
                if len(recent) >= limit:
                    # The window has room again once the oldest request that still blocks it has left.
                    waits.append(int(recent[-limit] + window - now) + 1)
            if waits:
                return max(1, *waits)
            hits.append(now)
            while len(self.hits) > MAX_TRACKED:
                self.hits.popitem(last=False)
        return None


@dataclass
class Spend:
    conversation: Decimal
    today: Decimal


class Budget:
    """Spending per conversation and per day (UTC).

    Before a call, `reserve` books a worst-case estimate under a lock, so parallel requests
    can't all slip under a cap at once. After the call, `settle` replaces the estimate with
    the real cost (zero if the call failed before Claude answered).

    The day cap protects the bill. The conversation cap stops long or looping conversations;
    it is not abuse protection, because a client can start a new conversation at any time.
    At midnight UTC all counters start again.
    """

    def __init__(self, per_conversation: Decimal, per_day: Decimal, today=lambda: datetime.now(UTC).date()):
        self.per_conversation = per_conversation
        self.per_day = per_day
        self.today = today
        self.day = today()
        self.spent_today = Decimal(0)
        self.conversations: OrderedDict[str, Decimal] = OrderedDict()
        self.lock = threading.Lock()

    def _roll_over(self) -> None:
        if (day := self.today()) != self.day:
            self.day, self.spent_today = day, Decimal(0)
            self.conversations.clear()

    def _add(self, conversation: str, amount: Decimal) -> Spend:
        # Never below zero: a call that started before midnight may settle after the reset.
        self.spent_today = max(Decimal(0), self.spent_today + amount)
        total = max(Decimal(0), self.conversations.pop(conversation, Decimal(0)) + amount)
        self.conversations[conversation] = total
        while len(self.conversations) > MAX_TRACKED:
            self.conversations.popitem(last=False)
        return Spend(conversation=total, today=self.spent_today)

    def reserve(self, conversation: str, estimate: Decimal) -> str | None:
        """Book `estimate` if both caps allow it. Returns the cap that is reached
        ("day" or "conversation"), or None when the reservation was made."""
        with self.lock:
            self._roll_over()
            if self.spent_today + estimate > self.per_day:
                return "day"
            if self.conversations.get(conversation, Decimal(0)) + estimate > self.per_conversation:
                return "conversation"
            self._add(conversation, estimate)
        return None

    def settle(self, conversation: str, reserved: Decimal, actual: Decimal) -> Spend:
        """Replace a reservation with the real cost."""
        with self.lock:
            self._roll_over()
            return self._add(conversation, actual - reserved)
