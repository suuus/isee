"""Small authenticated HTTP adapters for the reference's independently hosted roles."""

from __future__ import annotations

import hmac
import json
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .core import Rejected, encoded, require


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class Client:
    def __init__(self, base_url, token, *, timeout=10):
        parsed = urllib.parse.urlsplit(base_url)
        require(parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"}),
                "use HTTPS except for literal loopback addresses")
        require(not parsed.username and not parsed.password and not parsed.query and not parsed.fragment,
                "invalid service URL")
        self.base_url, self.token, self.timeout = base_url.rstrip("/"), token, timeout
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, method, path, value=None):
        require(path.startswith("/") and not path.startswith("//"), "invalid service path")
        data = encoded(value).encode() if value is not None else None
        request = urllib.request.Request(self.base_url + path, data=data, method=method,
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise
        with response:
            raw = response.read(256001)
            require(len(raw) <= 256000, "service response too large")
            return json.loads(raw)

    def send(self, operation_id, message):
        return self.request("POST", "/send", {"operation_id": operation_id, "message": message})


def fields(value, expected):
    require(isinstance(value, dict) and set(value) == set(expected), "unexpected or missing request fields")


def invalid_constant(_value):
    raise ValueError("non-finite JSON numbers are not supported")


class BrokerApp:
    def __init__(self, broker):
        self.broker = broker

    def dispatch(self, role, method, path, value):
        if (role, method, path) == ("agent", "POST", "/drafts"):
            fields(value, {"message", "trigger"})
            return self.broker.draft(value["message"], value["trigger"])
        if (role, method, path) == ("auditor", "GET", "/journal"):
            return self.broker.journal()
        if (role, method, path) == ("operator", "POST", "/halt"):
            fields(value, set())
            return self.broker.halt()
        parts = path.strip("/").split("/")
        if len(parts) not in {2, 3} or parts[0] != "drafts":
            raise PermissionError("route is not permitted")
        request_id = parts[1]
        if len(parts) == 2 and method == "GET" and role in {"agent", "operator"}:
            return self.broker.get(request_id)
        if len(parts) == 3:
            operation = parts[2]
            if (role, method, operation) == ("operator", "GET", "review"):
                return self.broker.review(request_id)
            if (role, method, operation) == ("operator", "POST", "approve"):
                fields(value, {"payload_digest", "basis_digest", "lifetime_seconds"})
                return self.broker.approve(request_id, value["payload_digest"], value["basis_digest"], value["lifetime_seconds"])
            if role in {"agent", "operator"} and method == "POST" and operation in {"submit", "stop"}:
                fields(value, set())
                if operation == "submit":
                    return self.broker.submit(request_id)
                if operation == "stop":
                    return self.broker.stop(request_id)
        raise PermissionError("route is not permitted")


class MonitorApp:
    def __init__(self, monitor):
        self.monitor = monitor

    def dispatch(self, role, method, path, value):
        if (role, method, path) == ("collector", "POST", "/observations"):
            return self.monitor.observe(value)
        if role == "operator":
            if method == "GET" and path == "/alerts":
                return self.monitor.alerts()
            if method == "POST" and path == "/tick":
                fields(value, set())
                return self.monitor.tick()
            if method == "POST" and path.startswith("/alerts/") and path.endswith("/ack"):
                fields(value, set())
                return self.monitor.acknowledge(path[len("/alerts/"):-len("/ack")])
            if method == "GET" and path.startswith("/evidence/"):
                return self.monitor.evidence(path[len("/evidence/"):])
        raise PermissionError("route is not permitted")


def server(app, tokens, *, port=0):
    require(tokens and all(isinstance(value, str) and len(value) >= 32 for value in tokens.values()), "use random role credentials")
    require(len(set(tokens.values())) == len(tokens), "roles must not share credentials")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request()

        def handle_request(self):
            try:
                credential = self.headers.get("Authorization", "")
                role = next((name for name, token in tokens.items()
                             if hmac.compare_digest(credential.encode(), ("Bearer " + token).encode())), None)
                if role is None:
                    raise PermissionError("invalid credential")
                require(not self.headers.get("Transfer-Encoding"), "chunked requests are not supported")
                require(len(self.headers.get_all("Content-Length", [])) <= 1, "ambiguous content length")
                length = int(self.headers.get("Content-Length", "0"))
                require(0 <= length <= 128000, "request too large")
                self.connection.settimeout(10)
                value = None
                if self.command == "POST":
                    require(self.headers.get_content_type() == "application/json", "JSON is required")
                    value = json.loads(self.rfile.read(length), parse_constant=invalid_constant)
                else:
                    require(length == 0, "GET must not contain a body")
                require(not urllib.parse.urlsplit(self.path).query, "query parameters are not supported")
                result, status = app.dispatch(role, self.command, self.path, value), 200
            except PermissionError:
                result, status = {"error": "not permitted"}, 403
            except (Rejected, ValueError, TypeError, KeyError) as exc:
                result, status = {"error": str(exc) or "invalid request"}, 409
            except Exception:
                result, status = {"error": "service unavailable"}, 503
            body = encoded(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
