"""Browser-based approval flow backed by a temporary localhost server."""

from __future__ import annotations

import json
import threading
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast
from urllib.parse import urlparse

Renderer = Callable[[int], str]
SettingsRenderer = Callable[["RenderSettings"], str]
ApproveCallback = Callable[[str, int], str]
SettingsApproveCallback = Callable[[str, "RenderSettings"], str]
JsonObject = dict[str, Any]


@dataclass(frozen=True)
class RenderSettings:
    proportion: int
    categories: dict[str, int] = field(default_factory=dict)
    category_colors: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ApprovalResult:
    ended_with: str


@dataclass(frozen=True)
class _RenderState:
    html: str
    settings: RenderSettings

    @property
    def proportion(self) -> int:
        return self.settings.proportion

    @classmethod
    def from_render(
        cls,
        render: Renderer | SettingsRenderer,
        settings: RenderSettings,
        uses_settings: bool,
    ) -> _RenderState:
        if uses_settings:
            html = cast(SettingsRenderer, render)(settings)
        else:
            html = cast(Renderer, render)(settings.proportion)

        return cls(html, settings)


_PAGE = """<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Approve render</title>
    <style>
        :root {
            color-scheme: dark;
            font-family: system-ui, sans-serif;
            --control-width: 28.5rem;
        }
        body {
            box-sizing: border-box;
            display: flex;
            flex-direction: column;
            height: 100vh;
            margin: 0;
            padding: 1rem;
            background: #0f0f10;
            color: #f4f4f5;
        }
        .controls {
            display: grid;
            justify-content: center;
            gap: .75rem;
            width: 100%;
            margin-bottom: 1rem;
            flex: 0 0 auto;
        }
        .sliders {
            display: grid;
            gap: .5rem;
            width: 100%;
        }
        .control-panel {
            box-sizing: border-box;
            display: grid;
            gap: .75rem;
            width: var(--control-width);
            padding: .75rem;
            border: 1px solid #3f3f46;
            border-radius: .75rem;
        }
        .sliders label {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: .5rem;
            align-items: center;
        }
        .sliders label.category-row {
            grid-template-columns: repeat(4, minmax(0, 1fr));
        }
        .candidate-count { text-align: center; }
        .label-text {
            display: inline-flex;
            align-items: center;
            gap: .4rem;
        }
        .sliders label:not(.category-row) .label-text {
            justify-content: center;
        }
        .swatch {
            display: inline-block;
            box-sizing: border-box;
            flex: 0 0 auto;
            width: .75rem;
            height: .75rem;
            border: 1px solid #a1a1aa;
            background: var(--swatch);
        }
        input[type="range"] {
            box-sizing: border-box;
            min-width: 0;
            width: 100%;
        }
        .sliders output { text-align: center; }
        .actions {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: .5rem;
            width: 100%;
        }
        .status-line {
            width: 100%;
            text-align: center;
            margin: 0;
        }
        #negative-count {
            width: var(--control-width);
            font-size: 1rem;
            font-weight: 600;
        }
        button {
            box-sizing: border-box;
            min-width: 0;
            padding: .5rem .9rem;
            cursor: pointer;
            width: 100%;
        }
        #preview {
            position: relative;
            display: block;
            flex: 1 0 12rem;
            width: 100%;
            overflow: hidden;
            cursor: zoom-in;
        }
        #render {
            position: absolute;
            left: 50%;
            top: 50%;
            width: 1080px;
            height: 1px;
            border: 1px solid #3f3f46;
            background: #ffffff;
            transform-origin: center;
            transform: translate(-50%, -50%) scale(var(--preview-scale, 0));
            pointer-events: none;
        }
        #message { color: #a1a1aa; }
    </style>
</head>
<body>
    <div class="controls">
__CANDIDATE_DATA__
__CONTROLS__
        <div class="control-panel">
            <div class="sliders">
__BLOCKED_CONTROL__
            </div>
            <div class="actions">
                <button id="regenerate" type="button">Regenerate</button>
                <button id="approve" type="button">Approve</button>
                <button id="done" type="button">Done</button>
            </div>
        </div>
        <div class="control-panel">
            <p id="displayed-settings" class="status-line">__SETTINGS_SUMMARY__</p>
            <p id="message" class="status-line" aria-live="polite">__REGENERATION_MESSAGE__</p>
        </div>
    </div>
    <a id="preview" href="/render" target="_blank" rel="noopener"
       aria-label="Open candidate render full-size">
        <iframe
            id="render"
            title="Candidate render"
            src="/render"
            tabindex="-1"
        ></iframe>
    </a>
    <script>
        const sliders = Array.from(
            document.querySelectorAll('input[data-proportion]')
        );
        const displayedSettings = document.getElementById('displayed-settings');
        const frame = document.getElementById('render');
        const preview = document.getElementById('preview');
        const message = document.getElementById('message');
        const buttons = ['regenerate', 'approve', 'done'].map(
            (id) => document.getElementById(id)
        );

        function scalePreview() {
            const scale = Math.min(
                preview.clientWidth / frame.offsetWidth,
                preview.clientHeight / frame.offsetHeight,
                1
            );
            frame.style.setProperty('--preview-scale', scale);
        }

        async function fitPreview() {
            const doc = frame.contentDocument;
            if (!doc || !doc.body) { return; }
            await doc.fonts.ready;
            frame.style.height = '1px';
            frame.style.height = Math.max(
                doc.documentElement.scrollHeight,
                doc.body.scrollHeight
            ) + 'px';
            scalePreview();
        }

        frame.addEventListener('load', fitPreview);
        new ResizeObserver(scalePreview).observe(preview);
        if (frame.contentDocument?.readyState === 'complete') {
            fitPreview();
        }

        function currentSettings() {
            const settings = { proportion: 50, categories: {} };
            sliders.forEach((input) => {
                const value = Number(input.value);
                const output = document.getElementById('value-' + input.id);
                if (output) { output.textContent = input.value + '%'; }
                if (input.id === 'proportion') {
                    settings.proportion = value;
                } else {
                    settings.categories[input.dataset.category] = value;
                }
            });
            return settings;
        }

        sliders.forEach((input) => {
            input.addEventListener('input', () => {
                const output = document.getElementById('value-' + input.id);
                if (output) { output.textContent = input.value + '%'; }
            });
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
                const settings = currentSettings();
                const data = await post('/regenerate', settings);
                frame.src = '/render?n=' + Date.now();
                preview.href = frame.src;
                displayedSettings.textContent = data.summary;
                message.textContent =
                    'Regenerated: ' + data.regeneration_count;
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
    </script>
</body>
</html>
"""


