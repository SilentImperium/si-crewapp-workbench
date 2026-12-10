#!/usr/bin/env python3
"""SI Workbench backend entry point (stdlib only).

Three adapters over one route table (api.dispatch):

  --dev      http.server on 127.0.0.1:<port> — development only
  --gateway  newline-delimited JSON over stdin/stdout — gateway spawn mode,
             HMAC-verified when SI_WORKBENCH_HMAC_KEY is set
  (host)     no flags — Kiro Crew host mode: the desktop app spawns this
             with PORT set and reverse-proxies /apps/si-crewapp-workbench/api/*
             to it, prepending /api/ (so routes are served under /api/*,
             plus bare /health for the host's health check).

Both dev and host modes also run a loopback-only listener
(127.0.0.1:<oauth.port>) that receives the PKCE OAuth callback — the single
browser→loopback exception to the no-self-managed-port rule.
"""
import argparse
import hashlib
import hmac
import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import api  # noqa: E402


def _callback_page(status, payload):
    """Human-readable page for the browser tab GitHub redirects to. Raw
    JSON in a tab is how users end up confused by opaque errors, so say
    it plainly instead."""
    import html as _html
    if status == 200:
        tf = payload.get("token_file") or ""
        detail = (" The token is stored in <code>%s</code>."
                  % _html.escape(tf) if tf else "")
        return ("<!doctype html><meta charset=utf-8>"
                "<title>SI Workbench — GitHub authorized</title>"
                "<body style='font-family:sans-serif;background:#0f172a;"
                "color:#e2e8f0;padding:48px;max-width:640px;margin:auto'>"
                "<h2>&#10003; GitHub authorized</h2>"
                "<p>The token has been installed.%s</p>"
                "<p>You can close this tab and return to the workbench."
                "</p></body>" % detail)
    err = _html.escape(payload.get("error") or "unknown error")
    return ("<!doctype html><meta charset=utf-8>"
            "<title>SI Workbench — GitHub authorization failed</title>"
            "<body style='font-family:sans-serif;background:#0f172a;"
            "color:#e2e8f0;padding:48px;max-width:640px;margin:auto'>"
            "<h2 style='color:#fca5a5'>&#9888; GitHub authorization did "
            "not complete</h2>"
            "<p style='color:#fca5a5'>%s</p>"
            "<p>This page is served by the workbench's loopback listener; "
            "the message above is its own diagnosis.</p></body>" % err)


