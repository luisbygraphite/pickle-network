import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pickle_network import client as pn
from pickle_network.devices import Devices

OPENSSL = shutil.which("openssl")


class CryptoCase(unittest.TestCase):
    def test_pure_python_keygen_and_sealed_bundle(self):
        with mock.patch.object(pn.shutil, "which", return_value=None):
            private_pem = pn.generate_private_pem(1024)
        public_pem = pn.public_pem_from_private(pn.load_private_key(private_pem))
        payload = {"url": "https://mac.example", "token": "pn_12345678_" + "a" * 43,
                   "access": {"client_id": "id.access", "client_secret": "s" * 64}, "note": "긴 값" * 200}
        bundle = pn.seal(payload, public_pem)
        self.assertTrue(bundle.startswith("pn1e."))
        self.assertEqual(pn.open_bundle(bundle, private_pem), payload)
        tampered = bundle[:-4] + ("AAAA" if not bundle.endswith("AAAA") else "BBBB")
        with self.assertRaises(ValueError):
            pn.open_bundle(tampered, private_pem)

    def test_sealed_bundle_rejects_every_altered_part(self):
        with mock.patch.object(pn.shutil, "which", return_value=None):
            private_pem = pn.generate_private_pem(1024)
        bundle = pn.seal({"token": "t"}, pn.public_pem_from_private(pn.load_private_key(private_pem)))
        blob = pn._unb64u(bundle[len(pn.BUNDLE_SEALED):])
        wrapped = 2 + int.from_bytes(blob[:2], "big")
        samples = [blob[:i] + bytes([blob[i] ^ 1]) + blob[i + 1:]
                   for i in (0, 1, 2, wrapped - 1, wrapped, wrapped + 15, wrapped + 16, wrapped + 47, wrapped + 48, -1)
                   for i in [i % len(blob)]]
        samples += [blob[:n] for n in range(0, len(blob), 7)] + [blob + b"x", b"\xff\xff" + blob[2:], b"\0\0" + blob[2:]]
        for sample in samples:
            with self.assertRaises(ValueError):
                pn.open_bundle(pn.BUNDLE_SEALED + pn._b64u(sample), private_pem)

    def test_reused_bundle_is_refused_after_repair(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        devices = Devices(tmp / "devices.json")
        _, token = devices.create("pickle")
        old = pn.open_bundle(pn.plain_bundle({"token": token}))["token"]
        self.assertIsNotNone(devices.verify(old))
        devices.revoke("pickle")
        _, fresh = devices.create("pickle")
        self.assertIsNone(devices.verify(old))
        self.assertIsNotNone(devices.verify(fresh))

    def test_plain_bundle(self):
        payload = {"url": "http://127.0.0.1:1", "token": "t"}
        self.assertEqual(pn.open_bundle(pn.plain_bundle(payload)), payload)

    @unittest.skipUnless(OPENSSL, "openssl 없음")
    def test_damaged_key_and_bundle_name_the_problem(self):
        with mock.patch.object(pn.shutil, "which", return_value=None):
            lines = pn.generate_private_pem(1024).splitlines()
        for index in range(1, len(lines) // 2):
            with self.assertRaisesRegex(ValueError, "손상"):
                pn.load_private_key("\n".join(lines[:index] + lines[index + 1:]))
        with self.assertRaisesRegex(ValueError, "손상"):
            pn.open_bundle(pn.BUNDLE_PLAIN + "gYGB")

    def test_oaep_interop_with_openssl(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            key = tmp / "key.pem"
            subprocess.run([OPENSSL, "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                            "-out", str(key)], check=True, capture_output=True)
            pub = tmp / "pub.pem"
            subprocess.run([OPENSSL, "pkey", "-in", str(key), "-pubout", "-out", str(pub)], check=True, capture_output=True)
            oaep = ["-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256", "-pkeyopt", "rsa_mgf1_md:sha256"]
            message = os.urandom(32)
            (tmp / "m").write_bytes(message)
            subprocess.run([OPENSSL, "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-in", str(tmp / "m"),
                            "-out", str(tmp / "c")] + oaep, check=True, capture_output=True)
            private = pn.load_private_key(key.read_text())
            self.assertEqual(pn.oaep_decrypt(private, (tmp / "c").read_bytes()), message)
            (tmp / "c2").write_bytes(pn.oaep_encrypt(pn.load_public_key(pub.read_text()), message))
            done = subprocess.run([OPENSSL, "pkeyutl", "-decrypt", "-inkey", str(key), "-in", str(tmp / "c2")] + oaep,
                                  check=True, capture_output=True)
            self.assertEqual(done.stdout, message)
            self.assertEqual(pn.public_pem_from_private(private).split(), pub.read_text().split())
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
