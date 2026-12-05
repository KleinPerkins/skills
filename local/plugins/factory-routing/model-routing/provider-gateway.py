#!/usr/bin/env python3
"""Private loopback Responses API for the Codex-first Factory profile.

DeepSeek documents its direct /responses endpoint, deepseek-flash, and the
stateless Responses payload and SSE terminal events used here:
https://api-docs.deepseek.com/guides/responses_api/
https://api-docs.deepseek.com/api/create-response/
"""

import argparse
from dataclasses import dataclass
import fcntl
import getpass
import hashlib
import hmac
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shlex
import stat
import subprocess
import sys
from threading import BoundedSemaphore, Event
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


ADDRESS = ("127.0.0.1", 39261)
STATE = Path.home() / ".local/share/factory-routing/gateway"
REVISION = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
MAX_BYTES = 32 * 1024 * 1024
ROUTE_MODEL = "gpt-5.3-codex"
ROUTE_ID = "custom:routing-codex-first"
PROVIDERS = {
    "codex": ("https://api.openai.com/v1/responses", ROUTE_MODEL, "dev.factory-routing.openai"),
    "deepseek": ("https://api.deepseek.com/responses", "deepseek-flash", "dev.factory-routing.deepseek"),
}
RECOVERABLE_HTTP = {401, 403, 404, 408, 429}
RECOVERABLE_EVENTS = {"server_error", "internal_error", "overloaded", "rate_limit_exceeded",
                      "insufficient_quota", "timeout", "model_not_found"}
POLICY_ERRORS = {"content_filter", "content_policy_violation", "safety_violation"}
DEEPSEEK_FIELDS = {"model", "input", "instructions", "stream", "temperature", "top_p",
                   "max_output_tokens", "tools", "tool_choice", "reasoning", "text"}
DEEPSEEK_ITEMS = {"message", "function_call", "function_call_output", "custom_tool_call",
                  "custom_tool_call_output", "tool_search_call", "tool_search_output"}


class ProviderUnavailable(Exception):
    """An eligible provider failure before delivering a response to Factory."""


