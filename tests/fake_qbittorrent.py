"""Поддельный WebUI qBittorrent: ответы сняты с настоящего 5.3.1."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import parse_qsl, urlsplit

KEY = "qbt_test"


class FakeQbittorrent:
    def __init__(self) -> None:
        self.outcome = "Finished"
        self.delete_status = 200
        # Ответ вместо настоящего: метод → (код, заголовки, тело).
        self.replies: dict[str, tuple[int, dict[str, str], bytes]] = {}
        self.added: list[dict[str, str]] = []
        self.tasks: dict[str, dict[str, str]] = {}

        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def _handle(self, raw: str, allowed: set[str]) -> None:
                params = dict(parse_qsl(raw))
                method = urlsplit(self.path).path.removeprefix("/api/v2/torrentcreator/")
                headers: dict[str, str] = {}
                if self.headers["Authorization"] != f"Bearer {KEY}":
                    status, body = 403, b"Forbidden"
                elif method not in allowed:
                    status, body = 405, b""
                elif method in fake.replies:
                    status, headers, body = fake.replies[method]
                else:
                    status, text = getattr(fake, f"_{method}")(params)
                    body = text.encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                self._handle(urlsplit(self.path).query, {"status"})

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
                self._handle(raw, {"addTask", "deleteTask"})

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self._server.timeout = 0.02
        self._stop = Event()
        self._thread = Thread(target=self._serve)
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def _serve(self) -> None:
        while not self._stop.is_set():
            self._server.handle_request()

    def __enter__(self) -> FakeQbittorrent:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join()
        self._server.server_close()

    def _addTask(self, params: dict[str, str]) -> tuple[int, str]:
        self.added.append(params)
        task_id = f"task-{len(self.added)}"
        task = {"taskID": task_id, "status": self.outcome}
        if self.outcome == "Failed":
            task["errorMessage"] = "диск полон"
        if self.outcome == "Finished":
            name = Path(params["sourcePath"]).name
            Path(params["torrentFilePath"]).write_text(f"torrent of {name}", encoding="utf-8")
        self.tasks[task_id] = task
        return 200, json.dumps({"taskID": task_id})

    def _status(self, params: dict[str, str]) -> tuple[int, str]:
        task = self.tasks.get(params["taskID"])
        return (200, json.dumps([task])) if task else (404, "Not Found")

    def _deleteTask(self, params: dict[str, str]) -> tuple[int, str]:
        if self.delete_status == 200:
            del self.tasks[params["taskID"]]
        return self.delete_status, ""