def _slider_html(
    identifier: str,
    label: str,
    value: int,
    category: str | None = None,
    swatch: str | None = None,
    candidate_count: int | None = None,
) -> str:
    data = f' data-category="{escape(category)}"' if category else ""
    label_html = f'<span class="label-text">{escape(label)}</span>'

    if swatch is not None:
        label_html = (
            '<span class="label-text">'
            f'<span class="swatch" style="--swatch: {escape(swatch, quote=True)}"></span>'
            f"{escape(label)}</span>"
        )

    row_class = ' class="category-row"' if category is not None else ""
    count_html = ""
    if category is not None:
        count_text = str(candidate_count) if candidate_count is not None else "—"
        count_html = (
            f'<span class="candidate-count" '
            f'aria-label="{escape(label)} eligible tokens: {count_text}">'
            f"{count_text}</span>"
        )

    return f"""        <label{row_class}>
            {label_html}
            {count_html}
            <input
                id="{escape(identifier)}"
                data-proportion{data}
                type="range"
                min="0"
                max="100"
                value="{value}"
            >
            <output id="value-{escape(identifier)}">{value}%</output>
        </label>"""


def _controls_html(
    settings: RenderSettings,
    counts: Mapping[str, int] | None = None,
) -> str:
    counts = counts or {}
    parts: list[str] = []

    for name, value in settings.categories.items():
        parts.append(
            _slider_html(
                f"category-{name}",
                name.capitalize(),
                value,
                category=name,
                swatch=settings.category_colors.get(name),
                candidate_count=counts.get(name),
            )
        )

    if not parts:
        return ""

    return (
        '<div class="control-panel"><div class="sliders">\n'
        + "\n".join(parts)
        + "\n</div></div>"
    )


def _summary_html(settings: RenderSettings) -> str:
    parts = [f"blocked {settings.proportion}%"]
    parts.extend(
        f"{name} {value}%"
        for name, value in settings.categories.items()
    )
    return "Displayed: " + ", ".join(parts)


def _candidate_data_html(counts: Mapping[str, int]) -> str:
    if "negative words" not in counts:
        return ""

    return (
        '<h2 id="negative-count" class="status-line">'
        f'Negative words: {counts["negative words"]}</h2>'
    )