def _start_oauth_listener(store, port):
    """Bind the loopback-only listener (127.0.0.1) that receives the PKCE
    OAuth callback, and record the outcome in the store as
    ``oauth_listener`` so routes and UI can be honest about it.

    The port is NOT negotiable: the GitHub OAuth App's registered
    redirect_uri pins it (http://127.0.0.1:<port>/oauth/callback), so a
    fallback port would only trade one honest failure for a confusing
    one. A busy port means another instance owns OAuth — say so loudly
    (stderr, so gateway-mode stdout stays pure NDJSON) and let
    /oauth/authorize refuse up front instead of sending the user off to
    GitHub for a callback that can never land."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    status = {"ok": False, "port": port, "error": None}
    server = None

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/oauth/callback"):
                st, payload = api.dispatch("GET", self.path)
                self.send_response(st)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(_callback_page(st, payload).encode("utf-8"))
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *a):
            pass

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        status["ok"] = True
    except OSError as e:
        status["error"] = (
            "port %d is already in use (%s) — this instance cannot receive "
            "the OAuth callback. Another process — most likely another "
            "workbench instance — owns it." % (port, e))
    try:
        def mut(doc):
            doc["oauth_listener"] = dict(status)
        store.save(mut)
    except OSError:
        pass  # store unwritable: the stderr warning still lands in logs
    if status["ok"]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print("si-workbench oauth callback listener: 127.0.0.1:%d (loopback)"
              % port, file=sys.stderr, flush=True)
    else:
        print("si-workbench WARNING: %s" % status["error"],
              file=sys.stderr, flush=True)
        print("si-workbench OAuth authorize will be refused until this app "
              "is restarted with port %d free." % port,
              file=sys.stderr, flush=True)
    return status


def _read_body(handler):
    """(status, payload) or (None, body): parse the request body."""
    length = int(handler.headers.get("Content-Length") or 0)
    raw = handler.rfile.read(length) if length else b""
    if not raw:
        return None, None
    try:
        body = json.loads(raw)
    except ValueError:
        return 400, {"error": "body is not valid JSON"}
    if not isinstance(body, (dict, list)):
        return 400, {"error": "body must be a JSON object"}
    return None, body


def _respond(handler, status, payload, cors=False):
    data = json.dumps(payload).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    if cors:
        handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(data)


def _run_dev(port):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            bad, body = _read_body(self)
            if bad:
                _respond(self, bad, body, cors=True)
                return
            status, payload = api.dispatch(self.command, self.path, body)
            _respond(self, status, payload, cors=True)

        do_GET = do_POST = do_PUT = do_DELETE = _handle

        def do_OPTIONS(self):  # CORS preflight (dev only; host is same-origin)
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods",
                             "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def log_message(self, *a):
            pass

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def _host_route(raw_path):
    """Host-mode request path -> route-table path, or None if not proxied.

    The query string MUST survive on the returned route: the gateway proxy
    forwards /apps/<app>/api/projects/scan?path=... verbatim, and a route
    that drops it breaks GET /projects/scan (it reads its argument from the
    query string)."""
    if raw_path.split("?", 1)[0] == "/health":
        return "/health"
    if raw_path.startswith("/api/"):
        return raw_path[len("/api"):]
    if raw_path == "/api":
        return "/"
    return None


def _run_host(port):
    """Kiro Crew host mode: the gateway proxies /apps/<app>/api/* here and
    prepends /api/, so routes are served under /api/* plus bare /health."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            route = _host_route(self.path)
            if route is None:
                self.send_response(404)
                self.end_headers()
                return
            bad, body = _read_body(self)
            if bad:
                _respond(self, bad, body)
                return
            status, payload = api.dispatch(self.command, route, body)
            _respond(self, status, payload)

        do_GET = do_POST = do_PUT = do_DELETE = _handle

        def log_message(self, *a):
            pass

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def _run_gateway():
    key = os.environ.get("SI_WORKBENCH_HMAC_KEY", "").encode()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            print(json.dumps({"status": 400, "body": {"error": "bad json"}}),
                  flush=True)
            continue
        method = req.get("method", "GET")
        path = req.get("path", "/")
        raw = json.dumps(req.get("body")).encode()
        if key:
            expect = hmac.new(
                key, ("%s\n%s\n" % (method, path)).encode() + raw,
                hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expect, req.get("x-si-sig", "")):
                print(json.dumps({"status": 401,
                                  "body": {"error": "bad hmac"}}), flush=True)
                continue
        body = req.get("body")
        if body is not None and not isinstance(body, (dict, list)):
            print(json.dumps({"status": 400,
                              "body": {"error": "body must be a JSON object"}}),
                  flush=True)
            continue
        status, body2 = api.dispatch(method, path, body)
        print(json.dumps({"status": status, "body": body2}), flush=True)


def main():
    ap = argparse.ArgumentParser(description="SI Workbench backend")
    ap.add_argument("--dev", action="store_true",
                    help="run the dev http server (127.0.0.1 only)")
    ap.add_argument("--gateway", action="store_true",
                    help="run the gateway stdin/stdout adapter")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("PORT") or 8731),
                    help="listen port (host mode: the PORT env var)")
    ap.add_argument("--data-dir",
                    default=os.environ.get("SI_WORKBENCH_DATA",
                                           api.default_data_dir()))
    args = ap.parse_args()

    api.init(args.data_dir)
    oauth_port = api._STORE.load()["settings"].get("oauth", {}).get(
        "port", 8742)
    _start_oauth_listener(api._STORE, oauth_port)
    if args.dev:
        print("si-workbench dev: http://127.0.0.1:%d" % args.port, flush=True)
        _run_dev(args.port)
    elif args.gateway:
        _run_gateway()
    else:
        # Kiro Crew host mode: spawned with PORT set; the gateway proxies
        # /apps/si-crewapp-workbench/api/* here (prepending /api/).
        print("si-workbench host: 127.0.0.1:%d  (data: %s)"
              % (args.port, args.data_dir), flush=True)
        _run_host(args.port)


if __name__ == "__main__":
    main()
