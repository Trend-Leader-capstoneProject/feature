import copy
import unittest
from argparse import Namespace
from unittest.mock import patch

import preflight as p
from contract import Hold

IMAGE = "sha256:" + "a" * 64


def runtime(role):
    return {
        "Name": "/" + p.NAMES[role], "Image": IMAGE,
        "State": {"Running": True},
        "Config": {"Cmd": ["uvicorn"], "Env": ["JWT_SECRET_KEY=synthetic"]},
        "HostConfig": {"ReadonlyRootfs": True, "CapDrop": ["ALL"],
                       "Privileged": False, "RestartPolicy": {"Name": "no"}},
        "NetworkSettings": {"Networks": {p.NET: {}, p.PROXY: {"Aliases": [
            "trend-leader-reader-api" if role == "reader" else p.NAMES[role]
        ]}}},
        "Mounts": ([{"Type": "bind", "Destination": dest, "RW": False}
                    for dest in ("/run/secrets/api_jwt_secret",
                                 "/run/secrets/reader_password")]
                   if role == "reader" else [{"Type": "volume",
                   "Name": "trend_leader_exhibition_profile_images",
                   "Destination": "/app/var/profile-images", "RW": True}]),
    }


class PreflightTests(unittest.TestCase):
    def test_roles(self):
        for role in p.NAMES:
            c = runtime(role)
            p.validate_runtime(role, c, IMAGE, p.fingerprint(c))

    def test_drift(self):
        original = runtime("reader")
        for field, bad in [("Privileged", True), ("ReadonlyRootfs", False),
                           ("RestartPolicy", {"Name": "always"})]:
            c = copy.deepcopy(original)
            c["HostConfig"][field] = bad
            with self.subTest(field=field), self.assertRaises(Hold):
                p.validate_runtime("reader", c, IMAGE, p.fingerprint(original))

    def test_mount_and_alias(self):
        original = runtime("reader")
        c = copy.deepcopy(original)
        c["Mounts"][0]["RW"] = True
        with self.assertRaises(Hold):
            p.validate_runtime("reader", c, IMAGE, p.fingerprint(original))
        c = copy.deepcopy(original)
        c["NetworkSettings"]["Networks"][p.PROXY]["Aliases"] = []
        with self.assertRaises(Hold):
            p.validate_runtime("reader", c, IMAGE, p.fingerprint(original))

    def test_read_only_command_boundary(self):
        with patch.object(p, "read_command", return_value="[{}]") as read:
            p.inspect("container", p.NAMES["reader"])
        self.assertEqual(read.call_args.args[0], [
            "/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
            "container", "inspect", p.NAMES["reader"],
        ])

    def test_timer_hold(self):
        reader, auth = runtime("reader"), runtime("auth")
        args = Namespace(image=IMAGE, reader_fingerprint=p.fingerprint(reader),
                         auth_fingerprint=p.fingerprint(auth))
        with patch.object(p, "inspect", side_effect=[reader, auth,
                {"State": {"Health": {"Status": "healthy"}}}, {"Internal": True}]), \
                patch.object(p, "read_command", return_value=
                             "ActiveState=active\nUnitFileState=enabled\n"):
            with self.assertRaisesRegex(Hold, "SUPPLY_NOT_INACTIVE"):
                p.check(args)


if __name__ == "__main__":
    unittest.main()
