"""How much one visitor may ask, and who the visitor is.

An address is kept only here, in memory, and dropped once its window is over.
It is never written to the log.
"""

import ipaddress
import math
import os
import time
from collections import OrderedDict, deque
from collections.abc import Callable

from starlette.requests import Request

MAX_VISITORS = 4096  # what is kept is bounded, however many addresses come


class Window:
    """At most `limit` requests of one visitor in any `seconds`.

    Not for use from several threads.
    """

    def __init__(
        self,
        limit: int,
        seconds: float,
        *,
        max_visitors: int = MAX_VISITORS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.limit = limit
        self.seconds = seconds
        self.max_visitors = max_visitors
        self.clock = clock
        # The visitor seen longest ago comes first.
        self._seen: OrderedDict[str, deque[float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._seen)

    def take(self, visitor: str) -> int:
        """0 and the request counts, or the seconds until there is room for it."""
        now = self.clock()
        start = now - self.seconds
        while self._seen:
            oldest = next(iter(self._seen.values()))
            if oldest and oldest[-1] > start:
                break
            self._seen.popitem(last=False)
        times = self._seen.get(visitor)
        if times is None:
            times = self._seen[visitor] = deque()
            if len(self._seen) > self.max_visitors:
                self._seen.popitem(last=False)
        self._seen.move_to_end(visitor)
        while times and times[0] <= start:
            times.popleft()
        if len(times) >= self.limit:  # a refused request does not count
            return max(1, math.ceil(times[0] - start))
        times.append(now)
        return 0

    def give_back(self, visitor: str) -> None:
        """Forget the last request, which was not served."""
        times = self._seen.get(visitor)
        if times:
            times.pop()


def address_of(request: Request) -> str:
    """Who is asking, as far as it can be trusted.

    On Render every request comes from its proxy. Cloudflare, in front of it,
    writes CF-Connecting-IP and refuses a request that already has one.
    X-Forwarded-For only gets an address added at its end, so a visitor chooses
    how it starts, and it is not read. Elsewhere no header is trusted.
    """
    address = ""
    if os.environ.get("RENDER") == "true":  # Render sets it
        address = request.headers.get("cf-connecting-ip", "")
    if not address and request.client:
        address = request.client.host
    try:
        parsed = ipaddress.ip_address(address.strip())
    except ValueError:
        return "unknown"
    if parsed.version == 6:
        if parsed.ipv4_mapped:
            return str(parsed.ipv4_mapped)
        # One visitor usually has a whole /64 to take addresses from.
        return str(ipaddress.ip_network((int(parsed) >> 64 << 64, 64)))
    return str(parsed)
