import socket
import unittest

from quick_connect.wsproto import recv_text, send_text


class WsprotoTests(unittest.TestCase):
    def test_masked_text_roundtrip(self):
        a, b = socket.socketpair()
        try:
            send_text(a, '{"type":"ok"}', masked=True)
            self.assertEqual(recv_text(b), '{"type":"ok"}')
        finally:
            a.close()
            b.close()


if __name__ == "__main__":
    unittest.main()
