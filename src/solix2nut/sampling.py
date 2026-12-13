"""On-change sampling with a minimum-interval cap and a heartbeat.

Rule: record on change, at most one row per minute (configurable). Changes
that arrive inside the interval are coalesced: the latest reading is kept
pending and emitted when the interval elapses. A heartbeat emits the latest
reading even when nothing changed, so last-write age stays meaningful.
"""
from __future__ import annotations


class ChangeSampler:
    def __init__(self, min_interval_seconds=60, heartbeat_seconds=900):
        self.min_interval_seconds = max(1, int(min_interval_seconds))
        self.heartbeat_seconds = max(0, int(heartbeat_seconds))
        self._last_emitted = None
        self._last_emit_at = None
        self._pending = None

    def offer(self, fields, now):
        """Return the reading to emit now, or None to hold it."""
        if not fields:
            return None
        if self._last_emitted is None:
            self._last_emitted = dict(fields)
            self._last_emit_at = now
            self._pending = None
            return dict(fields)
        changed = dict(fields) != self._last_emitted
        elapsed = now - self._last_emit_at
        if changed:
            if elapsed >= self.min_interval_seconds:
                self._last_emitted = dict(fields)
                self._last_emit_at = now
                self._pending = None
                return dict(fields)
            self._pending = dict(fields)
            return None
        # Unchanged: flush a pending coalesced reading once the interval
        # elapses, otherwise only the heartbeat emits.
        if self._pending is not None and elapsed >= self.min_interval_seconds:
            pending = self._pending
            self._pending = None
            self._last_emitted = dict(pending)
            self._last_emit_at = now
            return dict(pending)
        if self.heartbeat_seconds and elapsed >= self.heartbeat_seconds:
            self._last_emitted = dict(fields)
            self._last_emit_at = now
            self._pending = None
            return dict(fields)
        return None
