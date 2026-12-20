"""A stand-in for llama-server used by the supervisor tests (run as a script, never imported by pytest).

FAKE_LLAMA_MODE: ``crash`` writes a message and exits with code 7; ``ok`` serves /health and chat completions;
``slow-start`` waits FAKE_LLAMA_DELAY seconds before serving.
"""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


def main() -> None:
    args = sys.argv[1:]
    port = int(args[args.index("--port") + 1])
    key = open(args[args.index("--api-key-file") + 1], encoding="utf-8").read()
    mode = os.environ.get("FAKE_LLAMA_MODE", "ok")
    if mode == "crash":
        print("fatal: cannot load the model (fake)", file=sys.stderr, flush=True)
        sys.exit(7)
    if mode == "slow-start":
        time.sleep(float(os.environ.get("FAKE_LLAMA_DELAY", "1")))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self, status, obj):
            data = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._reply(200, {"status": "ok"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.headers.get("Authorization") != f"Bearer {key}":
                return self._reply(401, {"error": "bad key"})
            entry = json.loads(body["messages"][-1]["content"])
            content = json.dumps({k: "Hola" + str(len(v)) for k, v in entry.items()}, ensure_ascii=False)
            self._reply(200, {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})

    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
