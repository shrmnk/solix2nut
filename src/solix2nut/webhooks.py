"""Outbound-only webhooks. Fire-and-forget; never blocks polling or writes.

A webhook delivery runs on a daemon thread with bounded retries and backoff.
A slow or failing endpoint can delay only its own thread -- polling and
InfluxDB writes continue regardless. Failures are logged by class/status
only: no URL, no payload, no secret ever appears in a log line.

Payload: JSON ``{event, timestamp, device_model, reading}``. When a secret
is configured, the body is signed HMAC-SHA256 and sent as
``X-Anker-Poller-Signature: sha256=<hex>``. With no secret configured the
header is omitted (documented; a secret is strongly recommended).
Zero URLs configured = webhooks fully off and the sender is never called.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import time
import urllib.error
import urllib.request

LOGGER = logging.getLogger(__name__)
SIGNATURE_HEADER = "X-Anker-Poller-Signature"


def sign_payload(body_bytes, secret):
    if not secret:
        return None
    digest = hmac.new(secret.encode("utf-8"), body_bytes,
                      hashlib.sha256).hexdigest()
    return "sha256=" + digest


def build_payload(event, fields, timestamp_seconds, device_model):
    from datetime import datetime, timezone
    stamp = datetime.fromtimestamp(timestamp_seconds, tz=timezone.utc)
    return {
        "event": event,
        "timestamp": stamp.isoformat().replace("+00:00", "Z"),
        "device_model": device_model,
        "reading": dict(fields),
    }


def _default_sender(url, body_bytes, headers, timeout):
    req = urllib.request.Request(url, data=body_bytes, headers=headers,
                                 method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


class WebhookDispatcher:
    def __init__(self, config, sender=None):
        self.urls = list(config.webhook_urls)
        # Empty event list means "all events".
        self.events = set(config.webhook_events) if config.webhook_events else None
        self.secret = config.webhook_secret
        self.timeout = config.webhook_timeout_seconds
        self.max_retries = max(0, int(config.webhook_max_retries))
        self.backoff = max(0.0, float(config.webhook_retry_backoff_seconds))
        self.device_model = config.device_model
        self._sender = sender or _default_sender
        self.enabled = bool(self.urls)

    def wants(self, event):
        return self.enabled and (self.events is None or event in self.events)

    def dispatch(self, event, fields, timestamp_seconds):
        """Queue delivery on a daemon thread. Returns immediately."""
        if not self.wants(event):
            return
        payload = build_payload(event, fields, timestamp_seconds,
                                self.device_model)
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        thread = threading.Thread(target=self._deliver, args=(event, body),
                                  daemon=True, name="webhook-delivery")
        thread.start()

    def _deliver(self, event, body):
        signature = sign_payload(body, self.secret)
        headers = {"Content-Type": "application/json"}
        if signature:
            headers[SIGNATURE_HEADER] = signature
        attempt = 0
        while True:
            attempt += 1
            failures = []
            for url in self.urls:
                try:
                    status = self._sender(url, body, dict(headers), self.timeout)
                    if not (200 <= status < 300):
                        failures.append("HTTP {}".format(status))
                except Exception as exc:  # logged by class only, never URL/payload
                    failures.append(type(exc).__name__)
            if not failures:
                return
            if attempt > self.max_retries:
                LOGGER.warning("Webhook delivery failed for event %s: %s",
                               event, ", ".join(sorted(set(failures))))
                return
            time.sleep(self.backoff * attempt)
