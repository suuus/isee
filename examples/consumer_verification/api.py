"""Loopback reference transport; deploy identity and network boundaries independently."""

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from examples.guarded_mail.transport import Client
from isee.consumer_store import VerificationError, canonical, require


class ApiClient(Client):
    def call(self, operation, **arguments):
        return self.request("POST", "/call", {"operation": operation, "arguments": arguments})


def server(controller, port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            try:
                require(self.path == "/call" and not self.headers.get("Transfer-Encoding"), "unsupported request")
                require(len(self.headers.get_all("Content-Length", [])) == 1, "one content length is required")
                length = int(self.headers["Content-Length"])
                require(0 < length <= 128000 and self.headers.get_content_type() == "application/json", "invalid request body")
                self.connection.settimeout(10)
                value = json.loads(self.rfile.read(length))
                require(isinstance(value, dict) and set(value) == {"operation", "arguments"}, "invalid call envelope")
                header = self.headers.get("Authorization", "")
                require(header.startswith("Bearer "), "credential required")
                result, status = controller.call(header[len("Bearer "):], value["operation"], value["arguments"]), 200
            except (VerificationError, ValueError, TypeError, KeyError) as exc:
                result, status = {"error": str(exc) or "invalid request"}, 409
                if getattr(exc, "notice", None):
                    result["notice"] = exc.notice
            except Exception:
                result, status = {"error": "controller unavailable"}, 503
            body = canonical(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


@contextmanager
def running(controller):
    instance = server(controller)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(instance.server_port)
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=10)
