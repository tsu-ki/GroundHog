"""Models behind a vendor's own command-line program, which signs in with the user's subscription.

The program runs its own loop. It gets the shop's tools from an MCP server on this machine, and each call it makes is
handed to the caller as one turn. The program's login is never read here.
"""

import atexit
import contextlib
import json
import os
import queue
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from redeliverbench.models.base import ToolCall, Turn, Usage

SERVER = "shop"
ANSWER_S = 600
# The variable with the secret for the MCP server. A command line would show it to every account on this machine.
TOKEN = "REDELIVER_MCP_TOKEN"
# With one of these set, a program would bill an API account or take itself for a part of another session.
_DROPPED = ("ANTHROPIC_", "OPENAI_", "CODEX_", "XAI_", "GROK_", "CURSOR_", "CLAUDECODE", "CLAUDE_CODE_")
# These two always read the user's instructions, skills and hooks from their home, so each needs a second one with its
# own login: vendor -> (variable that names the second home, variable the program reads).
_HOMES = {
    "codex": ("REDELIVER_CODEX_HOME", "CODEX_HOME"),
    "grok-build": ("REDELIVER_GROK_HOME", "GROK_HOME"),
}


def _environment(vendor: str, home: Path) -> dict[str, str]:
    """Return the environment for the program of `vendor`, without the variables in `_DROPPED`.

    Codex and Grok get `home` as the user's folder. Raises RuntimeError when the second home of either is not set.
    """
    kept = {k: v for k, v in os.environ.items() if not k.startswith(_DROPPED)}
    if vendor in _HOMES:
        ours, theirs = _HOMES[vendor]
        if not os.environ.get(ours):
            raise RuntimeError(f"{ours} is not set; sign in once with {theirs}=<folder> {PROGRAMS[vendor]} login")
        kept |= {"HOME": str(home), theirs: os.environ[ours]}
    return kept


class CliError(RuntimeError):
    """The program failed. `code` is 429 when it says that a usage limit is reached, else None."""

    def __init__(self, text: str):
        super().__init__(text)
        low = text.lower()
        self.code = 429 if any(s in low for s in ("usage limit", "rate limit", "hit your limit", "429")) else None


def _claude(model: str, system: str, url: str, home: Path) -> list[str]:
    servers = {
        "mcpServers": {SERVER: {"type": "http", "url": url, "headers": {"Authorization": f"Bearer ${{{TOKEN}}}"}}}
    }
    return [
        *("claude", "-p", "--model", model, "--system-prompt", system, "--tools", ""),
        *("--restricted", "--setting-sources", "", "--strict-mcp-config", "--mcp-config", json.dumps(servers)),
        *("--allowedTools", f"mcp__{SERVER}", "--no-session-persistence"),
    ]


def _codex(model: str, system: str, url: str, home: Path) -> list[str]:
    (home / "system.md").write_text(system, encoding="utf-8")
    config = {
        "model_instructions_file": str(home / "system.md"),
        "project_doc_max_bytes": 0,
        f"mcp_servers.{SERVER}.url": url,
        f"mcp_servers.{SERVER}.bearer_token_env_var": TOKEN,
        f"mcp_servers.{SERVER}.required": True,
        f"mcp_servers.{SERVER}.default_tools_approval_mode": "approve",
    }
    return [
        *("codex", "exec", "-m", model, "--ignore-user-config", "--ignore-rules", "--ephemeral"),
        *("--skip-git-repo-check", "-s", "read-only", "--web-search", "disabled", "--no-subagents"),
        # "apps" would load the connectors of the ChatGPT account.
        *(part for f in ("shell_tool", "apps", "plugins", "image_generation") for part in ("--disable", f)),
        *(part for k, v in config.items() for part in ("-c", f"{k}={json.dumps(v)}")),
        "-",
    ]


def _grok(model: str, system: str, url: str, home: Path) -> list[str]:
    # Grok ignores a replaced system prompt on a subscription login, so the instructions go into the message.
    prompt = home / "prompt.txt"
    prompt.write_text(f"{system}\n\n{prompt.read_text(encoding='utf-8')}", encoding="utf-8")
    (home / ".grok").mkdir()
    server = f'[mcp_servers.{SERVER}]\nurl = "{url}"\nbearer_token_env_var = "{TOKEN}"\n'
    (home / ".grok" / "config.toml").write_text(server, encoding="utf-8")
    return [
        *("grok", "-m", model, "--cwd", str(home), "--tools", ""),
        *("--no-memory", "--no-plan", "--no-subagents", "--disable-web-search", "--always-approve", "--verbatim"),
        *("--prompt-file", str(prompt)),
    ]


PROGRAMS = {"claude-code": "claude", "codex": "codex", "grok-build": "grok"}
COMMANDS: dict[str, Callable[[str, str, str, Path], list[str]]] = {
    "claude-code": _claude,
    "codex": _codex,
    "grok-build": _grok,
}


