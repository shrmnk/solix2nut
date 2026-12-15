"""InfluxDB 2 client over the v2 HTTP API (line protocol + Flux), stdlib only.

No third-party InfluxDB client is required: writes use
``POST /api/v2/write`` and reads use ``POST /api/v2/query`` with Flux.
The token is sent only in the Authorization header and is never logged.
All network access goes through an injectable ``request`` callable so tests
can run against a fake HTTP endpoint without touching a real InfluxDB.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

LOGGER = logging.getLogger(__name__)
MEASUREMENT = "solix_reading"


def _escape_measurement(value):
    return str(value).replace("\\", "\\\\").replace(",", "\\,").replace(" ", "\\ ")


def _escape_tag(value):
    return (str(value).replace("\\", "\\\\").replace(",", "\\,")
            .replace("=", "\\=").replace(" ", "\\ "))


def _escape_string_field(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def build_line_protocol(fields, tags, timestamp_seconds):
    """Build one line-protocol line. Timestamp is seconds (UTC) -> nanos."""
    tag_part = ",".join(
        "{}={}".format(_escape_tag(k), _escape_tag(v))
        for k, v in sorted(tags.items()) if v is not None and str(v) != "")
    measurement = _escape_measurement(MEASUREMENT)
    line = measurement + ("," + tag_part if tag_part else "")
    field_parts = []
    for key in sorted(fields):
        value = fields[key]
        if value is None:
            continue
        if isinstance(value, bool):
            field_parts.append("{}={}".format(_escape_tag(key), "t" if value else "f"))
        elif isinstance(value, int):
            field_parts.append("{}={}i".format(_escape_tag(key), value))
        elif isinstance(value, float):
            field_parts.append("{}={}".format(_escape_tag(key), repr(value)))
        else:
            field_parts.append('{}="{}"'.format(
                _escape_tag(key), _escape_string_field(value)))
    if not field_parts:
        return None
    line += " " + ",".join(field_parts)
    line += " {}".format(int(timestamp_seconds * 1_000_000_000))
    return line


def parse_flux_csv(text):
    """Parse annotated Flux CSV into a list of row dicts.

    Annotation lines (#datatype/#group/#default) and the header are honoured;
    values are converted per #datatype. Multiple tables are flattened; the
    ``table`` column is dropped.
    """
    datatypes = []
    columns = None
    rows = []
    reader = csv.reader(io.StringIO(text or ""))
    for parts in reader:
        if not parts:
            continue
        if parts[0] == "#datatype":
            datatypes = parts[1:]
            continue
        if parts[0].startswith("#"):
            continue
        if columns is None:
            columns = parts
            continue
        if len(parts) < len(columns):
            continue
        row = {}
        for idx, col in enumerate(columns):
            if col in ("", "table"):
                continue
            raw = parts[idx]
            # datatypes[] drops the leading empty column, so it is
            # offset by one relative to columns[].
            dtype = datatypes[idx - 1] if 0 < idx <= len(datatypes) else "string"
            row[col] = _convert_flux_value(raw, dtype)
        rows.append(row)
    return rows


def _convert_flux_value(raw, dtype):
    if raw == "":
        return None
    if dtype == "double":
        try:
            return float(raw)
        except ValueError:
            return raw
    if dtype in ("long", "unsignedLong"):
        try:
            return int(raw)
        except ValueError:
            return raw
    if dtype == "boolean":
        return raw.strip().lower() == "true"
    return raw


def pivot_rows(rows):
    """Pivot Flux rows ({_time, _field, _value, tags...}) into readings."""
    by_time = {}
    for row in rows:
        ts = row.get("_time")
        field = row.get("_field")
        if ts is None or field is None:
            continue
        reading = by_time.setdefault(ts, {"timestamp": ts})
        for key, value in row.items():
            if key.startswith("_") and key not in ("_time", "_field", "_value"):
                continue
            if key not in ("_time", "_field", "_value", "_start", "_stop"):
                reading.setdefault(key, value)
        reading[field] = row.get("_value")
    return [by_time[key] for key in sorted(by_time)]


def _default_request(method, url, headers, data, timeout):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


class InfluxDBStore:
    def __init__(self, config, request=None):
        self.url = config.influxdb_url
        self.token = config.influxdb_token
        self.org = config.influxdb_org
        self.bucket = config.influxdb_bucket
        self._request = request or _default_request

    def refresh_from_config(self, config):
        """Replace the InfluxDB endpoint/credentials snapshotted at
        construction with the values from a freshly loaded Config.

        The poller calls this once per loop iteration with the config
        it just re-read (encrypted-store overlay applied), so a
        settings-UI save reaches InfluxDB writes without a container
        recreate. The device serial used for Flux queries follows the
        same fresh config. Only endpoint/credential fields move: the
        bounded write path and any queued state are unchanged.
        """
        self.url = config.influxdb_url
        self.token = config.influxdb_token
        self.org = config.influxdb_org
        self.bucket = config.influxdb_bucket
        self.set_device_sn(config.device_sn)

    @property
    def configured(self):
        return bool(self.url and self.token and self.org and self.bucket)

    def _headers(self, content_type=None):
        headers = {"Authorization": "Token {}".format(self.token)}
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def ping(self, timeout=5):
        if not self.url:
            return False
        try:
            status, _ = self._request(
                "GET", self.url + "/health", {}, None, timeout)
            return 200 <= status < 300
        except Exception:
            return False

    def write_lines(self, lines, timeout=10):
        """Write pre-built line-protocol lines. Returns True on success."""
        if not self.configured or not lines:
            return False
        query = urllib.parse.urlencode(
            {"org": self.org, "bucket": self.bucket, "precision": "ns"})
        url = self.url + "/api/v2/write?" + query
        body = ("\n".join(lines) + "\n").encode("utf-8")
        try:
            status, _ = self._request(
                "POST", url, self._headers("text/plain; charset=utf-8"),
                body, timeout)
            return 200 <= status < 300
        except Exception as exc:
            LOGGER.warning("InfluxDB write failed (%s)", type(exc).__name__)
            return False

    def write_reading(self, fields, tags, timestamp_seconds, timeout=10):
        line = build_line_protocol(fields, tags, timestamp_seconds)
        if line is None:
            return False
        return self.write_lines([line], timeout=timeout)

    def query_flux(self, flux, timeout=15):
        if not self.configured:
            return []
        query = urllib.parse.urlencode({"org": self.org})
        url = self.url + "/api/v2/query?" + query
        body = json.dumps(
            {"query": flux, "type": "flux"}).encode("utf-8")
        headers = self._headers("application/json")
        headers["Accept"] = "application/csv"
        try:
            status, payload = self._request("POST", url, headers, body, timeout)
            if not (200 <= status < 300):
                return []
            text = payload.decode("utf-8", errors="replace")
            return parse_flux_csv(text)
        except Exception as exc:
            LOGGER.warning("InfluxDB query failed (%s)", type(exc).__name__)
            return []

    def _flux_string(self, value):
        return json.dumps(str(value))

    def latest(self):
        flux = (
            'from(bucket: {bucket}) |> range(start: -30d) '
            '|> filter(fn: (r) => r._measurement == "solix_reading") '
            '|> filter(fn: (r) => r.device_sn == {sn}) '
            '|> last()'
        ).format(bucket=self._flux_string(self.bucket),
                 sn=self._flux_string(self._current_sn()))
        rows = self.query_flux(flux)
        readings = pivot_rows(rows)
        return readings[-1] if readings else None

    def _current_sn(self):
        return getattr(self, "_device_sn", "")

    def set_device_sn(self, device_sn):
        self._device_sn = device_sn

    def range_query(self, start_iso, end_iso, aggregate_window_seconds=None):
        flux = (
            'from(bucket: {bucket}) '
            '|> range(start: {start}, stop: {end}) '
            '|> filter(fn: (r) => r._measurement == "solix_reading") '
            '|> filter(fn: (r) => r.device_sn == {sn})'
        ).format(bucket=self._flux_string(self.bucket),
                 start=self._flux_string(start_iso),
                 end=self._flux_string(end_iso),
                 sn=self._flux_string(self._current_sn()))
        if aggregate_window_seconds:
            from .field_map import NUMERIC_FIELDS
            field_filter = " or ".join(
                'r._field == "{}"'.format(f) for f in NUMERIC_FIELDS)
            flux += (' |> filter(fn: (r) => {}) '
                     '|> aggregateWindow(every: {}s, fn: mean, createEmpty: false)'
                     ).format(field_filter, int(aggregate_window_seconds))
        rows = self.query_flux(flux)
        return pivot_rows(rows)

    def bucket_retention_days(self, timeout=5):
        """Return the bucket's actual retention in days, or None if unknown.

        Uses GET /api/v2/buckets?name=... and the first retention rule.
        None means 'could not be determined' (no token scope, unreachable,
        or no rule) -- never a fabricated number. An infinite rule
        (everySeconds 0) is reported as None with infinite=True by callers
        checking bucket_retention() instead.
        """
        result = self.bucket_retention(timeout=timeout)
        return result.get("days") if result else None

    def bucket_retention(self, timeout=5):
        if not self.configured:
            return None
        query = urllib.parse.urlencode({"name": self.bucket})
        url = self.url + "/api/v2/buckets?" + query
        try:
            status, payload = self._request(
                "GET", url, self._headers(), None, timeout)
            if not (200 <= status < 300):
                return None
            data = json.loads(payload.decode("utf-8", errors="replace"))
            buckets = data.get("buckets", [])
            if not buckets:
                return None
            rules = buckets[0].get("retentionRules", [])
            if not rules:
                return None
            seconds = rules[0].get("everySeconds", 0)
            if not seconds:
                return {"days": None, "infinite": True, "every_seconds": 0}
            return {"days": seconds / 86400.0, "infinite": False,
                    "every_seconds": seconds}
        except Exception as exc:
            LOGGER.warning("InfluxDB bucket lookup failed (%s)",
                           type(exc).__name__)
            return None
