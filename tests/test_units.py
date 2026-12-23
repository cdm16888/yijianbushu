import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import deploy_node as dn


class TestParse(unittest.TestCase):
    def test_parse_hy2(self):
        uri = (
            "hysteria2://testpass123@203.0.113.10:8443/"
            "?sni=www.apple.com&insecure=1#%E9%9F%A9%E5%9B%BD%E8%8A%82%E7%82%B9"
        )
        info = dn._parse_uri(uri)
        self.assertEqual(info["scheme"], "hysteria2")
        self.assertEqual(info["host"], "203.0.113.10")
        self.assertEqual(info["port"], 8443)
        self.assertEqual(info["password"], "testpass123")
        self.assertEqual(info["insecure"], "1")
        self.assertEqual(info["name"], "韩国节点")

    def test_parse_vless(self):
        uri = (
            "vless://11111111-2222-3333-4444-555555555555@203.0.113.10:443"
            "?encryption=none&flow=xtls-rprx-vision&security=reality"
            "&sni=www.apple.com&fp=chrome&pbk=PUBKEY&sid=0123abcd&type=tcp#Reality"
        )
        info = dn._parse_uri(uri)
        self.assertEqual(info["scheme"], "vless")
        self.assertEqual(info["uuid"], "11111111-2222-3333-4444-555555555555")
        self.assertEqual(info["flow"], "xtls-rprx-vision")
        self.assertEqual(info["pbk"], "PUBKEY")
        self.assertEqual(info["sid"], "0123abcd")

    def test_decode_subscription(self):
        raw = "hysteria2://pass@203.0.113.10:8443/?sni=www.apple.com&insecure=1#HY2\n"
        encoded = base64.b64encode(raw.encode()).decode()
        uris = dn._decode_subscription(encoded)
        self.assertEqual(len(uris), 1)
        self.assertTrue(uris[0].startswith("hysteria2://"))


if __name__ == "__main__":
    unittest.main()
