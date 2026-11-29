"""A tiny stand-in for Ollama, so the local-model plumbing can be tried without installing anything.

Run from the backend folder:
    .\\.venv\\Scripts\\python.exe scripts/fake_ollama.py [--port 11500] [--model fake-model:latest] [--delay 0] [--fail]

It answers the two calls DevHive makes (the same shapes as Ollama's native API, UNVERIFIED against a real
Ollama): GET /api/tags and POST /api/chat. The reply is canned: one `path | sentence` line per `### path`
heading when the prompt looks like a summary job, otherwise "Local answer [S1].". Standard library only;
it listens on 127.0.0.1 and prints one line per request (never the prompt).
"""

import argparse
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HEADING = re.compile(r"^### (.+)$", re.M)


def reply_text(system: str, prompt: str) -> str:
    """One `path | sentence` line per `### path` heading (what summaries._parse_lines reads), else a canned answer."""
    headings = [h.strip() for h in HEADING.findall(prompt)]
    if headings:
        return "\n".join(f"{h} | Canned local summary of {h.rsplit('/', 1)[-1]}." for h in headings)
    if "summar" in system.lower() or "guide" in system.lower():
        return "OVERVIEW: A canned local overview.\nREAD: README.md | Start here."
    return "Local answer [S1]."


def make_handler(model: str, delay: float, fail: bool):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # replaced by one line of our own in each handler
            return

        def send_json(self, status: int, body: dict) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            print(f"GET {self.path.split('?')[0]}", flush=True)
            if self.path.split("?")[0] == "/api/tags":
                self.send_json(500 if fail else 200, {"error": "fake failure"} if fail else {"models": [{"name": model}]})
            else:
                self.send_json(404, {"error": "not found"})

        def do_POST(self):
            path = self.path.split("?")[0]
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                body = {}
            print(f"POST {path} model={body.get('model')} messages={len(body.get('messages') or [])} "
                  f"num_predict={(body.get('options') or {}).get('num_predict')}", flush=True)
            if path != "/api/chat":
                return self.send_json(404, {"error": "not found"})
            if delay:
                time.sleep(delay)
            if fail:
                return self.send_json(500, {"error": "fake failure"})
            messages = body.get("messages") or []
            system = next((m.get("content", "") for m in messages if m.get("role") == "system"), "")
            prompt = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
            self.send_json(200, {"model": model, "message": {"role": "assistant", "content": reply_text(system, prompt)},
                                 "done": True, "done_reason": "stop", "prompt_eval_count": len(prompt) // 4, "eval_count": 20})

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="A fake Ollama for trying DevHive's local-model plumbing.")
    parser.add_argument("--port", type=int, default=11500)
    parser.add_argument("--model", default="fake-model:latest")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds to wait before each chat reply")
    parser.add_argument("--fail", action="store_true", help="answer every request with HTTP 500")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.model, args.delay, args.fail))
    print(f"fake ollama on 127.0.0.1:{args.port} model={args.model} delay={args.delay} fail={args.fail}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
