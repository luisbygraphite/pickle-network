import json
import socket
import threading
import unittest
from pathlib import Path
from unittest import mock

from pickle_network import client as pn


class ClientPathCase(unittest.TestCase):
    def test_shell_expanded_home_returns_to_tilde(self):
        home = str(Path.home())
        self.assertEqual(pn.mac_path(home + "/work/a.txt"), "~/work/a.txt")
        self.assertEqual(pn.mac_path(home), "~")
        self.assertEqual(pn.mac_path("~/x"), "~/x")
        self.assertEqual(pn.mac_path("/opt/data"), "/opt/data")
        self.assertEqual(pn.mac_path(home + "other/x"), home + "other/x")
        self.assertIsNone(pn.mac_path(None))


class ClientProxyCase(unittest.TestCase):
    config = {"url": "https://room.example.com", "token": "t"}

    def connection(self, env: dict):
        with mock.patch.dict("os.environ", env, clear=True), \
                mock.patch("urllib.request.getproxies", pn.urllib.request.getproxies_environment), \
                mock.patch("urllib.request.proxy_bypass", pn.urllib.request.proxy_bypass_environment):
            return pn.Client(self.config)._connection(5)

    def test_direct_without_proxy(self):
        self.assertEqual(self.connection({}).host, "room.example.com")

    def test_no_proxy_host_stays_direct(self):
        env = {"HTTPS_PROXY": "http://127.0.0.1:3128", "NO_PROXY": "room.example.com"}
        self.assertEqual(self.connection(env).host, "room.example.com")

    def test_connect_goes_through_environment_proxy(self):
        seen = []
        with socket.create_server(("127.0.0.1", 0)) as server:
            def serve():
                peer, _ = server.accept()
                with peer:
                    seen.append(peer.recv(4096).decode("ascii"))
                    peer.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            worker = threading.Thread(target=serve)
            worker.start()
            conn = self.connection({"HTTPS_PROXY": "http://user:p%%40ss@127.0.0.1:%d" % server.getsockname()[1]})
            with self.assertRaises(OSError):
                conn.request("GET", "/v1/hello", headers={"Authorization": "Bearer t"})
            worker.join(5)
        self.assertTrue(seen[0].startswith("CONNECT room.example.com:443 "))
        self.assertIn("Proxy-Authorization: Basic dXNlcjpwQHNz", seen[0])
        self.assertNotIn("Bearer", seen[0])


class ClientBrokenTransferCase(unittest.TestCase):
    CUT = b'HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n{"ok": tr'
    DONE = b'HTTP/1.1 200 OK\r\nContent-Length: 45\r\nConnection: close\r\n\r\n' \
           b'{"ok": true, "job": {"state": "succeeded"  }}'

    def serve(self, replies: list) -> tuple:
        server = socket.create_server(("127.0.0.1", 0))
        seen = []

        def loop():
            for reply in replies:
                peer, _ = server.accept()
                with peer:
                    raw = peer.recv(65536)
                    while b"\r\n\r\n" in raw and not raw.endswith(b"}"):
                        raw += peer.recv(65536)
                    seen.append(raw.split(b"\r\n\r\n", 1)[1])
                    peer.sendall(reply)
        worker = threading.Thread(target=loop, daemon=True)
        worker.start()
        self.addCleanup(server.close)
        return pn.Client({"url": "http://127.0.0.1:%d" % server.getsockname()[1], "token": "t"}), seen

    def test_cut_and_dropped_responses_retry_with_same_id(self):
        client, seen = self.serve([self.CUT, b"", self.DONE])
        with mock.patch.object(pn.time, "sleep"):
            status, value = pn._submit(client, "/v1/run", {"command": "true"}, 0)
        self.assertEqual((status, value["job"]["state"]), (200, "succeeded"))
        self.assertEqual(len(seen), 3)
        self.assertEqual(len({json.loads(raw)["request_id"] for raw in seen}), 1)

    def test_cut_response_is_an_oserror(self):
        client, _ = self.serve([self.CUT])
        with self.assertRaises(OSError):
            client.request("POST", "/v1/run", body={})


if __name__ == "__main__":
    unittest.main()
