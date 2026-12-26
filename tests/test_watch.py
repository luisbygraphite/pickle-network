import contextlib
import io
import json
import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from pickle_network import cli, launchd, watch

LOCAL, REMOTE = {"url": "http://local"}, {"url": "https://remote"}
UP = {"ok": True, "ms": 1, "reason": None}
DOWN = {"ok": False, "ms": 1, "reason": "TimeoutError"}


class WatchCase(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="pn-test-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for item in (mock.patch.dict("os.environ", {"PICKLE_NETWORK_HOME": str(tmp)}), mock.patch.object(watch.time, "sleep")):
            item.start()
            self.addCleanup(item.stop)
        self.kicked = []

    def check(self, answers, heal=True, online=True, disabled=False):
        def reach(config, *unused):
            rows = answers["local" if config is LOCAL else "remote"]
            return dict(rows.pop(0) if len(rows) > 1 else rows[0])
        with mock.patch.object(watch, "reach", reach), mock.patch.object(watch, "online", return_value=online), \
                mock.patch.object(launchd, "disabled", return_value=disabled), \
                mock.patch.object(launchd, "status", return_value={"loaded": True}), \
                mock.patch.object(launchd, "kickstart", lambda label: self.kicked.append(label) or True):
            return watch.check(LOCAL, REMOTE, heal=heal)

    def test_hung_tunnel_restarts_once(self):
        result = self.check({"local": [UP], "remote": [DOWN, DOWN, UP]})
        self.assertTrue(result["ok"])
        self.assertEqual(result["segments"][1]["healed"], "restarted")
        again = self.check({"local": [UP], "remote": [DOWN]})
        self.assertEqual(again["segments"][1]["healed"], "too_soon")
        self.assertEqual(self.kicked, [launchd.TUNNEL_LABEL])

    def test_hung_server_restarts_and_hides_tunnel(self):
        result = self.check({"local": [DOWN], "remote": [UP]}, heal=False)
        self.assertEqual([r["name"] for r in result["segments"]], ["server"])
        self.assertTrue(self.check({"local": [DOWN, UP], "remote": [UP]})["ok"])
        self.assertEqual(self.kicked, [launchd.SERVER_LABEL])

    def test_offline_mac_and_user_stop_are_left_alone(self):
        self.assertEqual(self.check({"local": [UP], "remote": [DOWN]}, online=False)["segments"][1]["reason"], "mac_offline")
        self.assertEqual(self.check({"local": [UP], "remote": [DOWN]}, disabled=True)["segments"][1]["healed"], "stopped")
        self.assertEqual(self.kicked, [])


class RoomAskCase(unittest.TestCase):
    def ask(self, replies):
        calls = []

        def request(method, path, **unused):
            calls.append(method)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        args = types.SimpleNamespace(agent="pickle", key="k", text="질문", wait=60)
        out = io.StringIO()
        with mock.patch.object(cli, "local_client", return_value=types.SimpleNamespace(request=request)), \
                mock.patch.object(cli.time, "sleep"), contextlib.redirect_stdout(out):
            code = cli.cmd_room_ask(args)
        return code, json.loads(out.getvalue()), calls

    def test_server_restart_keeps_question(self):
        waiting, lost = {"ask": {"id": "a", "state": "waiting"}}, {"error": {"code": "not_found"}}
        done = {"ask": {"id": "a", "state": "answered", "reply": "좋아요"}}
        code, value, calls = self.ask([(202, waiting), ConnectionRefusedError(), (404, lost), (202, waiting), (200, done)])
        self.assertEqual((code, value["answer"]), (0, "좋아요"))
        self.assertEqual(calls, ["POST", "GET", "GET", "POST", "GET"])

    def test_refusal_is_not_repeated(self):
        code, value, calls = self.ask([(404, {"error": {"code": "not_joined"}})])
        self.assertEqual((code, value["error"], calls), (2, "not_joined", ["POST"]))


if __name__ == "__main__":
    unittest.main()
