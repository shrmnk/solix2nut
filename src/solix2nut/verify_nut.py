"""Verify mode for the NUT dummy-ups output (sandbox only).

Writes a sample .dev file from fixture fields, then starts the real
dummy-ups driver + upsd in a SANDBOX config directory (NUT_CONFPATH), on a
non-default port, queries the variables with upsc, and stops both processes.
It NEVER touches /etc/nut, never starts the live NUT services, and never
enables upsmon shutdown. Requires the NUT binaries on the host running it
(Unraid ships dummy-ups at /usr/libexec/nut/dummy-ups, upsd, and upsc).
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from .nut import parse_dev_file, render_dev_file

SAMPLE_FIELDS = {
    "soc_percent": 62.0,
    "battery_soc": 62.0,
    "ac_input_watts": 0.0,
    "ac_input_power": 0.0,
    "ac_output_watts": 150.0,
    "ac_output_power": 150.0,
    "working_status": 1,
    "charge_state": "discharging",
    "temperature_c": 28.5,
    "remaining_time_hours": 15.0,
}


def _find_binary(names):
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    return None


def verify_nut(dev_file, ups_name="anker-verify", port=34999, maxage=5,
               nut_conf_dir=None, state_dir=None, keep=False):
    """Run the sandbox check. Returns (ok, details dict)."""
    dummy_ups = _find_binary(["dummy-ups"]) or "/usr/libexec/nut/dummy-ups"
    upsd = _find_binary(["upsd"])
    upsc = _find_binary(["upsc"])
    missing = [label for label, path in
               (("dummy-ups", dummy_ups), ("upsd", upsd), ("upsc", upsc))
               if not path or not os.path.exists(path)]
    if missing:
        return False, {"error": "missing NUT binaries: " + ", ".join(missing)}
    if not os.path.exists(dev_file):
        content = render_dev_file(SAMPLE_FIELDS, time.time(), "A1763")
        with open(dev_file, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(dev_file, 0o644)
    parsed = parse_dev_file(open(dev_file, encoding="utf-8").read())

    tmpdir = nut_conf_dir or tempfile.mkdtemp(prefix="nut-verify-")
    os.makedirs(tmpdir, exist_ok=True)
    state = state_dir or os.path.join(tmpdir, "state")
    os.makedirs(state, exist_ok=True)
    ups_conf = os.path.join(tmpdir, "ups.conf")
    with open(ups_conf, "w", encoding="utf-8") as fh:
        fh.write("[{}]\n".format(ups_name))
        fh.write("driver = dummy-ups\n")
        fh.write("port = {}\n".format(dev_file))
        fh.write("mode = dummy-loop\n")
        fh.write('desc = "anker-solix verify (sandbox)"\n')
    upsd_conf = os.path.join(tmpdir, "upsd.conf")
    with open(upsd_conf, "w", encoding="utf-8") as fh:
        fh.write("LISTEN 127.0.0.1 {}\n".format(port))
        fh.write("MAXAGE {}\n".format(maxage))
    users_conf = os.path.join(tmpdir, "upsd.users")
    with open(users_conf, "w", encoding="utf-8") as fh:
        fh.write("[verify]\npassword = verify-only-sandbox\nupsmon master\n")
    env = dict(os.environ)
    env["NUT_CONFPATH"] = tmpdir
    env["NUT_STATEPATH"] = state
    driver = subprocess.Popen(
        [dummy_ups, "-a", ups_name, "-F"], env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    server = None
    try:
        time.sleep(2)
        if driver.poll() is not None:
            out, _ = driver.communicate(timeout=5)
            return False, {"error": "dummy-ups exited early", "output": out}
        server = subprocess.Popen(
            [upsd, "-F"], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(2)
        result = subprocess.run(
            [upsc, "{}@127.0.0.1:{}".format(ups_name, port)],
            capture_output=True, text=True, timeout=10, env=env)
        variables = {}
        for line in result.stdout.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                variables[key.strip()] = value.strip()
        ok = result.returncode == 0 and bool(variables)
        return ok, {"variables": variables, "upsc_rc": result.returncode,
                    "dev_file": dev_file, "parsed": parsed,
                    "conf_dir": tmpdir, "port": port}
    finally:
        if server is not None and server.poll() is None:
            server.send_signal(signal.SIGTERM)
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
        if driver.poll() is None:
            driver.send_signal(signal.SIGTERM)
            try:
                driver.wait(timeout=5)
            except subprocess.TimeoutExpired:
                driver.kill()
        if not keep:
            shutil.rmtree(tmpdir, ignore_errors=True)


def main_verify(args):
    ok, details = verify_nut(
        args.dev_file, ups_name=args.ups_name, port=args.port,
        maxage=args.maxage, nut_conf_dir=args.conf_dir, keep=args.keep)
    print(json.dumps(details, indent=2, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(1)
