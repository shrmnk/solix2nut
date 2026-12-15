"""Poller core: normalise -> sample -> events/webhooks/HA -> InfluxDB write.

Bounded buffering: when InfluxDB is unreachable, emitted points are kept in
a bounded in-memory queue (default 1000). When the queue is full the oldest
point is dropped and the drop is counted and logged as a gap -- the poller
never crash-loops and never invents data. The buffer is in-memory only: a
restart loses buffered points, and that loss is visible as a gap in
last-write age on the health endpoint.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque

from .events import EventDetector
from .field_map import normalize_reading
from .ha import HaPublisher
from .nut import NutWriter
from .relay import RelayPublisher
from .sampling import ChangeSampler
from .store import build_line_protocol
from .webhooks import WebhookDispatcher

LOGGER = logging.getLogger(__name__)


class BoundedBuffer:
    def __init__(self, max_points=1000):
        self.max_points = max(1, int(max_points))
        self._queue = deque()
        self.dropped = 0

    def append(self, line):
        if len(self._queue) >= self.max_points:
            self._queue.popleft()
            self.dropped += 1
        self._queue.append(line)

    def drain(self):
        lines = list(self._queue)
        self._queue.clear()
        return lines

    def restore(self, lines):
        for line in lines:
            self.append(line)

    def __len__(self):
        return len(self._queue)


class Poller:
    def __init__(self, config, store, state, adapter_factory=None):
        from .config import validate_config
        validate_config(config)
        self.config = config
        self.store = store
        self.state = state
        self.sampler = ChangeSampler(config.min_interval_seconds,
                                     config.heartbeat_seconds)
        self.buffer = BoundedBuffer(config.buffer_max_points)
        self.events = EventDetector(config.webhook_soc_low_threshold)
        self.webhooks = WebhookDispatcher(config)
        self.ha = HaPublisher(config)
        self.nut = NutWriter(config, state)
        self.relay = RelayPublisher(config)
        self._adapter_factory = adapter_factory
        self._stop_event = asyncio.Event()
        self._first_reading_logged = False
        self._first_write_logged = False

    def _note_first_write(self):
        """One INFO line for the first successful InfluxDB write per
        process start; steady-state writes stay silent (ADR 0018
        observability: log silence must not hide a working stream)."""
        if not self._first_write_logged:
            self._first_write_logged = True
            LOGGER.info("First InfluxDB write succeeded (further "
                        "writes are not logged at INFO)")

    def tags(self):
        return {"device_sn": self.config.device_sn,
                "station_model": self.config.device_model}

    def handle_reading(self, raw, timestamp_seconds=None):
        """Handle one decoded MQTT reading. Returns True if a row was emitted."""
        now = time.time() if timestamp_seconds is None else timestamp_seconds
        self.state.note_mqtt_message(at=now)
        if not self._first_reading_logged:
            self._first_reading_logged = True
            LOGGER.info("First MQTT reading received from station "
                        "(further readings are not logged at INFO)")
        fields = normalize_reading(raw)
        if not fields:
            return False
        emitted = self.sampler.offer(fields, now)
        if emitted is None:
            return False
        # Events / HA fire on emitted (recorded) readings only, from observed
        # transitions -- never from status requests.
        for event in self.events.detect(emitted):
            self.webhooks.dispatch(event, emitted, now)
        self.ha.publish_reading(emitted)
        self.nut.write(emitted, now)
        self.relay.publish_reading(emitted, now, raw_cache=raw)
        line = build_line_protocol(emitted, self.tags(), now)
        if line is None:
            return False
        if not self.store.configured:
            LOGGER.warning("InfluxDB is not configured; dropping reading "
                           "(no fake data is written anywhere)")
            return False
        if self.store.write_lines([line]):
            self.state.note_write(at=now)
            self._note_first_write()
            self._flush_buffer()
        else:
            self.buffer.append(line)
            self.state.note_buffer(len(self.buffer), self.buffer.dropped, 1)
            LOGGER.warning("InfluxDB write failed; buffering point "
                           "(buffered=%d dropped=%d)",
                           len(self.buffer), self.buffer.dropped)
        self.state.note_buffer(len(self.buffer), self.buffer.dropped, 0)
        return True

    def _flush_buffer(self):
        if len(self.buffer) == 0:
            return
        lines = self.buffer.drain()
        if self.store.write_lines(lines):
            self.state.note_write()
            self._note_first_write()
        else:
            self.buffer.restore(lines)
            self.state.note_buffer(len(self.buffer), self.buffer.dropped, 1)
            LOGGER.warning("Buffered flush failed; gap retained "
                           "(buffered=%d dropped=%d)",
                           len(self.buffer), self.buffer.dropped)

    async def run_forever(self):
        """Main loop. No-credential mode waits cleanly; never crash-loops."""
        self.ha.start()
        self.relay.start()
        watchdog = asyncio.create_task(self._stale_watchdog())
        try:
            await self._run_loop()
        finally:
            watchdog.cancel()
            self.ha.stop()
            self.relay.stop()

    async def _stale_watchdog(self):
        """Periodically mark NUT data stale after feed silence."""
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=30)
            except asyncio.TimeoutError:
                pass
            if self.nut.enabled:
                self.nut.check_stale(time.time())

    async def _run_loop(self):
        logged_waiting = False
        while not self._stop_event.is_set():
            from .config import apply_encrypted_credentials, load_config
            current = load_config()
            # The encrypted credential store is the source of truth
            # after a settings-UI save: load_config() alone reads only
            # os.environ, so without this overlay the loop would wait
            # for credentials forever despite a readable store.
            apply_encrypted_credentials(current)
            if not current.credentials_configured:
                if not logged_waiting:
                    LOGGER.info("Waiting for credentials: ANKER_EMAIL, "
                                "ANKER_PASSWORD and ANKER_DEVICE_SN are not "
                                "all set. No data is written in this mode.")
                    logged_waiting = True
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass
                continue
            logged_waiting = False
            # Fresh config is authoritative for this iteration, not
            # just the credentials gate above: the adapter and the
            # InfluxDB store are built/refreshed from it, so a
            # settings-UI save takes effect on the next loop iteration
            # without a container recreate. (Previously the adapter
            # was built from the startup-frozen self.config, so a
            # rotated password kept failing login until a recreate --
            # the 14 Dec 2026 login-10000 loop.) The sampler, webhook,
            # HA, NUT and relay helpers keep their startup snapshots;
            # only credentials + InfluxDB refresh here.
            self.config = current
            refresh = getattr(self.store, "refresh_from_config", None)
            if refresh is not None:
                refresh(current)
            if self._adapter_factory is not None:
                adapter = self._adapter_factory(self, self._stop_event)
            else:
                from .anker_client import AnkerClientAdapter
                adapter = AnkerClientAdapter(
                    self.config, self.handle_reading, self._stop_event)
            try:
                await adapter.start()
                # A clean, immediate return means the stream ended
                # without an error (e.g. the adapter could not stay
                # subscribed). Never re-enter start() in a tight loop:
                # a coroutine that never suspends would starve the
                # event loop entirely. Back off before reconnecting;
                # stop() interrupts the wait immediately.
                if self._stop_event.is_set():
                    break
                LOGGER.info("Anker stream ended; reconnecting in 5s")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.warning("Anker stream ended (%s); retrying in 60s",
                               type(exc).__name__)
                self.state.note_mqtt_disconnected()
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass
            if self._stop_event.is_set():
                break

    def stop(self):
        self._stop_event.set()