class _Session:
    """One run of a program with its MCP server. `calls` yields `(name, args, answer queue)`, and None at its end."""

    def __init__(self, command: Callable[[str, Path], list[str]], vendor: str, prompt: str, tools: list[dict]):
        self.calls: queue.Queue = queue.Queue()
        self.home = Path(tempfile.mkdtemp(prefix="redeliver-"))
        self.output = ""
        self.code: int | None = None
        # Any program on this machine can reach the port.
        token = secrets.token_hex(16)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(token, tools, self.calls))
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        try:
            (self.home / "prompt.txt").write_text(prompt, encoding="utf-8")
            self.process = subprocess.Popen(
                command(f"http://127.0.0.1:{self.server.server_port}/", self.home),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=self.home,
                env=_environment(vendor, self.home) | {TOKEN: token},
                start_new_session=True,
            )
        except BaseException:
            self._clean()
            raise
        threading.Thread(target=self._wait, args=(prompt,), daemon=True).start()

    def _wait(self, prompt: str) -> None:
        out, err = self.process.communicate(prompt)
        self.code = self.process.returncode
        self.output = (f"{out}\n{err}" if self.code else out).strip()
        self.calls.put(None)

    def _clean(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.home, ignore_errors=True)

    def close(self) -> None:
        """Stop the program and everything it started, and remove its folder."""
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait()
        self._clean()


def _handler(token: str, tools: list[dict], calls: queue.Queue) -> type[BaseHTTPRequestHandler]:
    """Return the request handler of an MCP server that offers `tools` and puts each call on `calls`.

    A request without `token` as its bearer token gets 401.
    """
    offered = [{"name": t["name"], "description": t["description"], "inputSchema": t["parameters"]} for t in tools]

    def answer(method: str, params: dict) -> dict | None:
        if method == "initialize":
            version = params.get("protocolVersion", "2025-06-18")
            info = {"name": SERVER, "version": "1"}
            return {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": info}
        if method == "tools/list":
            return {"tools": offered}
        if method == "tools/call":
            reply: queue.Queue = queue.Queue()
            calls.put((params["name"], params.get("arguments"), reply))
            return {"content": [{"type": "text", "text": reply.get()}]}
        return {} if method == "ping" else None

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, status: int, body: dict | None = None) -> None:
            data = b"" if body is None else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self._send(405)

        do_DELETE = do_GET

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            sent = self.headers.get("Authorization", "").encode()
            if not secrets.compare_digest(sent, f"Bearer {token}".encode()):
                return self._send(401)
            request = json.loads(raw)
            if "id" not in request:
                return self._send(202)
            result = answer(request["method"], request.get("params") or {})
            head = {"jsonrpc": "2.0", "id": request["id"]}
            if result is None:
                return self._send(200, {**head, "error": {"code": -32601, "message": "method not found"}})
            return self._send(200, {**head, "result": result})

        def log_message(self, format: str, *args: object) -> None:
            pass

    return Handler


class CliModel:
    """The model `name`, written `<vendor>/<model>`, through the program of `vendor`, a key of `COMMANDS`.

    The program sets its own output limit and reports no tokens per call, so `max_tokens` is not sent and every turn
    counts 0 tokens. Raises RuntimeError at construction when the program is not installed.
    """

    def __init__(self, vendor: str, name: str):
        self.vendor = vendor
        self.name = name
        self._model = name.removeprefix(f"{vendor}/")
        self._session: _Session | None = None
        self._reply: queue.Queue | None = None
        if shutil.which(PROGRAMS[vendor]) is None:
            raise RuntimeError(f"{PROGRAMS[vendor]} is not installed")
        # A valid reply ends the loop with no further request, so the last program is still waiting for its answer.
        atexit.register(self.close)

    def close(self) -> None:
        """Stop the running program, if there is one."""
        if self._session is not None:
            self._session.close()
        self._session = self._reply = None

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn:
        """Return the program's next tool call, or its last words when it has ended.

        A request with one message starts the program. Raises CliError when the program fails or is silent for
        ANSWER_S seconds, and RuntimeError for a later request with no program running.
        """
        if len(messages) == 1:
            self.close()
            build = COMMANDS[self.vendor]
            prompt = messages[0]["content"]
            self._session = _Session(
                lambda url, home: build(self._model, system, url, home), self.vendor, prompt, tools
            )
        elif self._session is None:
            raise RuntimeError("no program is running")
        elif messages[-1]["role"] == "tool" and self._reply is not None:
            self._reply.put(messages[-1]["content"])
        else:
            # ponytail: a program that ended is not asked to go on; resume its session if many runs end with no reply.
            return self._turn("", [])
        session = self._session
        assert session is not None
        try:
            call = session.calls.get(timeout=ANSWER_S)
        except queue.Empty:
            self.close()
            raise CliError(f"{self.vendor} was silent for {ANSWER_S} s") from None
        if call is None:
            if session.code != 0:
                self.close()
                raise CliError(f"{self.vendor} ended with code {session.code}: {session.output[-500:]}")
            return self._turn(session.output, [])
        name, args, self._reply = call
        args = args if isinstance(args, dict) else None
        return self._turn("", [ToolCall(f"call_{len(messages)}", name, args, json.dumps(args))])

    def _turn(self, text: str, calls: list[ToolCall]) -> Turn:
        raw = {"program": self.vendor}
        return Turn(text, calls, Usage(0, 0), self._model, "tool_use" if calls else "end", raw)
