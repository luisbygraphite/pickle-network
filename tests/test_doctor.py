import contextlib
import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pickle_network import cli, launchd
from pickle_network.paths import ensure_home


class DoctorCase(unittest.TestCase):
    def doctor(self, stopped: str) -> tuple:
        tmp = Path(tempfile.mkdtemp(prefix="pn-test-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with mock.patch.dict("os.environ", {"PICKLE_NETWORK_HOME": str(tmp / "home")}):
            os.chmod(ensure_home(), 0o700)
            config = dict(cli.load_config(), tunnel={"mode": "token"}, public_url="https://mac.example")

            def status(label):
                return {"loaded": True, "installed": True, "state": "waiting" if label == stopped else "running", "pid": 1}

            def answer(client, *unused, **unused_too):
                if stopped == launchd.SERVER_LABEL:
                    raise ConnectionRefusedError("refused")
                return 200, {"ok": True, "agents": {"claude": "1"}}
            out = io.StringIO()
            with mock.patch.object(cli, "load_config", return_value=config), \
                    mock.patch.object(cli, "local_token", return_value="pn_00000000_" + "a" * 43), \
                    mock.patch.object(launchd, "status", status), mock.patch.object(cli.pn.Client, "request", answer), \
                    mock.patch.object(cli, "_remote_check", return_value=0), contextlib.redirect_stdout(out):
                return cli.cmd_doctor(None), out.getvalue()

    def test_server_only_stop_fails_while_tunnel_is_fine(self):
        code, text = self.doctor(launchd.SERVER_LABEL)
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] 서버 LaunchAgent", text)
        self.assertIn("[OK  ] 터널 LaunchAgent", text)

    def test_all_running_passes(self):
        self.assertEqual(self.doctor("")[0], 0)


if __name__ == "__main__":
    unittest.main()
