"""Gated write/actions support. DEFAULT IS READ-ONLY, always.

The gate: env var ``ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING`` enabled ONLY
when set to exactly the string ``true`` (case-sensitive). Any other value,
empty, or absent = read-only.

ONE CHOKE POINT: every action path (CLI, HTTP API) goes through
``ActionExecutor.execute()`` below. There is no other code path that can
invoke a control method, and there is NO generic/arbitrary MQTT publish
anywhere in this repository -- no raw-topic, no raw-payload endpoint, CLI
command, or tool, in either mode. The executor is the only place that
checks the gate, validates parameters, enforces destructive confirmations,
and writes audit entries.

Allowlist: ONLY actions the anker-solix-api A1763 control map describes
(verified control list, see docs/actions.md). Parameter ranges/enums are
taken from the library's field map where it states them (e.g. AC charge
limit 100-1200 W); other bounds are daemon-side sanity bounds, labelled
as such. Actions whose parameter enums are unverified (mode selects,
language, theme, clock, usage-mode and schedule structures, polling
triggers such as status_request/realtime_trigger) are EXCLUDED -- they
are not user actions and must never be exposed. The executor validates
each action against ALLOWLIST at call time; there is no way to invoke an
unlisted action.

Audit: EVERY attempted action -- allowed AND rejected -- writes an audit
entry (timestamp, action name, parameters, actor/source, result). Audit
entries never contain secrets: parameters are allowlisted values only.

MCP: NEVER. The MCP server stays read-only in both modes; no action tools
exist there. NUT output, MQTT relay, webhooks, and HA discovery stay
read-only outbound paths in both modes; the gate changes nothing about them.

Live execution: the executor calls methods on an injected control client
whose method names follow the library's documented ``set_*`` pattern on
the MQTT device object. That live mapping is UNVERIFIED against a real
device in this build (no credentials were used); if a method is absent
in the installed library version, execution fails cleanly with an error
instead of improvising a raw publish. See docs/actions.md.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

LOGGER = logging.getLogger(__name__)
AUDIT_LOGGER = logging.getLogger("solix2nut.audit")

GATE_ENV_VAR = "ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING"
GATE_ON_VALUE = "true"

# The verified A1763 control names from the library's MQTT map. The
# allowlist below is a strict subset: polling triggers and complex
# schedule/mode structures are excluded on purpose.
VERIFIED_A1763_CONTROLS = frozenset([
    "status_request", "realtime_trigger", "theme_request",
    "temp_unit_switch", "device_timeout_minutes", "ac_charge_limit",
    "ac_output_switch", "ac_fast_charge_switch", "ac_output_mode_select",
    "ac_output_timeout_seconds", "dc_output_switch",
    "dc_12v_output_mode_select", "dc_output_timeout_seconds",
    "display_switch", "display_mode_select", "display_timeout_seconds",
    "port_memory_switch", "display_language_select", "soc_limits",
    "pps_usage_mode", "backup_soc", "backup_charge_storm_guard",
    "backup_charge_plan", "backup_charge_timestamps", "display_theme",
    "clock_mode_select", "display_brightness_select",
    "display_night_brightness_select", "clock_display_schedule",
])

# action -> spec. "params": name -> (kind, validator-description).
# "destructive_when": predicate on validated params for actions that cut
# output power and therefore need a per-invocation confirmation.
ALLOWLIST = {
    "ac_output_switch": {
        "control": "ac_output_switch",
        "params": {"on": "bool"},
        "destructive_when": lambda p: p["on"] is False,
        "description": "Turn the AC output on/off. Off cuts output power.",
    },
    "ac_charge_limit": {
        "control": "ac_charge_limit",
        "params": {"watts": "int_100_1200"},
        "destructive_when": lambda p: False,
        "description": "AC charge limit in watts (library range 100-1200).",
    },
    "ac_fast_charge_switch": {
        "control": "ac_fast_charge_switch",
        "params": {"on": "bool"},
        "destructive_when": lambda p: False,
        "description": "Toggle fast charging.",
    },
    "ac_output_timeout_seconds": {
        "control": "ac_output_timeout_seconds",
        "params": {"seconds": "int_0_86400"},
        "destructive_when": lambda p: False,
        "description": "AC output auto-off timeout (sanity bound 0-86400s).",
    },
    "dc_output_switch": {
        "control": "dc_output_switch",
        "params": {"on": "bool"},
        "destructive_when": lambda p: p["on"] is False,
        "description": "Turn the DC output on/off. Off cuts DC output power.",
    },
    "dc_output_timeout_seconds": {
        "control": "dc_output_timeout_seconds",
        "params": {"seconds": "int_0_86400"},
        "destructive_when": lambda p: False,
        "description": "DC output auto-off timeout (sanity bound 0-86400s).",
    },
    "display_switch": {
        "control": "display_switch",
        "params": {"on": "bool"},
        "destructive_when": lambda p: False,
        "description": "Toggle the station display.",
    },
    "display_timeout_seconds": {
        "control": "display_timeout_seconds",
        "params": {"seconds": "int_0_86400"},
        "destructive_when": lambda p: False,
        "description": "Display auto-off timeout (sanity bound 0-86400s).",
    },
    "port_memory_switch": {
        "control": "port_memory_switch",
        "params": {"on": "bool"},
        "destructive_when": lambda p: False,
        "description": "Toggle port memory.",
    },
    "temp_unit_switch": {
        "control": "temp_unit_switch",
        "params": {"fahrenheit": "bool"},
        "destructive_when": lambda p: False,
        "description": "Temperature unit: true = Fahrenheit, false = Celsius.",
    },
    "soc_limits": {
        "control": "soc_limits",
        "params": {"min_soc": "int_0_100", "max_soc": "int_0_100"},
        "destructive_when": lambda p: False,
        "description": "Charge SOC limits; requires min_soc < max_soc.",
    },
    "backup_soc": {
        "control": "backup_soc",
        "params": {"soc": "int_0_100"},
        "destructive_when": lambda p: False,
        "description": "Backup reserve SOC percent (0-100).",
    },
}

# Build-time self-check: every allowlisted action must name a verified
# A1763 control. This fails loudly at import if the map drifts.
for _action, _spec in ALLOWLIST.items():
    assert _spec["control"] in VERIFIED_A1763_CONTROLS, \
        "allowlist action {!r} has no verified A1763 control".format(_action)


class ActionError(Exception):
    """Raised for gate/validation/execution failures (audited by caller)."""

    def __init__(self, message, code="invalid"):
        super().__init__(message)
        self.code = code


def _parse_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() in ("true", "on", "1", "yes"):
            return True
        if value.lower() in ("false", "off", "0", "no"):
            return False
    raise ActionError("expected a boolean, got {!r}".format(value))


def _parse_int(value, lo, hi, name):
    if isinstance(value, bool):
        raise ActionError("{} must be an integer".format(name))
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ActionError("{} must be an integer".format(name))
    if isinstance(value, str) and str(value).strip() != str(number):
        # Reject "12.5" style strings that int() would not accept anyway,
        # and reject floats passed as strings.
        raise ActionError("{} must be an integer".format(name))
    if not (lo <= number <= hi):
        raise ActionError("{} must be between {} and {}".format(name, lo, hi))
    return number


def validate_params(action, params):
    """Validate params against the allowlist spec. Returns typed params."""
    spec = ALLOWLIST.get(action)
    if spec is None:
        raise ActionError("unknown action: {!r}".format(action))
    if not isinstance(params, dict):
        raise ActionError("params must be an object")
    allowed = set(spec["params"])
    unknown = set(params) - allowed
    if unknown:
        raise ActionError("unknown parameter(s) for {}: {}".format(
            action, ", ".join(sorted(unknown))))
    missing = allowed - set(params)
    if missing:
        raise ActionError("missing parameter(s) for {}: {}".format(
            action, ", ".join(sorted(missing))))
    typed = {}
    for name, kind in spec["params"].items():
        value = params[name]
        if kind == "bool":
            typed[name] = _parse_bool(value)
        elif kind == "int_100_1200":
            typed[name] = _parse_int(value, 100, 1200, name)
        elif kind == "int_0_100":
            typed[name] = _parse_int(value, 0, 100, name)
        elif kind == "int_0_86400":
            typed[name] = _parse_int(value, 0, 86400, name)
        else:  # pragma: no cover - spec table is closed
            raise ActionError("unknown parameter kind: {}".format(kind))
    if action == "soc_limits" and typed["min_soc"] >= typed["max_soc"]:
        raise ActionError("min_soc must be less than max_soc")
    return typed


class AuditLog:
    """Append-only JSON-lines audit log. Never contains secrets."""

    def __init__(self, path=None):
        self.path = path or None

    def write(self, action, params, actor, result, reason=None, dry_run=False):
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat().replace(
                "+00:00", "Z"),
            "action": action,
            "params": params,
            "actor": actor,
            "result": result,
            "dry_run": bool(dry_run),
        }
        if reason:
            entry["reason"] = reason
        line = json.dumps(entry, sort_keys=True)
        AUDIT_LOGGER.info("%s", line)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return entry


class ActionsGate:
    """The single gate. Enabled only for the exact string 'true'."""

    def __init__(self, gate_raw):
        self.raw = gate_raw or ""

    @property
    def enabled(self):
        return self.raw == GATE_ON_VALUE

    def mode_message(self):
        if self.enabled:
            return ("actions ENABLED — "
                    "ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING=true")
        return "actions DISABLED (read-only)"


class ActionExecutor:
    """THE choke point. All action paths must call execute() here."""

    def __init__(self, config, control_client=None, audit=None):
        self.config = config
        self.gate = ActionsGate(config.actions_gate_raw)
        self.control_client = control_client
        self.audit = audit or AuditLog(config.actions_audit_log or None)

    def describe(self, action, typed_params):
        spec = ALLOWLIST[action]
        return "would call {}.set_{}({})".format(
            "device", spec["control"],
            ", ".join("{}={!r}".format(k, v)
                      for k, v in sorted(typed_params.items())))

    def execute(self, action, params, actor, confirm=False, dry_run=False):
        """Execute (or dry-run) one allowlisted action.

        Returns a result dict. Raises ActionError on gate/validation/
        confirmation failures -- after writing the audit entry.
        """
        try:
            if not self.gate.enabled:
                raise ActionError(
                    "actions are DISABLED (read-only). Set "
                    "ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING=true to enable.",
                    code="gate_disabled")
            typed = validate_params(action, params)
            spec = ALLOWLIST[action]
            if spec["destructive_when"](typed) and not confirm:
                raise ActionError(
                    "destructive action {!r} requires an explicit "
                    "per-invocation confirmation".format(action),
                    code="confirmation_required")
            if dry_run:
                self.audit.write(action, typed, actor, "dry-run",
                                 dry_run=True)
                return {"ok": True, "action": action, "params": typed,
                        "dry_run": True,
                        "would_send": self.describe(action, typed)}
            if self.control_client is None:
                raise ActionError(
                    "no live action backend is configured in this process; "
                    "refusing to act without a verified control client",
                    code="no_backend")
            result = self.control_client.call(action, typed)
            self.audit.write(action, typed, actor, "ok")
            return {"ok": True, "action": action, "params": typed,
                    "result": result}
        except ActionError as exc:
            safe_params = params if isinstance(params, dict) else {}
            self.audit.write(action, safe_params, actor, "rejected",
                             reason=str(exc))
            raise


class LibraryActionClient:
    """Control client over the real library device object.

    Calls ``device.set_<control>(**params)`` following the library's
    documented set_* pattern. If the method is absent in the installed
    library version, it raises instead of improvising any publish.
    Live mapping is UNVERIFIED in this build; see docs/actions.md.
    """

    def __init__(self, device):
        self.device = device

    def call(self, action, typed_params):
        spec = ALLOWLIST[action]
        method_name = "set_" + spec["control"]
        method = getattr(self.device, method_name, None)
        if not callable(method):
            raise ActionError(
                "library device object has no method {!r} in the installed "
                "anker-solix-api version; live action mapping is unverified "
                "and no raw publish will be attempted".format(method_name))
        result = method(**typed_params)
        return {"method": method_name, "returned": repr(result)[:200]}
