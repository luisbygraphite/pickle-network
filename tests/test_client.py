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


if __name__ == "__main__":
    unittest.main()
