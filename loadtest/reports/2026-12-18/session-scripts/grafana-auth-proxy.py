#!/usr/bin/env python3
"""세션 한정 Grafana 인증 프록시: 127.0.0.1:3001 → 127.0.0.1:3000, 요청마다 Basic 인증 헤더를 붙인다.
headless Chrome 캡처(d078-capture-shots.sh)가 로그인 없이 d-solo URL 을 열게 하려는 것이다(2026-10-26 세션과 같은 방식).
  python3 loadtest/reports/2026-12-08/session-scripts/grafana-auth-proxy.py &
"""
import base64
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = ("127.0.0.1", 3000)
AUTH = "Basic " + base64.b64encode(b"admin:admin").decode()
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "authorization", "cookie"}


class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _forward(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        headers["Authorization"] = AUTH
        headers["Host"] = "%s:%d" % UPSTREAM
        conn = http.client.HTTPConnection(*UPSTREAM, timeout=60)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except OSError as e:
            self.send_error(502, str(e))
            return
        finally:
            conn.close()
        self.send_response(resp.status, resp.reason)
        for k, v in resp.getheaders():
            if k.lower() not in HOP and k.lower() != "content-length":
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = _forward

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 3001), Proxy).serve_forever()
