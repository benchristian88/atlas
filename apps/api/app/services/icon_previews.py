"""Bounded process-local preview cache over the existing secure icon fetcher."""

import asyncio
from collections import OrderedDict, deque
import logging
from threading import Lock
from time import monotonic

from app.services import asset_icons

MAX_ENTRIES = 64
MAX_IN_FLIGHT = 2
MAX_ATTEMPTS_PER_MINUTE = 24
FAILURE_RETRY_SECONDS = 300
logger = logging.getLogger(__name__)


class PreviewCache:
    def __init__(self):
        self.lock = Lock()
        self.entries = OrderedDict()
        self.in_flight = set()
        self.attempts = deque()

    def get(self, source):
        with self.lock:
            now = monotonic()
            if source in self.entries:
                retry_at, data = self.entries[source]
                if data is not None or retry_at > now:
                    self.entries.move_to_end(source)
                    return data
                del self.entries[source]
            while self.attempts and now - self.attempts[0] >= 60:
                self.attempts.popleft()
            if (source in self.in_flight or len(self.in_flight) >= MAX_IN_FLIGHT
                    or len(self.attempts) >= MAX_ATTEMPTS_PER_MINUTE
                    or not asset_icons.FETCH_SLOTS.acquire(blocking=False)):
                return None
            self.attempts.append(now)
            self.in_flight.add(source)

        data = None
        try:
            data = asyncio.run(asset_icons.fetch_icon(source, max_redirects=0))
        except Exception as exc:
            reason = str(exc) if isinstance(exc, asset_icons.IconRejected) else "retrieval_failed"
            logger.warning("Provider icon preview unavailable reason=%s", reason)
        finally:
            with self.lock:
                self.in_flight.remove(source)
                self.entries[source] = (monotonic() + FAILURE_RETRY_SECONDS, data)
                if len(self.entries) > MAX_ENTRIES:
                    self.entries.popitem(last=False)
                asset_icons.FETCH_SLOTS.release()
        return data


cache = PreviewCache()
