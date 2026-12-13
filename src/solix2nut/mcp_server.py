"""MCP server (JSON-RPC 2.0, stdlib only) over stdio AND Streamable HTTP.

Both transports share ONE implementation (handle_request) and therefore
identical tool lists and shapes. Tools mirror the HTTP API reads and
return the SAME shapes (via queries.py):
  - get_latest_reading
  - query_readings  (arguments: from, to, window_seconds)
  - get_status      (status at a glance: latest reading + age, poller
                     health, retention configured vs bucket-actual, and
                     the relay/webhook/NUT/actions mode states)

There are no tools that write, control the station, or change retention,
on either transport, in either mode.
Transport auth: stdio is a local, per-process channel spawned by the
agent and enforces no token itself. MCP over Streamable HTTP (POST /mcp
on the API server) REQUIRES the same bearer token as every API endpoint
(401 without it). The HTTP API remains the token-authenticated
alternative for agents that cannot do stdio. See docs/mcp.md and
docs/tailscale-serve.md.
"""
from __future__ import annotations

import json
import logging
import sys

from . import queries
from .api_server import parse_time, parse_window, _iso
from datetime import datetime, timedelta, timezone

LOGGER = logging.getLogger(__name__)

TOOLS = [
    {
        "name": "get_latest_reading",
        "description": "Latest recorded station reading (SOC, AC in/out watts, charge state, timestamp).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "query_readings",
        "description": "Readings in a time range, optionally mean-aggregated. Arguments: from, to (ISO 8601, default last 24h), window_seconds (optional).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "from": {"type": "string"},
                "to": {"type": "string"},
                "window_seconds": {"type": "integer"},
            },
        },
    },
    {
        "name": "get_status",
        "description": "Service health/status: poller up, last MQTT/write ages, InfluxDB reachability, configured vs bucket-actual retention.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _text_result(payload):
    return {"content": [{"type": "text", "text": json.dumps(payload)}]}


def handle_request(request, store, state, config):
    """Handle one JSON-RPC request dict. Returns a response dict or None
    (for notifications, which get no response)."""
    method = request.get("method")
    req_id = request.get("id")
    params = request.get("params") or {}

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "solix2nut",
                           "version": "0.1.0"},
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id,
                "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        try:
            if name == "get_latest_reading":
                return {"jsonrpc": "2.0", "id": req_id, "result":
                        _text_result(queries.latest_reading(store))}
            if name == "query_readings":
                now = datetime.now(timezone.utc)
                start = parse_time(arguments.get("from"),
                                   now - timedelta(hours=24))
                end = parse_time(arguments.get("to"), now)
                if end <= start:
                    raise ValueError("to must be after from")
                window = arguments.get("window_seconds")
                if window is not None:
                    window = parse_window(str(window))
                payload = queries.range_readings(
                    store, _iso(start), _iso(end), window)
                return {"jsonrpc": "2.0", "id": req_id, "result":
                        _text_result(payload)}
            if name == "get_status":
                return {"jsonrpc": "2.0", "id": req_id, "result":
                        _text_result(queries.service_status(store, state, config))}
            return {"jsonrpc": "2.0", "id": req_id, "error":
                    {"code": -32602, "message": "unknown tool: {}".format(name)}}
        except ValueError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error":
                    {"code": -32602, "message": str(exc)}}
        except Exception as exc:
            LOGGER.warning("MCP tool call failed (%s)", type(exc).__name__)
            return {"jsonrpc": "2.0", "id": req_id, "error":
                    {"code": -32603, "message": "internal error"}}
    if req_id is None:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "error":
            {"code": -32601, "message": "method not found: {}".format(method)}}


def serve_stdio(store, state, config, instream=None, outstream=None):
    instream = sys.stdin if instream is None else instream
    outstream = sys.stdout if outstream is None else outstream
    for line in instream:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            continue
        response = handle_request(request, store, state, config)
        if response is not None:
            outstream.write(json.dumps(response) + "\n")
            outstream.flush()
