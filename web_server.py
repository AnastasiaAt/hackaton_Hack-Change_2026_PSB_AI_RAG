"""Local web entry point for the PSB contest prototype."""

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from assistant import Assistant
from chat_policy import chat_reply
from model import Settings

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}

def handler(assistant):
    documents = {doc.id: doc for doc in assistant.documents}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, data, kind, status=200):
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def reply(self, value, status=200):
            self.send(json.dumps(value, ensure_ascii=False).encode(), "application/json", status)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path in ASSETS:
                name, kind = ASSETS[path]
                self.send((ROOT / "web" / name).read_bytes(), kind)
                return
            if path == "/api/documents":
                self.reply({"mode": "model" if assistant.proxy else "offline", "documents": [
                    {"id": d.id, "title": d.title, "kind": d.kind, "revision": d.revision, "snapshot": d.as_of}
                    for d in documents.values()
                ]})
                return
            doc = documents.get(path.removeprefix("/api/documents/")) if path.startswith("/api/documents/") else None
            if doc:
                self.reply({"title": doc.title, "revision": doc.revision, "snapshot": doc.as_of,
                            "until": doc.until, "lines": list(doc.lines)})
                return
            self.reply({"error": "Документ не найден."}, 404)

        def do_POST(self):
            if self.path != "/api/chat":
                self.reply({"error": "Страница не найдена."}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 128000 or self.headers.get_content_type() != "application/json":
                    raise ValueError("size or type")
                data = json.loads(self.rfile.read(length))
                messages = data.get("messages") if isinstance(data, dict) else None
                if not isinstance(messages, list) or not 1 <= len(messages) <= 17:
                    raise ValueError("messages")
                for index, item in enumerate(messages):
                    role = "user" if index % 2 == 0 else "assistant"
                    if (not isinstance(item, dict) or item.get("role") != role
                            or not isinstance(item.get("content"), str) or not item["content"].strip()
                            or len(item["content"]) > 4000):
                        raise ValueError("turn")
                if messages[-1]["role"] != "user":
                    raise ValueError("last turn")
            except (ValueError, UnicodeError):
                self.reply({"error": "Проверьте текст вопроса. Максимум — 4000 символов."}, 400)
                return
            try:
                result = chat_reply(assistant, messages, time.monotonic() + 105)
            except Exception:
                self.reply({"error": "Не удалось обработать вопрос. Попробуйте ещё раз."}, 503)
                return
            data = result.as_dict()
            if result.status == "refusal" and result.message and not result.blocks:
                data["answer"] = result.message
            self.reply(data)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    settings = Settings.from_env()
    archive = Path(os.getenv("DATA_DIR", str(ROOT / "data"))) / "knowledge-base.zip"
    assistant = Assistant(archive, settings)
    assistant.prepare(time.monotonic() + 45)
    with ThreadingHTTPServer((args.host, args.port), handler(assistant)) as server:
        print(f"Local: http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