class _ApprovalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        render: Renderer | SettingsRenderer,
        settings: RenderSettings,
        approve_callback: ApproveCallback | SettingsApproveCallback | None,
        uses_settings: bool,
        candidate_counts: Mapping[str, int] | None = None,
    ) -> None:
        super().__init__(address, _ApprovalHandler)
        self.render = render
        self.approve_callback = approve_callback
        self.uses_settings = uses_settings
        self.allowed_categories = frozenset(settings.categories)
        self.candidate_counts = dict(candidate_counts or {})
        self.regeneration_count = 0
        self.state = _RenderState.from_render(render, settings, uses_settings)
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
            page = (
                _PAGE.replace(
                    "__CONTROLS__",
                    _controls_html(
                        state.settings, self.approval_server.candidate_counts
                    ),
                )
                .replace("__SETTINGS_SUMMARY__", _summary_html(state.settings))
                .replace(
                    "__BLOCKED_CONTROL__",
                    _slider_html("proportion", "Blocked", state.proportion),
                )
                .replace(
                    "__CANDIDATE_DATA__",
                    _candidate_data_html(self.approval_server.candidate_counts),
                )
                .replace(
                    "__REGENERATION_MESSAGE__",
                    (
                        f"Regenerated: {self.approval_server.regeneration_count}"
                        if self.approval_server.regeneration_count
                        else ""
                    ),
                )
            )
            self._send_html(page)
        else:
            self._send_json({"error": "not found"}, status=404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in {"/regenerate", "/approve", "/done"}:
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

            raw_categories = payload.get("categories", {})
            if not isinstance(raw_categories, dict):
                self._send_json(
                    {"error": "categories must be an object"},
                    status=400,
                )
                return

            categories: dict[str, int] = {}
            for raw_name, raw_value in raw_categories.items():
                name = str(raw_name)
                if name not in server.allowed_categories:
                    continue

                try:
                    value = int(raw_value)
                except (TypeError, ValueError):
                    self._send_json(
                        {"error": f"{name} proportion must be an integer"},
                        status=400,
                    )
                    return

                if not 0 <= value <= 100:
                    self._send_json(
                        {"error": f"{name} proportion must be between 0 and 100"},
                        status=400,
                    )
                    return

                categories[name] = value

            settings = RenderSettings(
                proportion,
                categories,
                dict(server.state.settings.category_colors),
            )

            with server.lock:
                state = _RenderState.from_render(
                    server.render,
                    settings,
                    server.uses_settings,
                )
                server.state = state
                server.regeneration_count += 1

            self._send_json(
                {
                    "proportion": state.proportion,
                    "categories": state.settings.categories,
                    "summary": _summary_html(state.settings),
                    "regeneration_count": server.regeneration_count,
                }
            )
            return

        if path == "/approve":
            with server.lock:
                state = server.state
                try:
                    if server.approve_callback is None:
                        message = "Approved."
                    elif server.uses_settings:
                        settings_callback = cast(
                            SettingsApproveCallback, server.approve_callback
                        )
                        message = settings_callback(state.html, state.settings)
                    else:
                        legacy_callback = cast(
                            ApproveCallback, server.approve_callback
                        )
                        message = legacy_callback(state.html, state.proportion)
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

    def _read_json(self) -> JsonObject:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}

        try:
            value = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

        return cast(JsonObject, value if isinstance(value, dict) else {})

    def _send_html(self, body: str, status: int = 200) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _send_json(self, payload: JsonObject, status: int = 200) -> None:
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
    render: Renderer | SettingsRenderer,
    initial_proportion: int = 50,
    *,
    initial_categories: Mapping[str, int] | None = None,
    category_colors: Mapping[str, str] | None = None,
    candidate_counts: Mapping[str, int] | None = None,
    approve_callback: ApproveCallback | SettingsApproveCallback | None = None,
    open_browser: bool = True,
) -> ApprovalResult:
    proportion = max(0, min(100, initial_proportion))
    categories = {
        str(name): max(0, min(100, int(value)))
        for name, value in (initial_categories or {}).items()
    }
    colors = {
        str(name): str(color)
        for name, color in (category_colors or {}).items()
    }
    settings = RenderSettings(proportion, categories, colors)

    server = _ApprovalServer(
        ("127.0.0.1", 0),
        render,
        settings,
        approve_callback,
        initial_categories is not None,
        candidate_counts=candidate_counts,
    )
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    print(f"approval page: {url}")
    if open_browser:
        webbrowser.open(url)
    print("Waiting for approvals; choose Done to finish.")

    try:
        server.done.wait()
        return server.result or ApprovalResult(ended_with="unknown")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)
