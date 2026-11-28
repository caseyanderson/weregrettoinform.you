"""Browser-based approval flow backed by a temporary localhost server."""

from __future__ import annotations

import hashlib
import json
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast
from urllib.parse import urlparse

Renderer = Callable[[int], str]
ApproveCallback = Callable[[str, int], str]


@dataclass(frozen=True)
class ApprovalResult:
    ended_with: str


@dataclass(frozen=True)
class _RenderState:
    html: str
    hash8: str
    proportion: int

    @classmethod
    def from_render(cls, render: Renderer, proportion: int) -> _RenderState:
        html = render(proportion)
        return cls(html, _digest(html), proportion)


def _digest(html: str) -> str:
    return hashlib.sha256(html.encode()).hexdigest()[:8]


_PAGE = """<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Approve render</title>
    <style>
        :root { color-scheme: dark; font-family: system-ui, sans-serif; }
        body { margin: 0; padding: 1rem; background: #0f0f10; color: #f4f4f5; }
        .controls {
            display: flex;
            flex-wrap: wrap;
            gap: .75rem;
            align-items: center;
            margin-bottom: 1rem;
        }
        label { display: flex; gap: .5rem; align-items: center; }
        input[type="range"] { width: 16rem; }
        button { padding: .5rem .9rem; cursor: pointer; }
        #render {
            width: 100%;
            height: 72vh;
            border: 1px solid #3f3f46;
            background: #ffffff;
        }
        #message { color: #a1a1aa; }
    </style>
</head>
<body>
    <div class="controls">
        <label>
            Blocked
            <input
                id="proportion"
                type="range"
                min="0"
                max="100"
                value="__PROPORTION__"
            >
            <output id="slider-value">__PROPORTION__%</output>
        </label>
        <button id="regenerate" type="button">Regenerate</button>
        <button id="approve" type="button">Approve</button>
        <button id="done" type="button">Done</button>
        <button id="cancel" type="button">Cancel</button>
    </div>
    <p>
        Displayed render: <span id="render-proportion">__PROPORTION__%</span> blocked.
        Move the slider, then Regenerate to render at a new value.
        Approve exports exactly what is shown and keeps this session open.
        Done or Cancel ends the session.
    </p>
    <p id="message" aria-live="polite"></p>
    <iframe
        id="render"
        title="Candidate render"
        src="/render?hash=__HASH__"
    ></iframe>
    <script>
        const slider = document.getElementById('proportion');
        const sliderValue = document.getElementById('slider-value');
        const renderProportion = document.getElementById('render-proportion');
        const frame = document.getElementById('render');
        const message = document.getElementById('message');
        const buttons = ['regenerate', 'approve', 'done', 'cancel'].map(
            (id) => document.getElementById(id)
        );

        slider.addEventListener('input', () => {
            sliderValue.textContent = slider.value + '%';
        });

        async function post(path, body = {}) {
            const response = await fetch(path, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(body),
            });
            if (!response.ok) {
                let detail = await response.text();
                try {
                    detail = JSON.parse(detail).error || detail;
                } catch (_) {
                    // Keep the raw response text.
                }
                throw new Error(detail);
            }
            return response.json();
        }

        async function withBusy(task) {
            buttons.forEach((button) => { button.disabled = true; });
            try {
                await task();
            } catch (error) {
                message.textContent = error.message;
            } finally {
                buttons.forEach((button) => { button.disabled = false; });
            }
        }

        function closeWithFallback(text) {
            message.textContent = text;
            window.close();
            window.setTimeout(() => {
                message.textContent = text + ' You can close this tab.';
            }, 300);
        }

        document.getElementById('regenerate').addEventListener('click', () => {
            withBusy(async () => {
                const data = await post('/regenerate', {
                    proportion: Number(slider.value),
                });
                frame.src =
                    '/render?hash=' + encodeURIComponent(data.hash) +
                    '&n=' + Date.now();
                renderProportion.textContent = data.proportion + '%';
                message.textContent =
                    'Regenerated at ' + data.proportion + '% blocked.';
            });
        });

        document.getElementById('approve').addEventListener('click', () => {
            withBusy(async () => {
                const data = await post('/approve', {});
                message.textContent = data.message;
            });
        });

        document.getElementById('done').addEventListener('click', () => {
            withBusy(async () => {
                await post('/done', {});
                closeWithFallback('Done. Session ended.');
            });
        });

        document.getElementById('cancel').addEventListener('click', () => {
            withBusy(async () => {
                await post('/cancel', {});
                closeWithFallback('Cancelled. Current render was not exported.');
            });
        });
    </script>
</body>
</html>
"""


class _ApprovalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        render: Renderer,
        proportion: int,
        approve_callback: ApproveCallback | None,
    ) -> None:
        super().__init__(address, _ApprovalHandler)
        self.render = render
        self.approve_callback = approve_callback
        self.state = _RenderState.from_render(render, proportion)
        self.done = threading.Event()
        self.result: ApprovalResult | None = None
        self.lock = threading.Lock()


class _ApprovalHandler(BaseHTTPRequestHandler):
    @property
    def approval_server(self) -> _ApprovalServer:
        return cast("_ApprovalServer", self.server)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        state = self.approval_server.state

        if path == "/render":
            self._send_html(state.html)
        elif path == "/":
            page = _PAGE.replace("__HASH__", state.hash8).replace(
                "__PROPORTION__", str(state.proportion)
            )
            self._send_html(page)
        else:
            self._send_json({"error": "not found"}, status=404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in {"/regenerate", "/approve", "/done", "/cancel"}:
            self._send_json({"error": "not found"}, status=404)
            return

        server = self.approval_server
        payload = self._read_json()

        if path == "/regenerate":
            try:
                proportion = int(payload["proportion"])
            except (KeyError, TypeError, ValueError):
                self._send_json(
                    {"error": "proportion must be an integer"},
                    status=400,
                )
                return

            if not 0 <= proportion <= 100:
                self._send_json(
                    {"error": "proportion must be between 0 and 100"},
                    status=400,
                )
                return

            with server.lock:
                state = _RenderState.from_render(server.render, proportion)
                server.state = state
            self._send_json({"hash": state.hash8, "proportion": state.proportion})
            return

        if path == "/approve":
            with server.lock:
                state = server.state
                try:
                    if server.approve_callback is None:
                        message = "Approved."
                    else:
                        message = server.approve_callback(state.html, state.proportion)
                except Exception as error:  # noqa: BLE001 - report callback failures to the page
                    self._send_json(
                        {"error": f"export failed: {error}"},
                        status=500,
                    )
                    return

            self._send_json({"ok": True, "message": message})
            return

        server.result = ApprovalResult(ended_with=path.removeprefix("/"))
        self._send_json({"ok": True})
        server.done.set()

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}

        try:
            value = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

        return value if isinstance(value, dict) else {}

    def _send_html(self, body: str, status: int = 200) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args: object) -> None:
        return


def run_approval(
    render: Renderer,
    initial_proportion: int,
    *,
    approve_callback: ApproveCallback | None = None,
    open_browser: bool = True,
) -> ApprovalResult:
    proportion = max(0, min(100, initial_proportion))
    server = _ApprovalServer(
        ("127.0.0.1", 0),
        render,
        proportion,
        approve_callback,
    )
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    print(f"approval page: {url}")
    if open_browser:
        webbrowser.open(url)
    print("Waiting for approvals; choose Done or Cancel to finish.")

    try:
        server.done.wait()
        return server.result or ApprovalResult(ended_with="unknown")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)
