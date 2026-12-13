import unittest

from solix2nut.service import (ServiceInstaller, detect_platform,
                                  render_launchd_plist, render_systemd_unit,
                                  unraid_instructions)


class DetectTest(unittest.TestCase):
    def test_unraid_wins_over_linux(self):
        self.assertEqual(
            detect_platform("linux", "NAME=Unraid\n", True), "unraid")
        self.assertEqual(
            detect_platform("linux", "NAME=\"Unraid\"\n", False), "unraid")
        self.assertEqual(detect_platform("linux", "NAME=Debian\n", False),
                         "linux")
        self.assertEqual(detect_platform("darwin", "", False), "darwin")
        self.assertEqual(detect_platform("win32", "", False), "unsupported")


class RenderTest(unittest.TestCase):
    def test_systemd_unit(self):
        unit = render_systemd_unit(
            "solix2nut", ["solix2nut", "run", "--env-file", "/x/.env"],
            "/srv/app", "/x/.env", "sherm", "/var/log/solix2nut.log")
        self.assertIn("Restart=on-failure", unit)
        self.assertIn("RestartSec=10", unit)
        self.assertIn("EnvironmentFile=-/x/.env", unit)
        self.assertIn("StandardOutput=append:/var/log/solix2nut.log", unit)
        self.assertIn("WantedBy=multi-user.target", unit)

    def test_launchd_plist(self):
        plist = render_launchd_plist(
            "solix2nut", ["solix2nut", "run"], "/srv/app",
            "/tmp/a.log", "/tmp/a.log")
        self.assertIn("<key>RunAtLoad</key>", plist)
        self.assertIn("<key>KeepAlive</key>", plist)
        self.assertIn("StandardOutPath", plist)
        self.assertNotIn("systemctl", plist)
        self.assertNotIn("StandardOutput", plist)


class InstallerDryRunTest(unittest.TestCase):
    def test_linux_install_plan_requires_root(self):
        installer = ServiceInstaller(platform_override="linux",
                                    euid_override=1000)
        platform, actions, rendered = installer.install_plan()
        self.assertEqual(platform, "linux")
        self.assertIsNone(rendered)
        self.assertTrue(any("requires root" in a for a in actions))

    def test_linux_install_plan_as_root(self):
        installer = ServiceInstaller(platform_override="linux",
                                    euid_override=0)
        platform, actions, rendered = installer.install_plan()
        self.assertIn("Restart=on-failure", rendered)
        self.assertTrue(any(a.startswith("write /etc/systemd/system/")
                            for a in actions))

    def test_darwin_install_plan(self):
        installer = ServiceInstaller(platform_override="darwin",
                                    euid_override=501)
        platform, actions, rendered = installer.install_plan()
        self.assertIn("LaunchAgents", actions[0])
        self.assertIn("RunAtLoad", rendered)

    def test_unraid_install_refuses(self):
        installer = ServiceInstaller(platform_override="unraid")
        platform, actions, rendered = installer.install_plan()
        self.assertIsNone(rendered)
        self.assertTrue(any("Unraid" in a for a in actions))
        ok, messages = installer.install(dry_run=True)
        self.assertFalse(ok)
        text = unraid_instructions("/mnt/user/appdata/solix2nut")
        self.assertIn("docker run", text)
        self.assertIn("unless-stopped", text)

    def test_uninstall_dry_run_shows_removals_and_data_untouched(self):
        installer = ServiceInstaller(platform_override="linux",
                                    euid_override=0)
        platform, actions, target = installer.uninstall_plan()
        self.assertIn("/etc/systemd/system/solix2nut.service", actions[2])
        self.assertTrue(any("data untouched" in a.lower() or
                            "InfluxDB bucket" in a for a in actions))
        ok, messages = installer.uninstall(dry_run=True)
        self.assertTrue(ok)
        self.assertIn("remove", " ".join(messages).lower())

    def test_update_dry_run(self):
        installer = ServiceInstaller(platform_override="linux",
                                    euid_override=0, repo_dir="/srv/repo")
        ok, actions = installer.update(dry_run=True)
        self.assertTrue(ok)
        self.assertTrue(any("pull --ff-only" in a for a in actions))


if __name__ == "__main__":
    unittest.main()
