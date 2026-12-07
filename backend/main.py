#!/usr/bin/env python3
"""SI Workbench backend entry point (stdlib only).

Two adapters over one route table (api.dispatch):

  --dev      http.server on 127.0.0.1:<port> — development only
  --gateway  newline-delimited JSON over stdin/stdout — gateway spawn mode,
             HMAC-verified when SI_WORKBENCH_HMAC_KEY is set (contracts.md §2)

Both modes also run a loopback-only listener (127.0.0.1:<oauth.port>)
that receives the PKCE OAuth callback — the single browser→loopback
exception to the no-self-managed-port rule (PLAN §9).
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


def _oauth_listener(port):
    """Loopback-only; serves /oauth/callback (PKCE redirect target)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/oauth/callback"):
                status, payload = api.dispatch("GET", self.path)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *a):
            pass

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def _run_dev(port):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            body = json.loads(raw) if raw else None
            if body is not None and not isinstance(body, (dict, list)):
                status, payload = 400, {"error": "body must be a JSON object"}
            else:
                status, payload = api.dispatch(self.command, self.path, body)
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)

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
    ap.add_argument("--port", type=int, default=8731)
    ap.add_argument("--data-dir",
                    default=os.environ.get(
                        "SI_WORKBENCH_DATA",
                        os.path.join(os.path.expanduser("~"), ".si-workbench")))
    args = ap.parse_args()

    api.init(args.data_dir)
    oauth_port = api._STORE.load()["settings"].get("oauth", {}).get("port", 8742)
    threading.Thread(target=_oauth_listener, args=(oauth_port,),
                     daemon=True).start()
    if args.dev:
        print("si-workbench dev: http://127.0.0.1:%d  (oauth loopback :%d)"
              % (args.port, oauth_port), flush=True)
        _run_dev(args.port)
    elif args.gateway:
        _run_gateway()
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
