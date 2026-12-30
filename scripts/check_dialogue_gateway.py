"""Offline checks for the Windows dialogue entry point. No server or model required."""
from http.client import HTTPConnection
import json
import sys
from threading import Thread
import unittest
from unittest.mock import patch

from dialogue_gateway import DialogueGateway, exchange


OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"


class GatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = DialogueGateway(0, "ssh.exe", "test-host")
        cls.port = cls.server.server_port
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, path, method="GET", body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_network_change_keeps_local_port_and_next_request_recovers(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        with patch("dialogue_gateway.exchange", side_effect=[OK, OSError(), OK]) as send:
            self.assertEqual(self.request("/chat")[0], 200)
            status, body = self.request("/chat")
            self.assertEqual(status, 503)
            self.assertIn('href="/chat"', body.decode())
            self.assertEqual(self.request("/chat")[0], 200)
            self.assertEqual(send.call_count, 3)
            self.assertEqual(send.call_args.args[0][-3:], ["-W", "127.0.0.1:18781", "test-host"])

    def test_interrupted_turn_is_sent_only_once(self):
        data = json.dumps({"message": "E1 原文"}, ensure_ascii=False).encode()
        headers = {"Authorization": "Bearer test-value", "Content-Type": "application/json",
                   "Origin": f"http://127.0.0.1:{self.port}", "Cookie": "unrelated=value"}
        with patch("dialogue_gateway.exchange", side_effect=OSError()) as send:
            status, body = self.request("/sessions/turns", "POST", data, headers)
            self.assertEqual(status, 503)
            self.assertIn("没有自动重发", json.loads(body)["detail"])
            send.assert_called_once()
            request = send.call_args.args[1]
            self.assertIn(b"Authorization: Bearer test-value\r\n", request)
            self.assertNotIn(b"Cookie:", request)
            self.assertTrue(request.endswith(b"\r\n\r\n" + data))

    def test_foreign_origins_and_ambiguous_body_do_not_reach_ssh(self):
        with patch("dialogue_gateway.exchange") as send:
            for header in ({"Host": "wrong.invalid"}, {"Origin": "https://wrong.invalid"}):
                self.assertEqual(self.request("/ask", "POST", b"{}", header)[0], 403)
            self.assertEqual(self.request("/ask", "POST", b"", {"Transfer-Encoding": "chunked"})[0], 400)
            self.assertEqual(self.request("/ask", "POST", b"", {"Content-Length": "2000000"})[0], 413)
            send.assert_not_called()

    def test_stalled_channel_is_closed_without_a_second_request(self):
        peer = "import sys,time; sys.stdin.buffer.read(1); time.sleep(8)"
        with patch("dialogue_gateway.CHANNEL_SECONDS",.25):
            with self.assertRaises(OSError):
                exchange([sys.executable, "-I", "-c", peer], b"x")

    def test_keep_stdin_open_while_server_computes(self):
        # Simulate a backend that cancels work when it sees EOF before writing its answer.
        payload = b"GET /health HTTP/1.1\r\nConnection: close\r\n\r\n"
        peer = ("import os,sys,threading\n"
                f"assert sys.stdin.buffer.read({len(payload)}) == {payload!r}\n"
                "closed=threading.Event()\n"
                "def watch():\n"
                "    if not os.read(0,1): closed.set()\n"
                "threading.Thread(target=watch,daemon=True).start()\n"
                "if closed.wait(0.15): sys.exit(1)\n"
                f"sys.stdout.buffer.write({OK!r})\n")
        self.assertEqual(exchange([sys.executable, "-I", "-c", peer], payload), OK)


if __name__ == "__main__":
    unittest.main()
