"""Local QA entry point. Each HTTP request opens its own SSH channel to the fixed backend."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import subprocess
from threading import BoundedSemaphore, Timer


OFFLINE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>民航合规问答 · 暂时无法连接</title>
<style>body{font:17px/1.7 system-ui,sans-serif;color:#183630;max-width:32em;margin:15vh auto;padding:1.5em}
h1{font-size:1.55em}a{display:inline-block;padding:.5em 1em;background:#126454;color:white;
border-radius:.45em;text-decoration:none}small{color:#46635c}</style>
<small>民航合规问答</small><h1>暂时连不上问答服务器</h1>
<p>本机入口已打开。请在网络恢复后重新连接。如果仍然失败，请双击桌面上的“民航合规问答”检查服务器。</p>
<a href="/chat">重新连接</a></html>""".encode()
DESTINATION = "127.0.0.1:18781"
MAX_BODY = 1024 * 1024
# Server work is bounded at 35s. Include SSH handshake, serialization and cleanup.
CHANNEL_SECONDS = 50


def exchange(command, request):
    # Uvicorn may abandon an in-flight turn if stdin is closed before the response.
    # Wait for the remote HTTP "Connection: close" instead of using communicate(input=...).
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as ssh:
        deadline = Timer(CHANNEL_SECONDS, ssh.kill)
        deadline.start()
        try:
            ssh.stdin.write(request)
            ssh.stdin.flush()
            reply = ssh.stdout.read()
            if ssh.wait() != 0 or not reply.startswith(b"HTTP/1."):
                raise OSError("SSH channel closed")
            return reply
        finally:
            deadline.cancel()
            if ssh.poll() is None:
                ssh.kill()


class DialogueRequest(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *args):
        # Keep questions, paths and session credentials out of local logs.
        pass

    def unavailable(self):
        page = self.command == "GET" and self.path.split("?", 1)[0] in ("/", "/chat")
        data = OFFLINE if page else json.dumps({
            "detail": "连接已中断，请在网络恢复后刷新查看上一轮记录。系统没有自动重发。"
        }, ensure_ascii=False).encode()
        self.send_response(503)
        self.send_header("Content-Type", ("text/html" if page else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def forward(self):
        # One request per connection. Never replay a turn with an unknown outcome.
        self.close_connection = True
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"):
            return self.send_error(403)
        if self.headers.get("Origin", "http://" + host) != "http://" + host:
            return self.send_error(403)
        if (not self.path.startswith("/") or "Transfer-Encoding" in self.headers
                or len(self.headers.get_all("Content-Length", [])) > 1):
            return self.send_error(400)
        length = self.headers.get("Content-Length", "0")
        if not re.fullmatch("[0-9]{1,9}", length) or int(length) > MAX_BODY:
            return self.send_error(413)
        body = self.rfile.read(int(length)) if int(length) else b""
        if len(body) != int(length):
            return self.send_error(400)
        headers = [f"{self.command} {self.path} HTTP/1.1", f"Host: {host}", "Connection: close",
                   f"Content-Length: {len(body)}"]
        for field in ("Content-Type", "Authorization", "Accept", "Range"):
            value = self.headers.get(field)
            if value is not None:
                if "\n" in value or "\r" in value:
                    return self.send_error(400)
                headers.append(f"{field}: {value}")
        request = ("\r\n".join(headers) + "\r\n\r\n").encode("latin-1") + body
        if not self.server.slots.acquire(blocking=False):
            return self.unavailable()
        try:
            reply = exchange(self.server.command, request)
        except OSError:
            return self.unavailable()
        finally:
            self.server.slots.release()
        self.wfile.write(reply)

    do_GET = do_HEAD = do_POST = do_DELETE = forward


class DialogueGateway(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, port, ssh, server):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._@-]*", server):
            raise ValueError("Invalid SSH destination")
        self.command = [ssh, "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                        "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=10",
                        "-o", "ServerAliveCountMax=2", "-W", DESTINATION, server]
        self.slots = BoundedSemaphore(8)
        super().__init__(("127.0.0.1", port), DialogueRequest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--ssh", required=True)
    parser.add_argument("--server", required=True)
    args = parser.parse_args()
    with DialogueGateway(args.port, args.ssh, args.server) as gateway:
        gateway.serve_forever()
