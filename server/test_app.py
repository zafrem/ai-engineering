import os
import tempfile
import unittest
from unittest import mock

import app
import appcore


class AppCore(unittest.TestCase):
    def test_login_item_on_and_off(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(appcore.login_item_enabled(d))
            appcore.set_login_item(True, d)
            self.assertTrue(appcore.login_item_enabled(d))
            appcore.set_login_item(False, d)
            self.assertEqual(os.listdir(d), [])

    def test_github_token_never_reaches_agents(self):
        base = {"PATH": "/usr/bin", "TASKS_GITHUB_TOKEN": "inherited"}
        settings = dict(appcore.DEFAULTS)
        for name in appcore.SERVICES:
            self.assertEqual(appcore.child_env(name, settings, base, token=lambda: "t")["TASKS_GITHUB_TOKEN"], "t")
        self.assertNotIn("TASKS_GITHUB_TOKEN", appcore.child_env(name, settings, base, token=lambda: ""))

    def test_token_stays_out_of_the_command_line(self):
        run = mock.Mock(return_value=mock.Mock(returncode=0))
        token = "github_pat_" + "a" * 30
        appcore.set_github_token(token, run=run)
        self.assertNotIn(token, " ".join(run.call_args.args[0]))
        with self.assertRaises(ValueError):
            appcore.set_github_token('x" -s other', run=run)

    def test_commands(self):
        s = appcore.Services(dict(appcore.DEFAULTS))
        self.assertEqual(s.command("relay")[-3:], ["--run", "relay", "push"])
        self.assertIn("--root", s.command("agents"))

    def test_paired_devices_are_listed_and_removed(self):
        calls = []

        def call(url, token, method, path, body=None):
            calls.append((method, path))
            return {"devices": [{"id": "dev-1", "name": "phone"}]}

        with mock.patch.object(app.relay, "settings", lambda: ("u", "t")), mock.patch.object(app.relay, "call", call):
            self.assertEqual(app.paired_devices(), [{"id": "dev-1", "name": "phone"}])
            app.remove_device("dev-1&x")
        self.assertEqual(calls, [("GET", "/api/devices"), ("DELETE", "/api/devices?id=dev-1%26x")])


if __name__ == "__main__":
    unittest.main()
