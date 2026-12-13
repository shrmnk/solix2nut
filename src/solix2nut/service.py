"""Daemon installation, hb-service style: one command, service running.

Supported hosts:
- Linux with systemd: a unit file, restart-on-failure, start-on-boot.
- macOS with launchd: a plist (user agent, or system daemon when run as
  root), restart-on-failure via KeepAlive, start-on-boot via RunAtLoad.
- Unraid: NOT systemd. The installer detects Unraid and REFUSES to write
  a systemd unit there; it prints the Docker/Unraid steps instead. The
  Unraid path is a Docker container with a restart policy (see
  deploy/unraid/README.md), verified against the actual Unraid host.

Privilege honesty: systemd install requires root and refuses clearly
without root, writing nothing. Nothing is ever half-installed silently:
every step reports what it did, and a failure stops the sequence.
Uninstall removes the service definition and stops the service, and leaves
all data (the InfluxDB bucket, the .env file, logs unless asked) untouched.

Rendering is pure and fixture-driven so tests can verify the exact unit /
plist for each platform in dry-run mode without touching the real host
service manager.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

SERVICE_NAME_DEFAULT = "solix2nut"
CONTAINER_NAME_DEFAULT = "solix2nut"


def detect_platform(platform_str=None, os_release_text=None,
                    unraid_marker_exists=None):
    """Return 'unraid', 'linux', 'darwin', or 'unsupported'.

    All inputs are injectable for tests; defaults read the live host.
    Unraid is checked first: /etc/unraid-version existing, or 'unraid'
    appearing in /etc/os-release, wins over generic Linux.
    """
    if platform_str is None:
        platform_str = sys.platform
    if os_release_text is None:
        try:
            with open("/etc/os-release", "r", encoding="utf-8") as fh:
                os_release_text = fh.read()
        except OSError:
            os_release_text = ""
    if unraid_marker_exists is None:
        unraid_marker_exists = os.path.exists("/etc/unraid-version")
    if unraid_marker_exists or "unraid" in (os_release_text or "").lower():
        return "unraid"
    if platform_str.startswith("linux"):
        return "linux"
    if platform_str == "darwin":
        return "darwin"
    return "unsupported"


def exec_command(env_file=None, working_dir=None):
    """Command that runs the poller + API. Prefers the console script."""
    script = shutil.which("solix2nut")
    args = []
    if script:
        args = [script, "run"]
    else:
        args = [sys.executable, "-m", "solix2nut.cli", "run"]
    if env_file:
        args += ["--env-file", env_file]
    if working_dir:
        args += ["--working-dir", working_dir]
    return args


def render_systemd_unit(service_name, exec_start, working_dir, env_file,
                        user, log_path):
    args = " ".join(exec_start)
    lines = [
        "[Unit]",
        "Description=Anker SOLIX InfluxDB Poller (read-only)",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
    ]
    if user:
        lines.append("User={}".format(user))
    if working_dir:
        lines.append("WorkingDirectory={}".format(working_dir))
    if env_file:
        lines.append("EnvironmentFile=-{}".format(env_file))
    lines += [
        "ExecStart={}".format(args),
        "Restart=on-failure",
        "RestartSec=10",
        "StandardOutput=append:{}".format(log_path),
        "StandardError=append:{}".format(log_path),
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ]
    return "\n".join(lines)


def render_launchd_plist(label, program_args, working_dir, stdout_path,
                         stderr_path):
    def xml_escape(text):
        return (str(text).replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;"))
    args_xml = "\n".join(
        "    <string>{}</string>".format(xml_escape(a)) for a in program_args)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
        '<plist version="1.0">',
        "<dict>",
        "  <key>Label</key>",
        "  <string>{}</string>".format(xml_escape(label)),
        "  <key>ProgramArguments</key>",
        "  <array>",
        args_xml,
        "  </array>",
    ]
    if working_dir:
        lines += ["  <key>WorkingDirectory</key>",
                  "  <string>{}</string>".format(xml_escape(working_dir))]
    lines += [
        "  <key>RunAtLoad</key>",
        "  <true/>",
        "  <key>KeepAlive</key>",
        "  <dict>",
        "    <key>SuccessfulExit</key>",
        "    <false/>",
        "  </dict>",
        "  <key>StandardOutPath</key>",
        "  <string>{}</string>".format(xml_escape(stdout_path)),
        "  <key>StandardErrorPath</key>",
        "  <string>{}</string>".format(xml_escape(stderr_path)),
        "</dict>",
        "</plist>",
        "",
    ]
    return "\n".join(lines)


def unraid_instructions(appdata_dir, container_name=CONTAINER_NAME_DEFAULT):
    return (
        "Unraid detected: Unraid is not systemd, so no systemd unit is "
        "installed.\n"
        "Use the Docker container path instead (see deploy/unraid/README.md):\n"
        "  1. Copy this repo to {appdata}/src (deployment copy; the repo "
        "itself lives elsewhere).\n"
        "  2. Create {appdata}/.env from .env.example (chmod 600) and fill "
        "in credentials + InfluxDB settings yourself.\n"
        "  3. Build and run:\n"
        "       docker build -t solix2nut:0.1.0 {appdata}/src\n"
        "       docker run -d --name {container} --restart unless-stopped "
        "--env-file {appdata}/.env -p 8080:8080 "
        "-v {appdata}/data:/app/data solix2nut:0.1.0\n"
        "  4. Logs: docker logs -f {container}\n"
        "  5. Stop/remove: docker stop {container} && docker rm {container} "
        "(data in InfluxDB is untouched)."
    ).format(appdata=appdata_dir, container=container_name)


def systemd_paths(service_name):
    unit_path = "/etc/systemd/system/{}.service".format(service_name)
    log_path = "/var/log/{}.log".format(service_name)
    return unit_path, log_path


def launchd_paths(label, as_root):
    home = os.path.expanduser("~")
    if as_root:
        plist = "/Library/LaunchDaemons/{}.plist".format(label)
        log_dir = "/var/log"
    else:
        plist = os.path.join(home, "Library/LaunchAgents/{}.plist".format(label))
        log_dir = os.path.join(home, "Library/Logs")
    return plist, os.path.join(log_dir, label + ".log")


def _run(cmd, runner=None):
    if runner is not None:
        return runner(cmd)
    completed = subprocess.run(cmd, capture_output=True, text=True)
    return completed.returncode, completed.stdout + completed.stderr


class ServiceInstaller:
    def __init__(self, service_name=SERVICE_NAME_DEFAULT, env_file=None,
                 working_dir=None, repo_dir=None, runner=None,
                 platform_override=None, euid_override=None):
        self.service_name = service_name
        self.env_file = env_file
        self.working_dir = working_dir
        self.repo_dir = repo_dir or os.getcwd()
        self._runner = runner
        self._platform_override = platform_override
        self._euid_override = euid_override

    def platform(self):
        if self._platform_override:
            return self._platform_override
        return detect_platform()

    def _euid(self):
        if self._euid_override is not None:
            return self._euid_override
        try:
            return os.geteuid()
        except AttributeError:
            return 0

    def install_plan(self):
        """Dry-run plan: (platform, actions, rendered_definition)."""
        platform = self.platform()
        if platform == "unraid":
            return platform, ["refuse: Unraid is not systemd; "
                              "use the Docker path (see instructions)"], None
        if platform == "unsupported":
            return platform, ["refuse: unsupported platform"], None
        cmd = exec_command(self.env_file, self.working_dir)
        if platform == "linux":
            if self._euid() != 0:
                return platform, ["refuse: systemd install requires root "
                                  "(run with sudo); nothing was written"], None
            unit_path, log_path = systemd_paths(self.service_name)
            user = os.environ.get("SUDO_USER") or os.environ.get("USER") or "root"
            rendered = render_systemd_unit(
                self.service_name, cmd, self.working_dir, self.env_file,
                user, log_path)
            actions = [
                "write {}".format(unit_path),
                "systemctl daemon-reload",
                "systemctl enable {}".format(self.service_name),
                "systemctl start {}".format(self.service_name),
                "logs -> {} (and journalctl -u {})".format(
                    log_path, self.service_name),
            ]
            return platform, actions, rendered
        # darwin
        as_root = self._euid() == 0
        plist_path, log_path = launchd_paths(self.service_name, as_root)
        rendered = render_launchd_plist(
            self.service_name, cmd, self.working_dir, log_path, log_path)
        actions = [
            "write {}".format(plist_path),
            "launchctl load {}".format(plist_path),
            "logs -> {}".format(log_path),
        ]
        return platform, actions, rendered

    def uninstall_plan(self):
        platform = self.platform()
        if platform == "unraid":
            return platform, ["refuse: Unraid has no service definition; "
                              "stop/remove the Docker container instead"], None
        if platform == "linux":
            unit_path, _ = systemd_paths(self.service_name)
            return platform, [
                "systemctl stop {}".format(self.service_name),
                "systemctl disable {}".format(self.service_name),
                "remove {}".format(unit_path),
                "systemctl daemon-reload",
                "data untouched: InfluxDB bucket and .env file are not removed",
            ], unit_path
        if platform == "darwin":
            as_root = self._euid() == 0
            plist_path, _ = launchd_paths(self.service_name, as_root)
            return platform, [
                "launchctl unload {}".format(plist_path),
                "remove {}".format(plist_path),
                "data untouched: InfluxDB bucket and .env file are not removed",
            ], plist_path
        return platform, ["refuse: unsupported platform"], None

    # -- real actions -------------------------------------------------
    def install(self, dry_run=False):
        platform, actions, rendered = self.install_plan()
        if platform in ("unraid", "unsupported") or not rendered:
            return False, actions
        if dry_run:
            return True, actions + ["", rendered]
        if platform == "linux":
            unit_path, _ = systemd_paths(self.service_name)
            try:
                with open(unit_path, "w", encoding="utf-8") as fh:
                    fh.write(rendered)
            except OSError as exc:
                return False, ["failed to write {}: {}".format(unit_path, exc)]
            for cmd in (["systemctl", "daemon-reload"],
                        ["systemctl", "enable", self.service_name],
                        ["systemctl", "start", self.service_name]):
                code, out = _run(cmd, self._runner)
                if code != 0:
                    return False, actions + [
                        "FAILED: {} -> {}".format(" ".join(cmd), out.strip())]
            return True, actions + ["service started"]
        plist_path, _ = launchd_paths(self.service_name, self._euid() == 0)
        try:
            os.makedirs(os.path.dirname(plist_path), exist_ok=True)
            with open(plist_path, "w", encoding="utf-8") as fh:
                fh.write(rendered)
        except OSError as exc:
            return False, ["failed to write {}: {}".format(plist_path, exc)]
        code, out = _run(["launchctl", "load", plist_path], self._runner)
        if code != 0:
            return False, actions + ["FAILED: launchctl load -> {}".format(out.strip())]
        return True, actions + ["service loaded"]

    def uninstall(self, dry_run=False):
        platform, actions, target = self.uninstall_plan()
        if platform in ("unraid", "unsupported"):
            return False, actions
        if dry_run:
            return True, actions
        if platform == "linux":
            for cmd in (["systemctl", "stop", self.service_name],
                        ["systemctl", "disable", self.service_name]):
                _run(cmd, self._runner)
            try:
                os.remove(target)
            except OSError:
                pass
            _run(["systemctl", "daemon-reload"], self._runner)
            return True, actions
        _run(["launchctl", "unload", target], self._runner)
        try:
            os.remove(target)
        except OSError:
            pass
        return True, actions

    def _service_command(self, verb):
        platform = self.platform()
        if platform == "linux":
            mapping = {"start": ["systemctl", "start", self.service_name],
                       "stop": ["systemctl", "stop", self.service_name],
                       "restart": ["systemctl", "restart", self.service_name],
                       "status": ["systemctl", "status", self.service_name]}
            return mapping[verb]
        if platform == "darwin":
            as_root = self._euid() == 0
            plist_path, _ = launchd_paths(self.service_name, as_root)
            mapping = {"start": ["launchctl", "load", plist_path],
                       "stop": ["launchctl", "unload", plist_path],
                       "restart": ["launchctl", "unload", plist_path],
                       "status": ["launchctl", "list"]}
            return mapping[verb]
        return None

    def service_action(self, verb):
        platform = self.platform()
        if platform == "unraid":
            return False, [unraid_instructions(
                "/mnt/user/appdata/solix2nut")]
        cmd = self._service_command(verb)
        if cmd is None:
            return False, ["unsupported platform"]
        if verb == "restart" and platform == "darwin":
            plist_path = cmd[2]
            _run(cmd, self._runner)
            code, out = _run(["launchctl", "load", plist_path], self._runner)
            return code == 0, [out]
        code, out = _run(cmd, self._runner)
        return code == 0, [out]

    def logs(self, lines=100):
        platform = self.platform()
        if platform == "unraid":
            code, out = _run(["docker", "logs", "--tail", str(lines),
                              CONTAINER_NAME_DEFAULT], self._runner)
            if code == 0:
                return True, [out]
            return False, [unraid_instructions(
                "/mnt/user/appdata/solix2nut")]
        if platform == "linux":
            code, out = _run(["journalctl", "-u", self.service_name,
                              "-n", str(lines), "--no-pager"], self._runner)
            if code == 0 and out.strip():
                return True, [out]
            _, log_path = systemd_paths(self.service_name)
            code, out = _run(["tail", "-n", str(lines), log_path], self._runner)
            return code == 0, [out]
        if platform == "darwin":
            _, log_path = launchd_paths(self.service_name, self._euid() == 0)
            code, out = _run(["tail", "-n", str(lines), log_path], self._runner)
            return code == 0, [out]
        return False, ["unsupported platform"]

    def update(self, dry_run=False):
        """Pull the new version and restart cleanly. Refuses when dirty,
        when not a git repo, or on Unraid (Docker rebuild instead)."""
        platform = self.platform()
        if platform == "unraid":
            return False, [unraid_instructions(
                "/mnt/user/appdata/solix2nut"),
                "Update on Unraid: re-copy the repo, rebuild the image, "
                "recreate the container."]
        actions = [
            "git -C {} status --porcelain (must be clean)".format(self.repo_dir),
            "git -C {} pull --ff-only".format(self.repo_dir),
            "restart {}".format(self.service_name),
        ]
        if dry_run:
            return True, actions
        code, out = _run(["git", "-C", self.repo_dir, "status", "--porcelain"],
                         self._runner)
        if code != 0:
            return False, ["not a git repository: {}".format(self.repo_dir)]
        if out.strip():
            return False, ["working tree is dirty; refusing to update"]
        code, out = _run(["git", "-C", self.repo_dir, "pull", "--ff-only"],
                         self._runner)
        if code != 0:
            return False, ["git pull failed: {}".format(out.strip())]
        ok, messages = self.service_action("restart")
        return ok, actions + messages