class InvalidPacket(ValueError):
    """A request that cannot safely be retried on another provider."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


OPENER = build_opener(ProxyHandler({}), NoRedirect())


def health_signature(token, nonce, revision):
    return hmac.new(token.encode(), f"{nonce}:{revision}".encode(), "sha256").hexdigest()


@dataclass
class Reply:
    status: int
    content_type: str
    body: bytes


def error(status, message):
    return Reply(status, "application/json", json.dumps({"error": {"message": message}}).encode())


def provider_packet(packet, model):
    if not isinstance(packet, dict) or packet.get("model") not in (ROUTE_MODEL, ROUTE_ID):
        raise InvalidPacket("Expected the Codex-first model")
    if any(packet.get(field) for field in ("previous_response_id", "conversation", "background", "store")):
        raise InvalidPacket("Expected a self-contained Responses request")
    outgoing = {**packet, "model": model, "store": False}
    if isinstance(packet.get("input"), list):
        # Preserve Codex encrypted reasoning for Codex. Other reasoning items
        # cannot be replayed as that provider's continuation.
        outgoing["input"] = [item for item in packet["input"]
                             if not isinstance(item, dict) or item.get("type") != "reasoning"
                             or (model == ROUTE_MODEL and item.get("encrypted_content"))]
    if model == "deepseek-flash":
        return deepseek_packet(outgoing)
    return outgoing


def deepseek_packet(packet):
    outgoing = {key: value for key, value in packet.items() if key in DEEPSEEK_FIELDS}
    if isinstance(outgoing.get("input"), list):
        history = []
        for item in outgoing["input"]:
            if not isinstance(item, dict):
                raise InvalidPacket("DeepSeek requires structured Responses history")
            kind = item.get("type", "message" if "role" in item else None)
            if not isinstance(kind, str) or kind not in DEEPSEEK_ITEMS:
                raise InvalidPacket("DeepSeek cannot replay this Responses history item")
            parts = item.get("content", item.get("output"))
            if isinstance(parts, list) and any(
                not isinstance(part, dict) or part.get("type") not in ("input_text", "output_text", "input_image")
                or part.get("file_id")
                for part in parts
            ):
                raise InvalidPacket("DeepSeek requires portable text and inline images")
            history.append({**item, "type": kind})
        outgoing["input"] = history
    tools = outgoing.get("tools", [])
    if not isinstance(tools, list):
        raise InvalidPacket("DeepSeek requires a Responses tool list")
    for tool in tools:
        if not isinstance(tool, dict) or not (
            tool.get("type") == "function"
            or (tool.get("type") == "custom" and tool.get("name") == "apply_patch")
        ):
            raise InvalidPacket("DeepSeek cannot preserve this Responses tool definition")
    reasoning = outgoing.get("reasoning")
    if isinstance(reasoning, dict):
        effort = reasoning.get("effort")
        if effort in ("low", "high", "max", "none"):
            outgoing["reasoning"] = {"effort": effort}
        elif effort in ("medium", "xhigh"):
            outgoing["reasoning"] = {"effort": {"medium": "high", "xhigh": "max"}[effort]}
        else:
            outgoing.pop("reasoning")
    return outgoing


def read_stream(response):
    chunks = []
    pending = []
    size = 0
    while True:
        chunk = response.readline(MAX_BYTES - size + 1)
        size += len(chunk)
        if not chunk or size > MAX_BYTES:
            raise ProviderUnavailable("stream incomplete or too large")
        chunks.append(chunk)
        if chunk.startswith(b"data:"):
            pending.append(chunk[5:].strip())
        if not chunk.strip() and pending:
            data = b"\n".join(pending)
            pending.clear()
            if data == b"[DONE]":
                raise ProviderUnavailable("stream ended without a terminal event")
            event = json.loads(data)
            if not isinstance(event, dict):
                raise ProviderUnavailable("invalid stream event")
            event_type = event.get("type")
            if event_type in ("response.completed", "response.incomplete"):
                return b"".join(chunks)
            if event_type in ("response.failed", "error"):
                response_data = event.get("response")
                failure = response_data.get("error") if isinstance(response_data, dict) else event
                code = failure.get("code") if isinstance(failure, dict) else None
                if isinstance(code, str) and code in RECOVERABLE_EVENTS:
                    raise ProviderUnavailable("provider failure event")
                raise InvalidPacket("Provider declined the Responses request")


def keychain_password(service):
    try:
        result = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", service, "-a", getpass.getuser(), "-w"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ProviderUnavailable("Keychain lookup unavailable") from err
    key = result.stdout.strip()
    if result.returncode or not key or not all(32 < char < 127 for char in key):
        raise ProviderUnavailable(f"Keychain item unavailable: {service}")
    return key.decode("ascii")


def send(provider, packet):
    url, model, service = PROVIDERS[provider]
    outgoing = provider_packet(packet, model)
    request = Request(url, data=json.dumps(outgoing).encode(), headers={
        "Authorization": f"Bearer {keychain_password(service)}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream, application/json",
    }, method="POST")
    try:
        with OPENER.open(request, timeout=90) as response:
            content_type = response.headers.get_content_type()
            if content_type == "text/event-stream":
                body = read_stream(response)
            elif content_type == "application/json" and not packet.get("stream"):
                body = response.read(MAX_BYTES + 1)
                if len(body) > MAX_BYTES or not isinstance(json.loads(body), dict):
                    raise ProviderUnavailable("invalid response body")
            else:
                raise ProviderUnavailable("unexpected response content type")
            return Reply(response.status, content_type, body)
    except HTTPError as err:
        with err:
            try:
                failure = json.loads(err.read(8192)).get("error") or {}
            except (ValueError, AttributeError, OSError, HTTPException):
                failure = {}
            if isinstance(failure, dict) and failure.get("code") in POLICY_ERRORS:
                return error(400, f"{provider} declined the request by policy")
            if err.code in RECOVERABLE_HTTP or 500 <= err.code < 600:
                raise ProviderUnavailable(f"HTTP {err.code}") from err
            return error(400, f"{provider} declined the request (HTTP {err.code})")
    except (URLError, OSError, ValueError, HTTPException) as err:
        if isinstance(err, InvalidPacket):
            raise
        raise ProviderUnavailable("invalid or unavailable upstream transport") from err


def route(packet, attempt=send):
    for provider in PROVIDERS:
        try:
            return provider, attempt(provider, packet)
        except ProviderUnavailable:
            continue
        except InvalidPacket as err:
            return provider, error(400, str(err))
    return "unavailable", error(503, "Codex and DeepSeek are unavailable. Check provider health and the two login Keychain entries.")


class Gateway(ThreadingHTTPServer):
    daemon_threads = False
    timeout = 1

    def __init__(self, address, token, attempt=send, audit=None):
        self.token = token
        self.attempt = attempt
        self.audit = audit
        self.slots = BoundedSemaphore(8)
        self.retiring = Event()
        self.last_request = time.monotonic()
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        self.slots.acquire()
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.last_request = time.monotonic()
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *_args):
        pass

    def expected_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def authorized(self):
        supplied = self.headers.get("Authorization", "").encode()
        expected = f"Bearer {self.server.token}".encode()
        return self.expected_host() and hmac.compare_digest(supplied, expected)

    def write_reply(self, reply, provider=None):
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.content_type)
        self.send_header("Content-Length", str(len(reply.body)))
        if provider is not None:
            self.send_header("X-Factory-Routing-Provider", provider)
        self.end_headers()
        self.wfile.write(reply.body)
        self.server.last_request = time.monotonic()

    def do_GET(self):
        nonce = self.path.removeprefix("/health/")
        if not self.expected_host() or len(nonce) != 32 or any(c not in "0123456789abcdef" for c in nonce):
            return self.write_reply(error(404, "Unknown gateway route"))
        proof = health_signature(self.server.token, nonce, REVISION)
        reply = {"revision": REVISION, "proof": proof}
        self.write_reply(Reply(200, "application/json", json.dumps(reply).encode()))

    def do_POST(self):
        if not self.authorized():
            return self.write_reply(error(401, "Unauthorized loopback request"))
        if self.path == "/retire":
            if self.headers.get("X-Factory-Routing-Revision") != REVISION:
                return self.write_reply(error(409, "Gateway revision changed"))
            self.server.retiring.set()
            return self.write_reply(Reply(200, "application/json", b"{}"))
        if self.path != "/v1/responses":
            return self.write_reply(error(404, "Unknown gateway route"))
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 < length <= MAX_BYTES or self.headers.get("Transfer-Encoding"):
                raise ValueError("invalid packet length")
            packet = json.loads(self.rfile.read(length))
        except (ValueError, OSError):
            return self.write_reply(error(400, "Invalid gateway request"))
        provider, reply = route(packet, self.server.attempt)
        if self.server.audit:
            self.server.audit(provider, reply.status)
        self.write_reply(reply, provider)


def private_state():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = STATE.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Gateway directory must be private to the current user")


def read_token():
    with os.fdopen(os.open(STATE / "token", os.O_RDONLY | os.O_NOFOLLOW)) as item:
        info = os.fstat(item.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Gateway credential must be a private regular file")
        value = item.read(65).strip()
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            raise ValueError("Invalid gateway credential")
        return value


def running_revision(token):
    nonce = secrets.token_hex(16)
    url = f"http://{ADDRESS[0]}:{ADDRESS[1]}/health/{nonce}"
    try:
        with OPENER.open(url, timeout=0.5) as response:
            version = json.loads(response.read(256))
        revision = version["revision"]
        proof = version["proof"]
        if (len(revision) == 64 and all(c in "0123456789abcdef" for c in revision)
                and hmac.compare_digest(health_signature(token, nonce, revision), proof)):
            return revision
    except (OSError, KeyError, TypeError, ValueError):
        return None
    return None


def retire_revision(token, revision):
    request = Request(f"http://{ADDRESS[0]}:{ADDRESS[1]}/retire", data=b"", headers={
        "Authorization": f"Bearer {token}", "X-Factory-Routing-Revision": revision,
    }, method="POST")
    with OPENER.open(request, timeout=2):
        pass
    deadline = time.monotonic() + 5
    while running_revision(token) == revision:
        if time.monotonic() >= deadline:
            raise ValueError("The previous Factory routing gateway did not release its listener")
        time.sleep(0.1)


def ensure_credential():
    private_state()
    fd = os.open(STATE / "start.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            token = read_token()
        except FileNotFoundError:
            fd = os.open(STATE / "token", os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as item:
                item.write(secrets.token_hex(32))
            token = read_token()
        active = running_revision(token)
        if active and active != REVISION:
            retire_revision(token, active)
            active = running_revision(token)
        if active != REVISION:
            process = subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "serve"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            for _ in range(40):
                if running_revision(token) == REVISION:
                    break
                if process.poll() is not None:
                    raise ValueError("The Factory gateway could not start on its loopback port")
                time.sleep(0.1)
            else:
                process.terminate()
                process.wait(timeout=5)
                raise ValueError("The Factory gateway did not become ready")
    return token


def audit(provider, status):
    try:
        fd = os.open(STATE / "outcomes.jsonl", os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as record:
            entry = {"time": int(time.time()), "provider": provider, "status": status}
            record.write(json.dumps(entry) + "\n")
    except OSError:
        print("Factory routing could not append provider outcome metadata", file=sys.stderr)


def model_config():
    entry = json.loads(Path(__file__).with_name("codex-deepseek.json").read_text())["model"]
    entry["apiKeyHelper"] = shlex.join(
        ("/usr/bin/python3", "-I", "-B", str(Path(__file__).resolve()), "credential")
    )
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("credential", "model-config", "serve"))
    args = parser.parse_args()
    try:
        if args.action == "credential":
            print(ensure_credential())
        elif args.action == "model-config":
            print(json.dumps(model_config(), indent=2))
        else:
            private_state()
            with Gateway(ADDRESS, read_token(), audit=audit) as gateway:
                while not gateway.retiring.is_set() and time.monotonic() - gateway.last_request < 600:
                    gateway.handle_request()
    except (OSError, ValueError) as err:
        parser.exit(1, f"Factory routing gateway: {err}\n")


if __name__ == "__main__":
    main()
